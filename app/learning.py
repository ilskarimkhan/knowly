"""Private learning taxonomy and a transparent, user-rated review schedule."""

from __future__ import annotations

import hashlib
import json
import time
import unicodedata
from typing import Any
from uuid import uuid4

from fastapi import HTTPException

from app.db import changed, db, revision
from app.privacy import active

INTERVALS = (1, 3, 7, 14, 30, 60)


def label(value):
    value = unicodedata.normalize("NFKC", value).strip()
    if not value or len(value) > 120:
        raise HTTPException(422, "Use a non-empty name of at most 120 characters")
    return value, value.casefold()


def owned(c, user, table, ident):
    if table not in ("learning_subjects", "learning_topics", "learning_cards"):
        raise ValueError("Unknown learning table")
    row = c.execute(f"SELECT * FROM {table} WHERE user_id=? AND id=?", (user, ident)).fetchone()
    if not row:
        raise HTTPException(404, "Learning item not found")
    return row


def create_subject(user, name):
    name, key = label(name)
    with db(write=True) as c:
        revision(c, user)
        active(c, user)
        if (
            c.execute(
                "SELECT count(*) AS n FROM learning_subjects WHERE user_id=?", (user,)
            ).fetchone()["n"]
            >= 100
        ):
            raise HTTPException(429, "Subject limit reached")
        if c.execute(
            "SELECT 1 FROM learning_subjects WHERE user_id=? AND name_key=?", (user, key)
        ).fetchone():
            raise HTTPException(409, "Subject already exists")
        ident = str(uuid4())
        c.execute(
            "INSERT INTO learning_subjects VALUES(?,?,?,?,1,?)",
            (ident, user, name, key, time.time()),
        )
        changed(c, user, "learning.subject.created", ident)
        return {"id": ident, "name": name, "version": 1}


def list_subjects(user):
    with db(read_only=True) as c:
        active(c, user)
        return [
            dict(row)
            for row in c.execute(
                "SELECT id,name,version FROM learning_subjects WHERE user_id=? ORDER BY name_key,id LIMIT 100",
                (user,),
            ).fetchall()
        ]


def create_topic(user, subject, name):
    name, key = label(name)
    with db(write=True) as c:
        revision(c, user)
        active(c, user)
        owned(c, user, "learning_subjects", subject)
        if (
            c.execute(
                "SELECT count(*) AS n FROM learning_topics WHERE user_id=?", (user,)
            ).fetchone()["n"]
            >= 2000
        ):
            raise HTTPException(429, "Topic limit reached")
        if c.execute(
            "SELECT 1 FROM learning_topics WHERE user_id=? AND subject_id=? AND name_key=?",
            (user, subject, key),
        ).fetchone():
            raise HTTPException(409, "Topic already exists")
        ident = str(uuid4())
        c.execute(
            "INSERT INTO learning_topics VALUES(?,?,?,?,?,1,?)",
            (ident, user, subject, name, key, time.time()),
        )
        changed(c, user, "learning.topic.created", ident)
        return {"id": ident, "subject_id": subject, "name": name, "version": 1}


def list_topics(user, subject):
    with db(read_only=True) as c:
        active(c, user)
        owned(c, user, "learning_subjects", subject)
        return [
            dict(row)
            for row in c.execute(
                "SELECT id,subject_id,name,version FROM learning_topics WHERE user_id=? AND subject_id=? ORDER BY name_key,id LIMIT 2000",
                (user, subject),
            ).fetchall()
        ]


def rename(user, table, ident, name, version):
    name, key = label(name)
    with db(write=True) as c:
        revision(c, user)
        active(c, user)
        item = owned(c, user, table, ident)
        if item["version"] != version:
            raise HTTPException(409, "Item changed; reload it")
        scope = " AND subject_id=?" if table == "learning_topics" else ""
        args = (user, key, ident, item["subject_id"]) if scope else (user, key, ident)
        if c.execute(
            f"SELECT 1 FROM {table} WHERE user_id=? AND name_key=? AND id<>?" + scope, args
        ).fetchone():
            raise HTTPException(409, "Name already exists")
        c.execute(
            f"UPDATE {table} SET name=?,name_key=?,version=version+1 WHERE user_id=? AND id=?",
            (name, key, user, ident),
        )
        kind = "topic" if table == "learning_topics" else "subject"
        changed(c, user, f"learning.{kind}.renamed", ident)
        return {"id": ident, "name": name, "version": version + 1}


def delete_taxonomy(user, table, ident, version):
    with db(write=True) as c:
        revision(c, user)
        active(c, user)
        item = owned(c, user, table, ident)
        if item["version"] != version:
            raise HTTPException(409, "Item changed; reload it")
        if table == "learning_subjects":
            used = c.execute(
                "SELECT 1 FROM learning_topics WHERE user_id=? AND subject_id=? LIMIT 1",
                (user, ident),
            ).fetchone()
        else:
            used = c.execute(
                "SELECT 1 FROM learning_cards WHERE user_id=? AND topic_id=? UNION ALL SELECT 1 FROM learning_task_topics WHERE user_id=? AND topic_id=? LIMIT 1",
                (user, ident, user, ident),
            ).fetchone()
        if used:
            raise HTTPException(409, "Remove or move linked items first")
        c.execute(f"DELETE FROM {table} WHERE user_id=? AND id=?", (user, ident))
        kind = "topic" if table == "learning_topics" else "subject"
        changed(c, user, f"learning.{kind}.deleted", ident)
    return {"deleted": True}


def link_task(user, task, topic):
    from app.service import owned_task

    with db(write=True) as c:
        revision(c, user)
        active(c, user)
        owned_task(c, user, task)
        if topic is None:
            result = c.execute(
                "DELETE FROM learning_task_topics WHERE user_id=? AND task_id=?", (user, task)
            )
            if result.rowcount:
                changed(c, user, "learning.task.unlinked", task)
            return {"topic_id": None}
        owned(c, user, "learning_topics", topic)
        existing = c.execute(
            "SELECT topic_id FROM learning_task_topics WHERE user_id=? AND task_id=?", (user, task)
        ).fetchone()
        if not existing or existing["topic_id"] != topic:
            c.execute(
                "INSERT INTO learning_task_topics VALUES(?,?,?) ON CONFLICT(user_id,task_id) DO UPDATE SET topic_id=excluded.topic_id",
                (user, task, topic),
            )
            changed(c, user, "learning.task.linked", task)
        return {"topic_id": topic}


def get_task_topic(user, task):
    from app.service import owned_task

    with db(read_only=True) as c:
        active(c, user)
        owned_task(c, user, task)
        row = c.execute(
            "SELECT topic_id FROM learning_task_topics WHERE user_id=? AND task_id=?", (user, task)
        ).fetchone()
        return {"topic_id": row["topic_id"] if row else None}


def create_card(user, body):
    from app.learning_linked import LINKED_PROMPT

    if body.prompt.strip() == LINKED_PROMPT:
        raise HTTPException(422, "Reserved card prompt")
    now = time.time()
    with db(write=True) as c:
        revision(c, user)
        active(c, user)
        owned(c, user, "learning_topics", body.topic_id)
        if (
            c.execute(
                "SELECT count(*) AS n FROM learning_cards WHERE user_id=?", (user,)
            ).fetchone()["n"]
            >= 5000
        ):
            raise HTTPException(429, "Card limit reached")
        ident = str(uuid4())
        c.execute(
            "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
            (
                ident,
                user,
                body.topic_id,
                body.kind,
                body.prompt.strip(),
                body.answer.strip(),
                body.note.strip(),
                now,
                now,
            ),
        )
        changed(c, user, "learning.card.created", ident)
        return {
            "id": ident,
            "topic_id": body.topic_id,
            "kind": body.kind,
            "due_at": now,
            "version": 1,
        }


def cards(user, topic=None, due=False, limit=50, archived=False, after_due=None, after_id=None):
    from app.learning_linked import listed

    with db(read_only=True) as c:
        active(c, user)
        if topic is not None:
            owned(c, user, "learning_topics", topic)
        where = " AND topic_id=?" if topic else ""
        args = [user, int(archived)] + ([topic] if topic else [])
        if due:
            where += " AND due_at<=?"
            args.append(time.time())
        if (after_due is None) != (after_id is None):
            raise HTTPException(422, "Both cursor fields are required")
        if after_due is not None:
            where += " AND (due_at>? OR (due_at=? AND id>?))"
            args.extend((after_due, after_due, after_id))
        args.append(limit)
        rows = c.execute(
            "SELECT id,topic_id,kind,prompt,due_at,box,version FROM learning_cards WHERE user_id=? AND archived=?"
            + where
            + " ORDER BY due_at,id LIMIT ?",
            tuple(args),
        ).fetchall()
        result = [listed(c, user, row) for row in rows]
        for item in result:
            item.pop("answer", None)
            item.pop("note", None)
        return result


def reveal(user, ident):
    from app.learning_linked import resolve

    with db(read_only=True) as c:
        active(c, user)
        row, _ = resolve(c, user, owned(c, user, "learning_cards", ident))
        return {
            k: row[k]
            for k in (
                "id",
                "topic_id",
                "kind",
                "prompt",
                "answer",
                "note",
                "due_at",
                "box",
                "version",
                "archived",
            )
        }


def review(user, ident, body, binding=None):
    from app.learning_linked import resolve

    now = time.time()
    fingerprint = hashlib.sha256(
        json.dumps([ident, body.rating, body.expected_version], separators=(",", ":")).encode()
    ).hexdigest()
    with db(write=True) as c:
        revision(c, user)
        active(c, user)
        if binding is not None:
            from app.telegram_navigation import access

            if not access(c, user, *binding):
                raise HTTPException(403, "Private chat no longer bound")
        raw_card = owned(c, user, "learning_cards", ident)
        card, _ = resolve(c, user, raw_card)
        old = c.execute(
            "SELECT fingerprint,result FROM learning_reviews WHERE user_id=? AND request_id=?",
            (user, body.request_id),
        ).fetchone()
        if old:
            if old["fingerprint"] != fingerprint:
                raise HTTPException(409, "Request id already used")
            from app.learning_fsrs_guard import public_receipt

            return public_receipt(old["result"])
        if card["archived"] or card["version"] != body.expected_version:
            raise HTTPException(409, "Card changed or archived; reload it")
        if body.rating == "again":
            box, due_at = 0, now + 600
        elif body.rating == "hard":
            box, due_at = max(0, card["box"] - 1), now + 86400
        else:
            box = min(6, card["box"] + (2 if body.rating == "easy" else 1))
            due_at = now + INTERVALS[box - 1] * 86400
        prev_row = c.execute(
            "SELECT result FROM learning_reviews WHERE user_id=? AND card_id=? ORDER BY reviewed_at DESC, id DESC LIMIT 1",
            (user, ident),
        ).fetchone()
        from app.learning_fsrs_guard import GUARD_KEY, guard, state

        prev_fsrs, _ = state(c, user, raw_card, prev_row)

        from app.fsrs import step as fsrs_step

        fsrs_next = fsrs_step(prev_fsrs, body.rating, now)
        result = {
            "id": ident,
            "rating": body.rating,
            "box": box,
            "due_at": due_at,
            "previous_due_at": card["due_at"],
            "version": card["version"] + 1,
            "fsrs": fsrs_next.to_dict(),
        }
        c.execute(
            "UPDATE learning_cards SET box=?,due_at=?,version=version+1 WHERE user_id=? AND id=?",
            (box, due_at, user, ident),
        )
        c.execute(
            "INSERT INTO learning_reviews VALUES(?,?,?,?,?,?,?,?)",
            (
                str(uuid4()),
                user,
                ident,
                body.request_id,
                fingerprint,
                body.rating,
                now,
                json.dumps(
                    {**result, GUARD_KEY: guard(c, user, raw_card, due_at=due_at)},
                    separators=(",", ":"),
                ),
            ),
        )
        changed(c, user, "learning.card.reviewed", ident)
        return result


def archive(user, ident, version, archived, binding=None):
    with db(write=True) as c:
        revision(c, user)
        active(c, user)
        if binding is not None:
            from app.telegram_navigation import access

            if not access(c, user, *binding):
                raise HTTPException(403, "Private chat no longer bound")
        row = owned(c, user, "learning_cards", ident)
        if row["version"] != version:
            raise HTTPException(409, "Card changed; reload it")
        c.execute(
            "UPDATE learning_cards SET archived=?,version=version+1 WHERE user_id=? AND id=?",
            (int(archived), user, ident),
        )
        changed(c, user, "learning.card.archived", ident)
        return {"id": ident, "archived": archived, "version": version + 1}


def delete_card(user, ident, version, binding=None):
    with db(write=True) as c:
        revision(c, user)
        active(c, user)
        if binding is not None:
            from app.telegram_navigation import access

            if not access(c, user, *binding):
                raise HTTPException(403, "Private chat no longer bound")
        row = owned(c, user, "learning_cards", ident)
        if row["version"] != version:
            raise HTTPException(409, "Card changed; reload it")
        c.execute("DELETE FROM learning_cards WHERE user_id=? AND id=?", (user, ident))
        changed(c, user, "learning.card.deleted", ident)
    return {"deleted": True}


def update_card(user, ident, body, binding=None):
    from app.learning_linked import LINKED_PROMPT

    if body.prompt.strip() == LINKED_PROMPT:
        raise HTTPException(422, "Reserved card prompt")
    with db(write=True) as c:
        revision(c, user)
        active(c, user)
        if binding is not None:
            from app.telegram_navigation import access

            if not access(c, user, *binding):
                raise HTTPException(403, "Private chat no longer bound")
        row = owned(c, user, "learning_cards", ident)
        if (
            row["prompt"] == LINKED_PROMPT
            or c.execute(
                "SELECT 1 FROM learning_linked_cards WHERE user_id=? AND card_id=?", (user, ident)
            ).fetchone()
        ):
            raise HTTPException(409, "Linked cards cannot be edited; archive or delete the card")
        if row["version"] != body.expected_version:
            raise HTTPException(409, "Card changed; reload it")
        owned(c, user, "learning_topics", body.topic_id)
        # Editing the learning content makes it due again; history remains historical.
        content_changed = (
            row["prompt"] != body.prompt.strip() or row["answer"] != body.answer.strip()
        )
        due_at, box = (time.time(), 0) if content_changed else (row["due_at"], row["box"])
        if content_changed:
            # Even a clock collision or reverting text must not revive an old FSRS state.
            import math

            latest = c.execute(
                "SELECT result FROM learning_reviews WHERE user_id=? AND card_id=? "
                "ORDER BY reviewed_at DESC,id DESC LIMIT 1",
                (user, ident),
            ).fetchone()
            forbidden = {float(row["due_at"])}
            if latest:
                try:
                    receipt = (
                        json.loads(latest["result"])
                        if isinstance(latest["result"], str)
                        else latest["result"]
                    )
                    forbidden.add(float(receipt["due_at"]))
                except (KeyError, TypeError, ValueError, OverflowError):
                    pass
            while due_at in forbidden:
                due_at = math.nextafter(due_at, math.inf)
        c.execute(
            "UPDATE learning_cards SET topic_id=?,kind=?,prompt=?,answer=?,note=?,due_at=?,box=?,version=version+1 WHERE user_id=? AND id=?",
            (
                body.topic_id,
                body.kind,
                body.prompt.strip(),
                body.answer.strip(),
                body.note.strip(),
                due_at,
                box,
                user,
                ident,
            ),
        )
        changed(c, user, "learning.card.updated", ident)
        return {"id": ident, "version": row["version"] + 1, "due_at": due_at, "box": box}


def history(user, ident, limit):
    with db(read_only=True) as c:
        active(c, user)
        owned(c, user, "learning_cards", ident)
        rows = c.execute(
            "SELECT rating,reviewed_at,result FROM learning_reviews WHERE user_id=? AND card_id=? ORDER BY reviewed_at DESC,id DESC LIMIT ?",
            (user, ident, limit),
        ).fetchall()
        result = []
        for row in rows:
            try:
                imported = json.loads(row["result"]).get("imported") is True
            except (ValueError, TypeError, AttributeError):
                imported = False
            result.append(
                {"rating": row["rating"], "reviewed_at": row["reviewed_at"], "imported": imported}
            )
        return result


def create_from_telegram(user, binding, message_id, text):
    """A user-entered private command is saved once, independently of AI extraction."""
    from app.telegram_navigation import access

    parts = [part.strip() for part in text.split("|", 3)]
    if len(parts) != 4 or any(not part for part in parts):
        raise HTTPException(422, "Expected subject | topic | question | answer")
    subject, subject_key = label(parts[0])
    topic, topic_key = label(parts[1])
    prompt, answer = parts[2:]
    from app.learning_linked import LINKED_PROMPT

    if prompt == LINKED_PROMPT:
        raise HTTPException(422, "Reserved card prompt")
    if len(prompt) > 2000 or len(answer) > 4000:
        raise HTTPException(422, "Question or answer is too long")
    fingerprint = hashlib.sha256(text.encode()).hexdigest()
    with db(write=True) as c:
        revision(c, user)
        active(c, user)
        if not access(c, user, *binding):
            raise HTTPException(403, "Private chat no longer bound")
        request_id = "telegram:" + message_id
        receipt = c.execute(
            "SELECT fingerprint,card_id FROM learning_creation_receipts WHERE user_id=? AND request_id=?",
            (user, request_id),
        ).fetchone()
        if receipt:
            if receipt["fingerprint"] != fingerprint:
                raise HTTPException(409, "Command changed")
            return {"id": receipt["card_id"], "replayed": True}
        if (
            c.execute(
                "SELECT count(*) AS n FROM learning_cards WHERE user_id=?", (user,)
            ).fetchone()["n"]
            >= 5000
        ):
            raise HTTPException(429, "Card limit reached")
        now = time.time()
        row = c.execute(
            "SELECT id FROM learning_subjects WHERE user_id=? AND name_key=?", (user, subject_key)
        ).fetchone()
        if row:
            subject_id = row["id"]
        else:
            if (
                c.execute(
                    "SELECT count(*) AS n FROM learning_subjects WHERE user_id=?", (user,)
                ).fetchone()["n"]
                >= 100
            ):
                raise HTTPException(429, "Subject limit reached")
            subject_id = str(uuid4())
            c.execute(
                "INSERT INTO learning_subjects VALUES(?,?,?,?,1,?)",
                (subject_id, user, subject, subject_key, now),
            )
        row = c.execute(
            "SELECT id FROM learning_topics WHERE user_id=? AND subject_id=? AND name_key=?",
            (user, subject_id, topic_key),
        ).fetchone()
        if row:
            topic_id = row["id"]
        else:
            if (
                c.execute(
                    "SELECT count(*) AS n FROM learning_topics WHERE user_id=?", (user,)
                ).fetchone()["n"]
                >= 2000
            ):
                raise HTTPException(429, "Topic limit reached")
            topic_id = str(uuid4())
            c.execute(
                "INSERT INTO learning_topics VALUES(?,?,?,?,?,1,?)",
                (topic_id, user, subject_id, topic, topic_key, now),
            )
        ident = str(uuid4())
        c.execute(
            "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
            (ident, user, topic_id, "mistake", prompt, answer, "", now, now),
        )
        c.execute(
            "INSERT INTO learning_creation_receipts VALUES(?,?,?,?)",
            (user, request_id, fingerprint, ident),
        )
        changed(c, user, "learning.card.created", ident)
        return {"id": ident, "replayed": False}


def overview(user):
    """Counts are study activity, not a measurement of mastery."""
    now = time.time()
    with db(read_only=True) as c:
        active(c, user)
        rows = c.execute(
            "SELECT s.id AS subject_id,s.name AS subject,t.id AS topic_id,t.name AS topic,COUNT(k.id) AS cards,COALESCE(SUM(CASE WHEN k.due_at<=? THEN 1 ELSE 0 END),0) AS due "
            "FROM learning_subjects s JOIN learning_topics t ON t.subject_id=s.id AND t.user_id=s.user_id "
            "LEFT JOIN learning_cards k ON k.topic_id=t.id AND k.user_id=t.user_id AND k.archived=0 "
            "WHERE s.user_id=? GROUP BY s.id,s.name,s.name_key,t.id,t.name,t.name_key ORDER BY s.name_key,t.name_key,t.id LIMIT 2000",
            (now, user),
        ).fetchall()
        return [dict(row) for row in rows]


def drill_mistakes(user, task_id):
    """Show only current permitted resources; do not persist derived question text."""
    from app.study_station import load, review_question_ids

    with db(read_only=True) as c:
        station = load(c, user, task_id)
        wrong = set(review_question_ids(c, user, station))
        return [
            {
                "id": q.id,
                "question": q.question,
                "correct_answer": q.options[q.answer_index],
                "explanation": q.explanation,
            }
            for q in station["pack"].drills
            if q.id in wrong
        ]


def activity_report(user, days=30, now=None):
    """Account-local self-ratings and timing, never an efficacy or mastery score."""
    now = time.time() if now is None else now
    with db(read_only=True) as c:
        active(c, user)
        rows = c.execute(
            "SELECT rating,reviewed_at,result FROM learning_reviews WHERE user_id=? AND reviewed_at>=? AND reviewed_at<=? ORDER BY reviewed_at DESC,id DESC LIMIT 5001",
            (user, now - days * 86400, now),
        ).fetchall()
    truncated = len(rows) > 5000
    rows = rows[:5000]
    ratings = {"again": 0, "hard": 0, "good": 0, "easy": 0}
    timing = {"early": 0, "on_time": 0, "late": 0, "unknown": 0}
    imported_count = 0
    for row in rows:
        if row["rating"] in ratings:
            ratings[row["rating"]] += 1
        try:
            details = json.loads(row["result"])
            if details.get("imported") is True:
                imported_count += 1
            due = details.get("previous_due_at")
            if type(due) not in (int, float) or not 0 <= due < 100000000000:
                raise ValueError()
            delay = row["reviewed_at"] - due
            timing["early" if delay < 0 else "on_time" if delay <= 86400 else "late"] += 1
        except (TypeError, ValueError, AttributeError):
            timing["unknown"] += 1
    return {
        "days": days,
        "review_count": len(rows),
        "imported_count": imported_count,
        "ratings": ratings,
        "timing": timing,
        "truncated": truncated,
        "interpretation": "self_reported_not_mastery",
    }


def fsrs_card_state(user, card_id):
    from app.fsrs import (
        DEFAULT_TARGET_RETENTION,
        INTERPRETATION,
        card_retrievability_now,
        intervals_preview,
    )
    from app.learning_fsrs_guard import state

    now = time.time()
    with db(read_only=True) as c:
        active(c, user)
        card = owned(c, user, "learning_cards", card_id)
        row = c.execute(
            "SELECT result, reviewed_at FROM learning_reviews WHERE user_id=? AND card_id=? ORDER BY reviewed_at DESC, id DESC LIMIT 1",
            (user, card_id),
        ).fetchone()

        item, history_status = state(c, user, card, row)

        if item is not None:
            r_now = card_retrievability_now(item, now)
            state_dict = item.to_dict()
            state_dict["current_retrievability"] = round(r_now, 4)
            preview = intervals_preview(item, now)
        else:
            state_dict = {
                "stability": None,
                "difficulty": None,
                "retrievability": None,
                "interval_days": None,
                "state": "new",
                "repetitions": 0,
                "lapses": 0,
                "last_reviewed_at": None,
                "current_retrievability": 1.0 if history_status == "no_history" else None,
            }
            preview = intervals_preview(None, now)

        return {
            "card_id": card_id,
            "version": card["version"],
            "box": card["box"],
            "due_at": card["due_at"],
            "fsrs": state_dict,
            "fsrs_history_status": history_status,
            "next_intervals": preview,
            "target_retention": DEFAULT_TARGET_RETENTION,
            "interpretation": INTERPRETATION,
        }


def fsrs_deck_analytics(user, topic_id=None):
    from app.fsrs import (
        DEFAULT_TARGET_RETENTION,
        INTERPRETATION,
        card_retrievability_now,
    )
    from app.learning_fsrs_guard import batch_context, state

    now = time.time()
    with db(read_only=True) as c:
        active(c, user)
        where = " AND topic_id=?" if topic_id else ""
        args = [user] + ([topic_id] if topic_id else [])
        if topic_id:
            owned(c, user, "learning_topics", topic_id)

        card_rows = c.execute(
            "SELECT id, box, due_at, prompt, answer FROM learning_cards WHERE user_id=? AND archived=0"
            + where,
            tuple(args),
        ).fetchall()

        total_cards = len(card_rows)
        if total_cards == 0:
            return {
                "total_cards": 0,
                "new_cards": 0,
                "learning_cards": 0,
                "review_cards": 0,
                "relearning_cards": 0,
                "due_cards": 0,
                "unverified_history_cards": 0,
                "average_retrievability": None,
                "average_stability_days": None,
                "average_difficulty": None,
                "retention_distribution": {
                    "high": 0,
                    "medium": 0,
                    "low": 0,
                },
                "target_retention": DEFAULT_TARGET_RETENTION,
                "interpretation": INTERPRETATION,
            }

        review_rows = c.execute(
            "SELECT card_id, result, reviewed_at FROM learning_reviews WHERE user_id=? ORDER BY reviewed_at DESC, id DESC",
            (user,),
        ).fetchall()

        latest_by_card = {}
        for r in review_rows:
            cid = r["card_id"]
            if cid not in latest_by_card:
                latest_by_card[cid] = r

        fsrs_cache = batch_context(c, user)

        new_count = 0
        learning_count = 0
        review_count = 0
        relearning_count = 0
        due_count = 0
        unverified_count = 0

        stabilities = []
        difficulties = []
        retrievabilities = []
        retention_dist = {"high": 0, "medium": 0, "low": 0}

        for card in card_rows:
            cid = card["id"]
            due_at = card["due_at"]
            if due_at <= now:
                due_count += 1

            lr = latest_by_card.get(cid)
            item, history_status = state(c, user, card, lr, cache=fsrs_cache)
            if history_status not in ("verified", "no_history"):
                unverified_count += 1

            if item is None:
                new_count += 1
            else:
                if item.state == "learning":
                    learning_count += 1
                elif item.state == "review":
                    review_count += 1
                elif item.state == "relearning":
                    relearning_count += 1
                else:
                    new_count += 1

                r_curr = card_retrievability_now(item, now)
                retrievabilities.append(r_curr)
                stabilities.append(item.stability)
                difficulties.append(item.difficulty)

                if r_curr >= 0.90:
                    retention_dist["high"] += 1
                elif r_curr >= 0.70:
                    retention_dist["medium"] += 1
                else:
                    retention_dist["low"] += 1

        avg_r = (
            round(sum(retrievabilities) / len(retrievabilities), 4) if retrievabilities else None
        )
        avg_s = round(sum(stabilities) / len(stabilities), 2) if stabilities else None
        avg_d = round(sum(difficulties) / len(difficulties), 2) if difficulties else None

        return {
            "total_cards": total_cards,
            "new_cards": new_count,
            "learning_cards": learning_count,
            "review_cards": review_count,
            "relearning_cards": relearning_count,
            "due_cards": due_count,
            "unverified_history_cards": unverified_count,
            "average_retrievability": avg_r,
            "average_stability_days": avg_s,
            "average_difficulty": avg_d,
            "retention_distribution": retention_dist,
            "target_retention": DEFAULT_TARGET_RETENTION,
            "interpretation": INTERPRETATION,
        }


def adaptive_study_session(
    user,
    topic_id=None,
    limit=20,
    max_new=5,
    target_retention=0.90,
):
    """Select and order cards for an adaptive study session based on FSRS retention, lapses, mistakes, and topic interleaving."""
    from collections import deque

    from app.fsrs import (
        DEFAULT_TARGET_RETENTION,
        card_retrievability_now,
    )
    from app.learning_fsrs_guard import batch_context, state
    from app.learning_linked import listed

    target_r = max(
        0.70,
        min(0.98, target_retention if target_retention is not None else DEFAULT_TARGET_RETENTION),
    )
    now = time.time()

    with db(read_only=True) as c:
        active(c, user)
        where = " AND topic_id=?" if topic_id else ""
        args = [user] + ([topic_id] if topic_id else [])
        if topic_id:
            owned(c, user, "learning_topics", topic_id)

        rows = c.execute(
            "SELECT * FROM learning_cards WHERE user_id=? AND archived=0" + where,
            tuple(args),
        ).fetchall()

        if not rows:
            return {
                "session_id": str(uuid4()),
                "cards": [],
                "total_cards": 0,
                "counts": {
                    "due_review": 0,
                    "new": 0,
                    "early_review": 0,
                    "mistakes": 0,
                },
                "topics_included": [],
                "target_retention": target_r,
                "interleaved": False,
                "interpretation": "adaptive_session_retrieval_priority_heuristic",
            }

        review_rows = c.execute(
            "SELECT card_id, result, reviewed_at FROM learning_reviews WHERE user_id=? ORDER BY reviewed_at DESC, id DESC",
            (user,),
        ).fetchall()

        latest_by_card = {}
        for r in review_rows:
            cid = r["card_id"]
            if cid not in latest_by_card:
                latest_by_card[cid] = r

        fsrs_cache = batch_context(c, user)

        due_pool = []
        new_pool = []
        early_pool = []

        for row in rows:
            cid = row["id"]
            kind = row["kind"]
            due_at = row["due_at"]

            lr = latest_by_card.get(cid)
            item, history_status = state(c, user, row, lr, cache=fsrs_cache)

            sanitized = listed(c, user, row)
            sanitized.pop("answer", None)
            sanitized.pop("note", None)
            sanitized["fsrs_history_status"] = history_status

            if item is None:
                priority = 10.0 + (5.0 if kind == "mistake" else 0.0)
                sanitized["current_retrievability"] = (
                    1.0 if history_status == "no_history" else None
                )
                sanitized["priority_score"] = round(priority, 2)
                sanitized["is_new"] = True
                sanitized["fsrs_state"] = "new"
                new_pool.append((priority, sanitized))
            else:
                r_curr = card_retrievability_now(item, now)
                sanitized["current_retrievability"] = round(r_curr, 4)
                sanitized["is_new"] = False
                sanitized["fsrs_state"] = item.state

                urgency = max(0.0, target_r - r_curr) * 20.0
                overdue_days = max(0.0, (now - due_at) / 86400.0)
                overdue_score = min(10.0, overdue_days * 2.0)
                mistake_bonus = 4.0 if kind == "mistake" else 0.0
                lapse_bonus = min(6.0, item.lapses * 2.0)
                diff_bonus = max(0.0, (item.difficulty - 5.0) * 0.5)

                priority = urgency + overdue_score + mistake_bonus + lapse_bonus + diff_bonus
                is_due = (due_at <= now) or (r_curr < target_r)

                if is_due:
                    priority += 15.0
                    sanitized["priority_score"] = round(priority, 2)
                    due_pool.append((priority, sanitized))
                else:
                    sanitized["priority_score"] = round(priority, 2)
                    early_pool.append((r_curr, sanitized))

        due_pool.sort(key=lambda x: x[0], reverse=True)
        new_pool.sort(key=lambda x: x[0], reverse=True)
        early_pool.sort(key=lambda x: x[0])

        selected_new = [card for _, card in new_pool[:max_new]]
        remaining_budget = max(0, limit - len(selected_new))
        selected_due = [card for _, card in due_pool[:remaining_budget]]

        selected_early = []
        if len(selected_due) + len(selected_new) < limit:
            needed = limit - len(selected_due) - len(selected_new)
            selected_early = [card for _, card in early_pool[:needed]]

        selected_candidates = selected_due + selected_early + selected_new

        by_topic = {}
        for card in selected_candidates:
            top = card["topic_id"]
            if top not in by_topic:
                by_topic[top] = deque()
            by_topic[top].append(card)

        final_cards = []
        topics_keys = list(by_topic.keys())
        is_interleaved = len(topics_keys) > 1

        while any(len(q) > 0 for q in by_topic.values()):
            for top in topics_keys:
                if by_topic[top]:
                    final_cards.append(by_topic[top].popleft())

        count_due = sum(1 for c in final_cards if not c["is_new"] and c["priority_score"] >= 15.0)
        count_new = sum(1 for c in final_cards if c["is_new"])
        count_early = sum(1 for c in final_cards if not c["is_new"] and c["priority_score"] < 15.0)
        count_mistakes = sum(1 for c in final_cards if c.get("kind") == "mistake")

        return {
            "session_id": str(uuid4()),
            "cards": final_cards,
            "total_cards": len(final_cards),
            "counts": {
                "due_review": count_due,
                "new": count_new,
                "early_review": count_early,
                "mistakes": count_mistakes,
            },
            "topics_included": topics_keys,
            "target_retention": target_r,
            "interleaved": is_interleaved,
            "interpretation": "adaptive_session_retrieval_priority_heuristic",
        }


def due_fsrs_review_summary(c, user: str, now_ts: float | None = None) -> dict[str, Any] | None:
    """Calculates due FSRS review metrics to integrate spaced repetition into daily planner."""
    from app.learning_linked import LINKED_PROMPT, resolve

    if now_ts is None:
        now_ts = time.time()

    rows = c.execute(
        "SELECT k.*, s.name AS subject, t.name AS topic, lk.resource_id "
        "FROM learning_cards k "
        "LEFT JOIN learning_topics t ON t.id=k.topic_id AND t.user_id=k.user_id "
        "LEFT JOIN learning_subjects s ON s.id=t.subject_id AND s.user_id=k.user_id "
        "LEFT JOIN learning_linked_cards lk ON lk.user_id=k.user_id AND lk.card_id=k.id "
        "WHERE k.user_id=? AND k.archived=0 AND k.due_at<=?",
        (user, now_ts),
    ).fetchall()

    due_count = 0
    topic_counts: dict[tuple[str, str], int] = {}
    for row in rows:
        if row["resource_id"] is not None or row["prompt"] == LINKED_PROMPT:
            try:
                resolve(c, user, row)
            except HTTPException as error:
                if error.status_code in (403, 404, 409):
                    continue
                raise
        due_count += 1
        if row["topic"] and row["subject"]:
            key = (row["subject"], row["topic"])
            topic_counts[key] = topic_counts.get(key, 0) + 1

    if not due_count:
        return None

    if topic_counts:
        subject, topic = max(topic_counts, key=lambda k: topic_counts[k])
    else:
        subject, topic = "Повторение", "Материалы"
    recommended_minutes = min(25, max(10, (due_count * 3) // 2))

    return {
        "due_count": due_count,
        "subject": subject,
        "topic": topic,
        "recommended_minutes": recommended_minutes,
        "now": now_ts,
    }
