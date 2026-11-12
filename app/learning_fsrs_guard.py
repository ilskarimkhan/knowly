"""Bind supplemental FSRS state to the card content and scheduling epoch.

Legacy reviews without a guard stay in history but are not trusted for memory
estimates. Manual card guards are portable; linked cards use a keyed digest of
their source so the digest does not expose a guessable answer to synced devices.
"""

import hashlib
import hmac
import json
import math
import os
import re

from cryptography.fernet import Fernet
from fastapi import HTTPException
from pydantic import ValidationError

GUARD_KEY = "_knowly_fsrs_guard_v1"


def batch_context(c, user):
    links = c.execute(
        "SELECT card_id,task_id,resource_id,question_hash FROM learning_linked_cards WHERE user_id=?",
        (user,),
    ).fetchall()
    return {"links": {row["card_id"]: dict(row) for row in links}, "resources": {}}


def _data(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return None
    return value if isinstance(value, dict) else None


def guard(c, user, card, *, due_at=None, cache=None):
    from app.learning_linked import LINKED_PROMPT

    try:
        due = float(card["due_at"] if due_at is None else due_at)
        if not math.isfinite(due) or due < 0:
            return None
        parts = ["knowly-fsrs-v1", user, card["id"], due.hex()]
        if card["prompt"] != LINKED_PROMPT:
            parts += ["manual", card["prompt"], card["answer"]]
            secret = None
        else:
            from app.learning_linked import question_hash
            from app.study_station import load

            secret = os.getenv("KNOWLY_ENCRYPTION_KEY", "").encode()
            Fernet(secret)
            link = (
                cache["links"].get(card["id"])
                if cache is not None
                else c.execute(
                    "SELECT task_id,resource_id,question_hash FROM learning_linked_cards "
                    "WHERE user_id=? AND card_id=?",
                    (user, card["id"]),
                ).fetchone()
            )
            if not link:
                return None
            reference = (link["task_id"], link["resource_id"])
            resources = cache["resources"] if cache is not None else {}
            if reference not in resources:
                try:
                    station = load(c, user, *reference)
                    row = c.execute(
                        "SELECT content FROM resources WHERE user_id=? AND task_id=? AND id=?",
                        (user, *reference),
                    ).fetchone()
                    resources[reference] = (
                        (
                            hmac.new(
                                secret, row["content"].encode("utf-8"), hashlib.sha256
                            ).hexdigest(),
                            {question_hash(question.id) for question in station["pack"].drills},
                        )
                        if row and isinstance(row["content"], str)
                        else None
                    )
                except HTTPException as error:
                    if error.status_code not in (403, 404, 409):
                        raise
                    resources[reference] = None
                except ValidationError:
                    resources[reference] = None
            entry = resources[reference]
            if entry is None or link["question_hash"] not in entry[1]:
                return None
            parts += [
                "linked",
                link["task_id"],
                link["resource_id"],
                link["question_hash"],
                entry[0],
            ]
        raw = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return (
            hmac.new(secret, raw, hashlib.sha256).hexdigest()
            if secret
            else hashlib.sha256(raw).hexdigest()
        )
    except (KeyError, TypeError, ValueError, OverflowError, UnicodeError):
        return None


def state(c, user, card, review, *, cache=None):
    """Return (FSRSItem or None, explanation); never trust an unbound receipt."""
    from app.fsrs import FSRSItem

    if not review:
        return None, "no_history"
    data = _data(review["result"])
    if (
        not data
        or not isinstance(data.get(GUARD_KEY), str)
        or not re.fullmatch(r"[0-9a-f]{64}", data[GUARD_KEY])
    ):
        return None, "legacy_unverified"
    expected = guard(c, user, card, cache=cache)
    if expected is None:
        return None, "source_unavailable"
    if not hmac.compare_digest(data[GUARD_KEY], expected):
        return None, "changed_or_unverifiable"
    try:
        f = data["fsrs"]
        item = FSRSItem(
            stability=float(f["stability"]),
            difficulty=float(f["difficulty"]),
            retrievability=float(f["retrievability"]),
            interval_days=float(f["interval_days"]),
            state=f["state"],
            repetitions=int(f["repetitions"]),
            lapses=int(f["lapses"]),
            last_reviewed_at=float(f["last_reviewed_at"]),
        )
        if (
            not all(
                math.isfinite(value)
                for value in (
                    item.stability,
                    item.difficulty,
                    item.retrievability,
                    item.interval_days,
                    item.last_reviewed_at,
                )
            )
            or item.stability <= 0
            or not 1 <= item.difficulty <= 10
            or not 0 <= item.retrievability <= 1
            or item.interval_days < 0
            or item.last_reviewed_at < 0
            or item.state not in ("new", "learning", "review", "relearning")
            or item.repetitions < 0
            or not 0 <= item.lapses <= item.repetitions
        ):
            return None, "legacy_unverified"
        return item, "verified"
    except (KeyError, ValueError, TypeError, OverflowError):
        return None, "legacy_unverified"


def public_receipt(value):
    data = _data(value)
    if data is None:
        raise HTTPException(409, "Stored review receipt cannot be verified")
    return {key: item for key, item in data.items() if key != GUARD_KEY}
