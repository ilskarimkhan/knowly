"""Explicit, additive transfer of manual review cards from a Knowly export."""

import hashlib
import json
import time
from uuid import UUID, uuid4

from fastapi import HTTPException

from app.db import changed, db, revision
from app.learning import label
from app.learning_export import MAX_BYTES, MAX_ROWS
from app.learning_linked import LINKED_PROMPT
from app.privacy import active


def _reject_nonfinite(_):
    raise ValueError("Non-finite number")


def parse(data):
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Learning import exceeds the size limit")
    try:
        bundle = json.loads(data, parse_constant=_reject_nonfinite)
        if (
            not isinstance(bundle, dict)
            or bundle.get("format") != "knowly-learning"
            or type(bundle.get("version")) is not int
            or bundle["version"] != 1
        ):
            raise ValueError()
        for key in ("subjects", "topics", "cards", "reviews", "task_topics"):
            if not isinstance(bundle.get(key), list) or len(bundle[key]) > MAX_ROWS:
                raise ValueError()
        subjects, topics, cards = {}, {}, []
        for item in bundle["subjects"]:
            ident = str(UUID(item["id"]))
            if ident in subjects or not isinstance(item["name"], str):
                raise ValueError()
            subjects[ident] = label(item["name"])
        for item in bundle["topics"]:
            ident, parent = str(UUID(item["id"])), str(UUID(item["subject_id"]))
            if ident in topics or parent not in subjects or not isinstance(item["name"], str):
                raise ValueError()
            topics[ident] = (parent, *label(item["name"]))
        seen = set()
        linked = 0
        for item in bundle["cards"]:
            ident, topic = str(UUID(item["id"])), str(UUID(item["topic_id"]))
            if ident in seen or topic not in topics:
                raise ValueError()
            seen.add(ident)
            if item.get("source_reference") is not None or item.get("prompt") in (
                None,
                LINKED_PROMPT,
            ):
                linked += 1
                continue
            prompt, answer, note = item["prompt"], item["answer"], item["note"]
            archived = item["archived"]
            if (
                item["kind"] not in ("mistake", "flashcard")
                or not all(isinstance(v, str) for v in (prompt, answer, note))
                or type(archived) is not int
                or archived not in (0, 1)
                or not prompt.strip()
                or not answer.strip()
                or len(prompt) > 2000
                or len(answer) > 4000
                or len(note) > 4000
            ):
                raise ValueError()
            cards.append(
                (topic, item["kind"], prompt.strip(), answer.strip(), note.strip(), archived)
            )
        return {
            "subjects": subjects,
            "topics": topics,
            "cards": cards,
            "skipped_linked_cards": linked,
            "skipped_reviews": len(bundle["reviews"]),
            "skipped_task_links": len(bundle["task_topics"]),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        UnicodeError,
        RecursionError,
        HTTPException,
    ):
        raise HTTPException(422, "Invalid Knowly learning export") from None


def preview(user, data):
    bundle = parse(data)
    with db(read_only=True) as c:
        active(c, user)
        row = c.execute("SELECT revision FROM user_state WHERE user_id=?", (user,)).fetchone()
    return {
        "sha256": bundle["sha256"],
        "revision": row["revision"] if row else 0,
        "subjects": len(bundle["subjects"]),
        "topics": len(bundle["topics"]),
        "manual_cards": len(bundle["cards"]),
        "archived_manual_cards": sum(card[5] for card in bundle["cards"]),
        "schedule_reset": True,
        "skipped_linked_cards": bundle["skipped_linked_cards"],
        "skipped_reviews": bundle["skipped_reviews"],
        "skipped_task_links": bundle["skipped_task_links"],
    }


def apply(user, data, expected_hash, expected_revision, request_id):
    bundle = parse(data)
    if bundle["sha256"] != expected_hash:
        raise HTTPException(409, "File changed since preview")
    receipt_id = "learning-import:" + str(request_id)
    fingerprint = bundle["sha256"]
    with db(write=True) as c:
        current = revision(c, user)
        old = c.execute(
            "SELECT fingerprint,response FROM sync_receipts WHERE user_id=? AND operation_id=?",
            (user, receipt_id),
        ).fetchone()
        if old:
            if old["fingerprint"] != fingerprint:
                raise HTTPException(409, "Request id already used for a different file")
            return {**json.loads(old["response"]), "replayed": True}
        if current != expected_revision:
            raise HTTPException(409, "Learning data changed; preview again")
        now = time.time()
        existing_subjects = {
            row["name_key"]: row["id"]
            for row in c.execute(
                "SELECT id,name_key FROM learning_subjects WHERE user_id=?", (user,)
            ).fetchall()
        }
        existing_topics = {
            (row["subject_id"], row["name_key"]): row["id"]
            for row in c.execute(
                "SELECT id,subject_id,name_key FROM learning_topics WHERE user_id=?", (user,)
            ).fetchall()
        }
        subject_ids = {}
        for old_id, (name, key) in bundle["subjects"].items():
            if key in existing_subjects:
                ident = existing_subjects[key]
            else:
                if len(existing_subjects) >= 100:
                    raise HTTPException(429, "Subject limit reached")
                ident = str(uuid4())
                c.execute(
                    "INSERT INTO learning_subjects VALUES(?,?,?,?,1,?)",
                    (ident, user, name, key, now),
                )
                existing_subjects[key] = ident
            subject_ids[old_id] = ident
        topic_ids = {}
        for old_id, (parent, name, key) in bundle["topics"].items():
            subject = subject_ids[parent]
            if (subject, key) in existing_topics:
                ident = existing_topics[(subject, key)]
            else:
                if len(existing_topics) >= 2000:
                    raise HTTPException(429, "Topic limit reached")
                ident = str(uuid4())
                c.execute(
                    "INSERT INTO learning_topics VALUES(?,?,?,?,?,1,?)",
                    (ident, user, subject, name, key, now),
                )
                existing_topics[(subject, key)] = ident
            topic_ids[old_id] = ident
        total = c.execute(
            "SELECT count(*) AS n FROM learning_cards WHERE user_id=?", (user,)
        ).fetchone()["n"]
        if total + len(bundle["cards"]) > 5000:
            raise HTTPException(429, "Card limit reached")
        for topic, kind, prompt, answer, note, archived in bundle["cards"]:
            c.execute(
                "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,?)",
                (
                    str(uuid4()),
                    user,
                    topic_ids[topic],
                    kind,
                    prompt,
                    answer,
                    note,
                    now,
                    now,
                    archived,
                ),
            )
        result = {
            "imported_manual_cards": len(bundle["cards"]),
            "skipped_linked_cards": bundle["skipped_linked_cards"],
            "skipped_reviews": bundle["skipped_reviews"],
            "skipped_task_links": bundle["skipped_task_links"],
        }
        changed(c, user, "learning.imported", receipt_id)
        c.execute(
            "INSERT INTO sync_receipts VALUES(?,?,?,?)",
            (user, receipt_id, fingerprint, json.dumps(result)),
        )
        return {**result, "replayed": False}
