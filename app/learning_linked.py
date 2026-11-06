"""Source-backed review cards; source text is resolved only while authorized."""

import hashlib
import json
import time
from uuid import uuid4

from fastapi import HTTPException

from app.db import changed, revision
from app.learning import label
from app.study_station import load, review_question_ids

LINKED_PROMPT = "⟦Knowly: связанный учебный вопрос⟧"
UNAVAILABLE = "Источник карточки недоступен."


def question_hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def resolve(c, user, row):
    """Never return source text without rechecking active pack and all origins."""
    card = dict(row)
    if card["prompt"] != LINKED_PROMPT:
        return card, []
    link = c.execute(
        "SELECT task_id,resource_id,question_hash FROM learning_linked_cards WHERE user_id=? AND card_id=?",
        (user, card["id"]),
    ).fetchone()
    if not link:
        raise HTTPException(403, "Linked card source unavailable")
    station = load(c, user, link["task_id"], link["resource_id"])
    question = next(
        (q for q in station["pack"].drills if question_hash(q.id) == link["question_hash"]), None
    )
    if question is None:
        raise HTTPException(403, "Linked card source unavailable")
    card.update(
        prompt=question.question,
        answer=question.options[question.answer_index],
        note="",
        _study_reference={"task_id": link["task_id"], "resource_id": link["resource_id"]},
    )
    return card, station["origins"]


def listed(c, user, row):
    """Keep pagination stable while withholding text from an unavailable source."""
    try:
        card, _ = resolve(c, user, row)
        card.pop("_study_reference", None)
        card["source_unavailable"] = False
        return card
    except HTTPException as error:
        if error.status_code not in (403, 404, 409):
            raise
        card = dict(row)
        card.update(prompt=UNAVAILABLE, source_unavailable=True)
        card.pop("answer", None)
        card.pop("note", None)
        return card


def has_due(c, user, now):
    """Bound work and avoid reminders for cards whose sources were revoked."""
    rows = c.execute(
        "SELECT id,prompt FROM learning_cards WHERE user_id=? AND archived=0 AND due_at<=? ORDER BY due_at,id LIMIT 50",
        (user, now),
    ).fetchall()
    for row in rows:
        try:
            resolve(c, user, row)
            return True
        except HTTPException as error:
            if error.status_code not in (403, 404, 409):
                raise
    return False


def preview(c, user, task_id, resource_id, question_id):
    station = load(c, user, task_id, resource_id)
    if question_id not in review_question_ids(c, user, station):
        raise HTTPException(409, "Question is no longer an unresolved mistake")
    question = next(q for q in station["pack"].drills if q.id == question_id)
    answer = question.options[question.answer_index]
    if (
        not question.question.strip()
        or not answer.strip()
        or len(question.question) > 2000
        or len(answer) > 4000
        or not 1 <= len(question_id) <= 200
    ):
        raise HTTPException(422, "Question or answer cannot be used for a review card")
    return {
        "question": question.question,
        "answer": answer,
        "explanation": question.explanation,
        "stale": station["stale"],
    }


def _topic(c, user, subject, topic, now):
    subject, subject_key = label(subject)
    topic, topic_key = label(topic)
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
        return row["id"]
    if (
        c.execute("SELECT count(*) AS n FROM learning_topics WHERE user_id=?", (user,)).fetchone()[
            "n"
        ]
        >= 2000
    ):
        raise HTTPException(429, "Topic limit reached")
    topic_id = str(uuid4())
    c.execute(
        "INSERT INTO learning_topics VALUES(?,?,?,?,?,1,?)",
        (topic_id, user, subject_id, topic, topic_key, now),
    )
    return topic_id


def create(c, user, task_id, resource_id, question_id, subject, topic, request_id):
    revision(c, user)
    subject, _ = label(subject)
    topic, _ = label(topic)
    fingerprint = hashlib.sha256(
        json.dumps(
            [task_id, resource_id, question_id, subject, topic],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    # Recheck authorization even for a replay; do not require the latest answer
    # still be wrong when replaying an already committed request.
    load(c, user, task_id, resource_id)
    receipt_id = "linked-study:" + request_id
    receipt = c.execute(
        "SELECT fingerprint,card_id FROM learning_creation_receipts WHERE user_id=? AND request_id=?",
        (user, receipt_id),
    ).fetchone()
    if receipt:
        if receipt["fingerprint"] != fingerprint:
            raise HTTPException(409, "Request id already used")
        card = c.execute(
            "SELECT * FROM learning_cards WHERE user_id=? AND id=?", (user, receipt["card_id"])
        ).fetchone()
        if not card:
            raise HTTPException(409, "Review card was deleted")
        resolve(c, user, card)
        return {"id": card["id"], "replayed": True}
    preview(c, user, task_id, resource_id, question_id)
    if c.execute(
        "SELECT 1 FROM learning_linked_cards WHERE user_id=? AND task_id=? AND resource_id=? AND question_hash=?",
        (user, task_id, resource_id, question_hash(question_id)),
    ).fetchone():
        raise HTTPException(409, "A review card already exists for this question")
    if (
        c.execute("SELECT count(*) AS n FROM learning_cards WHERE user_id=?", (user,)).fetchone()[
            "n"
        ]
        >= 5000
    ):
        raise HTTPException(429, "Card limit reached")
    now = time.time()
    topic_id = _topic(c, user, subject, topic, now)
    card_id = str(uuid4())
    c.execute(
        "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
        (card_id, user, topic_id, "mistake", LINKED_PROMPT, UNAVAILABLE, "", now, now),
    )
    c.execute(
        "INSERT INTO learning_linked_cards VALUES(?,?,?,?,?)",
        (user, card_id, task_id, resource_id, question_hash(question_id)),
    )
    c.execute(
        "INSERT INTO learning_creation_receipts VALUES(?,?,?,?)",
        (user, receipt_id, fingerprint, card_id),
    )
    changed(c, user, "learning.card.created", card_id)
    return {"id": card_id, "replayed": False}
