"""User-reviewed calendar snapshots and conflict-safe, scoped reconciliation."""

import hashlib
import json
import time
from datetime import date
from datetime import time as day_time
from uuid import UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app.db import changed, db, revision
from app.security import decrypt, encrypt


def source(c, user, ident):
    row = c.execute(
        "SELECT * FROM calendar_sources WHERE user_id=? AND id=?", (user, ident)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Calendar not found")
    return row


def require_binding(c, user, binding):
    if binding is not None:
        from app.telegram_navigation import access

        if not access(c, user, *binding):
            raise HTTPException(403, "Telegram chat is not linked")


def create_source(user, name, timezone_name, binding=None):
    with db(write=True) as c:
        revision(c, user)
        require_binding(c, user, binding)
        if (
            c.execute(
                "SELECT count(*) AS n FROM calendar_sources WHERE user_id=?", (user,)
            ).fetchone()["n"]
            >= 20
        ):
            raise HTTPException(429, "Calendar limit reached")
        ident = str(uuid4())
        c.execute(
            "INSERT INTO calendar_sources VALUES(?,?,?,?,0,1,?)",
            (ident, user, name, timezone_name, time.time()),
        )
        return {"id": ident, "name": name, "timezone": timezone_name, "version": 0, "enabled": True}


def list_sources(user):
    with db(read_only=True) as c:
        return [
            dict(r)
            for r in c.execute(
                "SELECT id,name,timezone,version,enabled FROM calendar_sources WHERE user_id=? ORDER BY created_at,id",
                (user,),
            ).fetchall()
        ]


def screen_allowed(c, user, snapshot):
    if not isinstance(snapshot, list) or len(snapshot) > 5:
        return False
    for item in snapshot:
        if not isinstance(item, dict) or set(item) != {"id", "source_id", "fingerprint"}:
            return False
        row = c.execute(
            "SELECT e.fingerprint,s.enabled FROM calendar_events e JOIN calendar_sources s ON s.id=e.source_id AND s.user_id=e.user_id WHERE e.user_id=? AND e.id=? AND s.id=?",
            (user, item["id"], item["source_id"]),
        ).fetchone()
        if not row or not row["enabled"] or row["fingerprint"] != item["fingerprint"]:
            return False
    return True


def bounds(start_day, end_day, timezone_name):
    from app.planner import wall

    if (
        not isinstance(start_day, date)
        or not isinstance(end_day, date)
        or not 0 < (end_day - start_day).days <= 93
    ):
        raise HTTPException(422, "Use a calendar window of 1 to 93 days")
    zone = ZoneInfo(timezone_name)
    start = wall(start_day, day_time.min, zone)
    end = wall(end_day, day_time.min, zone)
    return start, end


async def prepare(user, ident, data, start_day, end_day, mode, binding=None):
    from app.blocking import run as blocking
    from app.calendar_parse import MAX_INPUT
    from app.local_process import run

    if len(data) > MAX_INPUT:
        raise HTTPException(413, "Calendar file exceeds 1 MiB")

    def config():
        with db(read_only=True) as c:
            require_binding(c, user, binding)
            info = dict(source(c, user, ident))
            if c.execute(
                "SELECT 1 FROM calendar_graph_state WHERE user_id=? AND source_id=?", (user, ident)
            ).fetchone():
                raise HTTPException(409, "Graph calendars cannot also import ICS files")
            return info

    info = await blocking(config)
    start, end = bounds(start_day, end_day, info["timezone"])
    result = await run(
        "calendar_parse_worker.py",
        [start.isoformat(), end.isoformat(), info["timezone"]],
        data,
        timeout=20,
    )
    try:
        events = json.loads(result)
        if not isinstance(events, list) or len(events) > 2000:
            raise ValueError()
    except (ValueError, TypeError):
        raise HTTPException(422, "Invalid calendar parser result") from None

    def save():
        with db(write=True) as c:
            revision(c, user)
            require_binding(c, user, binding)
            current = source(c, user, ident)
            if current["version"] != info["version"] or current["timezone"] != info["timezone"]:
                raise HTTPException(409, "Calendar changed; upload again")
            c.execute(
                "DELETE FROM calendar_imports WHERE user_id=? AND expires_at<?", (user, time.time())
            )
            if (
                c.execute(
                    "SELECT count(*) AS n FROM calendar_imports WHERE user_id=? AND status='pending'",
                    (user,),
                ).fetchone()["n"]
                >= 10
            ):
                raise HTTPException(429, "Too many pending calendar previews")
            mapped = []
            for item in events:
                event_id = str(uuid5(UUID(ident), item["uid_hash"] + ":" + item["instance"]))
                value = {
                    "id": event_id,
                    "start_at": item["start_at"],
                    "end_at": item["end_at"],
                    "title": item["title"],
                }
                value["fingerprint"] = hashlib.sha256(
                    json.dumps(
                        value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
                    ).encode()
                ).hexdigest()
                mapped.append(value)
            existing = {
                r["id"]: dict(r)
                for r in c.execute(
                    "SELECT id,start_at,end_at,title,fingerprint FROM calendar_events WHERE user_id=? AND source_id=? LIMIT 5001",
                    (user, ident),
                ).fetchall()
            }
            if len(existing) > 5000:
                raise HTTPException(413, "Calendar contains too many events")
            old = {
                key: value
                for key, value in existing.items()
                if value["end_at"] > start.timestamp() and value["start_at"] < end.timestamp()
            }
            new = {item["id"]: item for item in mapped}
            added = sum(k not in existing for k in new)
            updated = sum(
                k in existing and existing[k]["fingerprint"] != v["fingerprint"]
                for k, v in new.items()
            )
            removed = len(set(old) - set(new)) if mode == "replace_range" else 0

            def display(item):
                return {key: item[key] for key in ("title", "start_at", "end_at")}

            additions = [display(new[key]) for key in sorted(set(new) - set(existing))]
            updates = [
                {"before": display(existing[key]), "after": display(new[key])}
                for key in sorted(new)
                if key in existing and existing[key]["fingerprint"] != new[key]["fingerprint"]
            ]
            removals = (
                [display(old[key]) for key in sorted(set(old) - set(new))]
                if mode == "replace_range"
                else []
            )
            if len(existing) + added - removed > 5000:
                raise HTTPException(413, "Calendar event limit exceeded")
            payload = {"events": mapped, "added": added, "updated": updated, "removed": removed}
            raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            digest = hashlib.sha256(raw.encode()).hexdigest()
            preview_id = str(uuid4())
            c.execute(
                "INSERT INTO calendar_imports VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    preview_id,
                    user,
                    ident,
                    info["version"],
                    start.timestamp(),
                    end.timestamp(),
                    mode,
                    encrypt(raw),
                    digest,
                    time.time() + 900,
                    "pending",
                ),
            )
            return {
                "id": preview_id,
                "calendar_id": ident,
                "base_version": info["version"],
                "digest": digest,
                "start": start.isoformat(),
                "end_exclusive": end.isoformat(),
                "mode": mode,
                "added": added,
                "updated": updated,
                "removed": removed,
                "events": mapped,
                "added_events": additions,
                "updated_events": updates,
                "removed_events": removals,
            }

    return await blocking(save)


def apply(user, ident, preview_id, digest, watch_version=None, binding=None, extra_guard=None):
    with db(write=True) as c:
        return apply_in_transaction(
            c, user, ident, preview_id, digest, watch_version, binding, extra_guard
        )


def apply_in_transaction(
    c, user, ident, preview_id, digest, watch_version=None, binding=None, extra_guard=None
):
    revision(c, user)
    require_binding(c, user, binding)
    if extra_guard is not None:
        extra_guard(c)
    parent = source(c, user, ident)
    if watch_version is not None:
        from app.calendar_graph_watch import require_watch

        require_watch(c, user, ident, watch_version)
        if not parent["enabled"]:
            raise HTTPException(409, "Calendar is disabled")
    row = c.execute(
        "SELECT * FROM calendar_imports WHERE id=? AND source_id=? AND user_id=?",
        (preview_id, ident, user),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Calendar preview not found")
    if row["digest"] != digest:
        raise HTTPException(409, "Calendar preview changed")
    if row["status"] == "applied":
        return {"status": "already_applied", "calendar_version": parent["version"]}
    if (
        row["status"] != "pending"
        or row["expires_at"] <= time.time()
        or row["base_version"] != parent["version"]
    ):
        raise HTTPException(409, "Calendar preview expired or changed; upload again")
    raw = decrypt(row["ciphertext"])
    if hashlib.sha256(raw.encode()).hexdigest() != row["digest"]:
        raise HTTPException(409, "Calendar preview integrity check failed")
    payload = json.loads(raw)
    events = payload["events"]
    graph = payload.get("graph")
    if watch_version is not None and row["mode"] != "graph_delta":
        raise HTTPException(409, "Background sync requires Graph preview")
    if row["mode"] == "graph_delta":
        if not isinstance(graph, dict) or not isinstance(graph.get("removed"), list):
            raise HTTPException(409, "Graph preview is invalid")
        for event_id in graph["removed"]:
            c.execute(
                "DELETE FROM calendar_events WHERE user_id=? AND source_id=? AND id=?",
                (user, ident, event_id),
            )
    elif (
        graph is not None
        or c.execute(
            "SELECT 1 FROM calendar_graph_state WHERE user_id=? AND source_id=?", (user, ident)
        ).fetchone()
    ):
        raise HTTPException(409, "Calendar provider changed; upload again")
    if row["mode"] == "replace_range":
        keep = {event["id"] for event in events}
        old = c.execute(
            "SELECT id FROM calendar_events WHERE user_id=? AND source_id=? AND end_at>? AND start_at<?",
            (user, ident, row["starts_at"], row["ends_at"]),
        ).fetchall()
        for item in old:
            if item["id"] not in keep:
                c.execute(
                    "DELETE FROM calendar_events WHERE user_id=? AND source_id=? AND id=?",
                    (user, ident, item["id"]),
                )
    for event in events:
        c.execute(
            "INSERT INTO calendar_events VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET start_at=excluded.start_at,end_at=excluded.end_at,title=excluded.title,fingerprint=excluded.fingerprint WHERE calendar_events.user_id=excluded.user_id AND calendar_events.source_id=excluded.source_id",
            (
                event["id"],
                user,
                ident,
                event["start_at"],
                event["end_at"],
                event["title"],
                event["fingerprint"],
            ),
        )
    modified = payload["added"] + payload["updated"] + payload["removed"] > 0
    window_changed = False
    if graph is not None:
        prior = c.execute(
            "SELECT ciphertext FROM calendar_graph_state WHERE user_id=? AND source_id=?",
            (user, ident),
        ).fetchone()
        if prior is None:
            window_changed = True
        else:
            old_state = json.loads(decrypt(prior["ciphertext"]))
            window_changed = any(
                old_state.get(key) != graph["state"].get(key) for key in ("start_at", "end_at")
            )
        c.execute(
            "INSERT INTO calendar_graph_state VALUES(?,?,?) ON CONFLICT(user_id,source_id) DO UPDATE SET ciphertext=excluded.ciphertext",
            (user, ident, encrypt(json.dumps(graph["state"], separators=(",", ":")))),
        )
        if watch_version is not None:
            c.execute(
                "UPDATE calendar_graph_watch SET last_success_at=?,last_error=NULL WHERE user_id=? AND source_id=? AND enabled=1 AND version=?",
                (time.time(), user, ident, watch_version),
            )
    if modified or graph is not None:
        c.execute(
            "UPDATE calendar_sources SET version=version+1 WHERE user_id=? AND id=?",
            (user, ident),
        )
    if modified or window_changed:
        changed(c, user, "calendar.updated", ident)
        if modified and watch_version is not None:
            from app.calendar_reminders import queue_change

            queue_change(c, user, ident, parent["version"] + 1, watch_version, payload)
    c.execute(
        "UPDATE calendar_imports SET status='applied' WHERE id=? AND user_id=?",
        (preview_id, user),
    )
    return {
        "status": "applied",
        "calendar_version": parent["version"] + int(modified or graph is not None),
        "added": payload["added"],
        "updated": payload["updated"],
        "removed": payload["removed"],
    }


def events(user, ident, start_day, end_day):
    with db(read_only=True) as c:
        item = source(c, user, ident)
        start, end = bounds(start_day, end_day, item["timezone"])
        rows = c.execute(
            "SELECT id,start_at,end_at,title FROM calendar_events WHERE user_id=? AND source_id=? AND end_at>? AND start_at<? ORDER BY start_at,id LIMIT 2001",
            (user, ident, start.timestamp(), end.timestamp()),
        ).fetchall()
        if len(rows) > 2000:
            raise HTTPException(413, "Calendar view exceeds limit")
        return {
            "items": [dict(row) for row in rows],
            "timezone": item["timezone"],
            "version": item["version"],
        }


def toggle(user, ident, enabled, *, binding=None, expected_version=None):
    with db(write=True) as c:
        revision(c, user)
        require_binding(c, user, binding)
        row = source(c, user, ident)
        if expected_version is not None and row["version"] != expected_version:
            raise HTTPException(409, "Calendar changed; refresh it")
        if bool(row["enabled"]) != enabled:
            c.execute(
                "UPDATE calendar_sources SET enabled=?,version=version+1 WHERE user_id=? AND id=?",
                (int(enabled), user, ident),
            )
            changed(c, user, "calendar.updated", ident)
        return {"enabled": enabled}


def remove(user, ident):
    with db(write=True) as c:
        revision(c, user)
        source(c, user, ident)
        c.execute("DELETE FROM calendar_sources WHERE user_id=? AND id=?", (user, ident))
        changed(c, user, "calendar.updated", ident)
    return {"status": "deleted"}
