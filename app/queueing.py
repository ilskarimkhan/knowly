"""Transactional queue admission shared by API, watcher, worker and manual retry."""

import hashlib
import json
import os
import time
from uuid import uuid4

from fastapi import HTTPException

FAST_JOBS = ("reply", "telegram_ui", "telegram_edit", "telegram_typing", "telegram_card")
SERVICE_JOBS = ("erase_account", "delete_original", "replan", "renew")
CLASSES = {
    "delivery": ("reply",),
    "control": ("telegram_ui", "telegram_edit", "telegram_typing", "telegram_card"),
    "service": ("delete_original", "replan", "renew"),
    "erasure": ("erase_account",),
}
DEFAULTS = {
    "work": (100, 1000),
    "delivery": (50, 500),
    "control": (20, 200),
    "service": (20, 200),
    "erasure": (1, 1000),
}


def queue_class(kind):
    return next((name for name, kinds in CLASSES.items() if kind in kinds), "work")


def sql_kinds(kinds):
    # Only internal constants, never user input.
    return ",".join("'" + value + "'" for value in kinds)


def predicate(name, prefix=""):
    kinds = CLASSES.get(name, sum(CLASSES.values(), ()))
    return prefix + "kind " + ("NOT IN" if name == "work" else "IN") + " (" + sql_kinds(kinds) + ")"


def limit(name, global_limit=False):
    default = DEFAULTS[name][int(global_limit)]
    suffix = "GLOBAL_" if global_limit else ""
    group = "" if name == "work" else name.upper() + "_"
    try:
        value = int(os.getenv("KNOWLY_MAX_" + suffix + group + "PENDING_JOBS", str(default)))
        if not 1 <= value <= 100000:
            raise ValueError()
        return value
    except ValueError:
        raise HTTPException(503, "Invalid queue capacity configuration") from None


def capacity_error(name, busy=False):
    return HTTPException(
        429,
        {"code": "QUEUE_BUSY" if busy else "QUEUE_FULL", "queue": name},
        headers={"Retry-After": "1" if busy else "5"},
    )


def is_capacity_error(error):
    return (
        isinstance(error, HTTPException)
        and isinstance(error.detail, dict)
        and error.detail.get("code") in ("QUEUE_BUSY", "QUEUE_FULL")
    )


def remaining(c, user, kind):
    name = queue_class(kind)
    # A non-blocking lock per queue class serializes count+insert across processes.
    # Never wait on this class lock while holding an account/job row lock: that
    # would invert lock order for transactions enqueuing work for multiple users.
    if c.postgres:
        if c.raw.autocommit:
            raise ValueError("Queue admission requires a transaction")
        locked = c.execute(
            "SELECT pg_try_advisory_xact_lock(1718512751,?) AS acquired",
            (list(DEFAULTS).index(name) + 1,),
        ).fetchone()["acquired"]
        if not locked:
            raise capacity_error(name, busy=True)
    elif not c.raw.in_transaction:
        c.execute("BEGIN IMMEDIATE")
    row = c.execute(
        "SELECT COUNT(*) AS total,COALESCE(SUM(CASE WHEN user_id=? THEN 1 ELSE 0 END),0) AS own "
        "FROM jobs WHERE status IN ('pending','running') AND " + predicate(name),
        (user,),
    ).fetchone()
    return min(limit(name) - row["own"], limit(name, True) - row["total"])


def admit(c, user, kind, amount=1):
    if type(amount) is not int or amount < 1:
        raise ValueError("Admission amount must be positive")
    if remaining(c, user, kind) < amount:
        raise capacity_error(queue_class(kind))
    name = queue_class(kind)
    if name != "erasure" and kind != "telegram_typing":
        from app.limits import paired

        prefix = "" if name == "work" else name.upper() + "_"
        paired(
            c,
            "jobs" if name == "work" else "jobs_" + name,
            user,
            int(os.getenv("KNOWLY_" + prefix + "JOBS_PER_DAY", "2000")),
            int(os.getenv("KNOWLY_GLOBAL_" + prefix + "JOBS_PER_DAY", "20000")),
            amount=amount,
        )


def enqueue_work_batch(c, user, items):
    """At most 33 work jobs, one quota reservation and one multi-row INSERT."""
    from app.privacy import active

    if not 1 <= len(items) <= 33 or any(queue_class(kind) != "work" for kind, _, _ in items):
        raise ValueError("Invalid work batch")
    active(c, user)
    remaining(c, user, "embed_chunk")  # Hold the work-class transaction lock.
    keys = list(dict.fromkeys(key for _, _, key in items))
    marks = ",".join("?" for _ in keys)
    existing = {
        row["dedupe_key"]: row["id"]
        for row in c.execute(
            "SELECT id,dedupe_key FROM jobs WHERE user_id=? AND dedupe_key IN (" + marks + ")",
            (user, *keys),
        ).fetchall()
    }
    missing = {key: (kind, payload) for kind, payload, key in items if key not in existing}
    if missing:
        admit(c, user, "embed_chunk", amount=len(missing))
        args, values = [], []
        now = time.time()
        for index, (key, (kind, payload)) in enumerate(missing.items()):
            ident = str(uuid4())
            existing[key] = ident
            values.append("(?,?,?,?,?,?,?)")
            args.extend(
                (ident, user, kind, json.dumps(payload), "pending", now + index * 0.000001, key)
            )
        c.execute(
            "INSERT INTO jobs(id,user_id,kind,payload,status,available_at,dedupe_key) VALUES "
            + ",".join(values),
            tuple(args),
        )
    return [existing[key] for _, _, key in items]


def typing_key(payload):
    # Cosmetic pulses share one receipt per recipient and 3-second interval.
    recipient = json.dumps([payload.get("source_id"), payload.get("channel_id")])
    digest = hashlib.sha256(recipient.encode()).hexdigest()
    return "typing:" + digest + ":" + str(int(time.time()) // 3)


def retry(c, user, ident):
    from app.privacy import active

    active(c, user)
    row = c.execute(
        "SELECT kind,status,error FROM jobs WHERE id=? AND user_id=?"
        + (" FOR UPDATE" if c.postgres else ""),
        (ident, user),
    ).fetchone()
    if (
        not row
        or row["status"] != "failed"
        or (row["kind"] == "reply" and row["error"] != "OutboundDeferred")
        or row["kind"]
        not in (
            "reply",
            "study",
            "extract",
            "embed",
            "embed_chunk",
            "attachment",
            "replan",
            "delete_original",
        )
    ):
        raise HTTPException(409, "Only failed replay-safe owned jobs can be retried")
    admit(c, user, row["kind"])
    result = c.execute(
        "UPDATE jobs SET status='pending',attempts=0,available_at=?,error=NULL,result=NULL,lease_token=NULL,lease_until=NULL "
        "WHERE id=? AND user_id=? AND status='failed'",
        (time.time(), ident, user),
    )
    if result.rowcount != 1:
        raise HTTPException(409, "Job changed; refresh before retrying")
    return {"status": "pending", "job_id": ident}
