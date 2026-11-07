"""Explicit, additive transfer of manual review cards from a Knowly export."""

import hashlib
import json
import math
import re
import time
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import ValidationError

from app.db import changed, db, revision
from app.learning import label
from app.learning_export import MAX_BYTES, MAX_ROWS
from app.learning_linked import LINKED_PROMPT, UNAVAILABLE, question_hash
from app.privacy import active


def _reject_nonfinite(_):
    raise ValueError("Non-finite number")


def parse(data, include_history=False, include_task_links=False):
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
        subjects, topics, cards, linked_cards = {}, {}, [], []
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
        for item in bundle["cards"]:
            ident, topic = str(UUID(item["id"])), str(UUID(item["topic_id"]))
            if ident in seen or topic not in topics:
                raise ValueError()
            seen.add(ident)
            if item.get("source_reference") is not None or item.get("prompt") in (
                None,
                LINKED_PROMPT,
            ):
                ref = item.get("source_reference")
                archived = item.get("archived")
                reference = None
                if isinstance(ref, dict) and type(archived) is int and archived in (0, 1):
                    try:
                        task = str(UUID(ref["task_id"]))
                        resource = str(UUID(ref["resource_id"]))
                        question = ref["question_hash"]
                        if isinstance(question, str) and re.fullmatch(r"[0-9a-f]{64}", question):
                            reference = (task, resource, question)
                    except (ValueError, TypeError, KeyError, AttributeError):
                        pass
                linked_cards.append((ident, topic, archived, reference))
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
                (ident, topic, item["kind"], prompt.strip(), answer.strip(), note.strip(), archived)
            )
        reviews = []
        if include_history:
            review_ids = set()
            for item in bundle["reviews"]:
                ident, card_id = str(UUID(item["id"])), str(UUID(item["card_id"]))
                stamp, rating = item["reviewed_at"], item["rating"]
                if (
                    ident in review_ids
                    or card_id not in seen
                    or rating not in ("again", "hard", "good", "easy")
                    or type(stamp) not in (int, float)
                    or not math.isfinite(stamp)
                    or not 0 <= stamp <= 253402300799
                ):
                    raise ValueError()
                review_ids.add(ident)
                reviews.append((ident, card_id, rating, stamp))
        task_links = []
        if include_task_links:
            task_ids = set()
            for item in bundle["task_topics"]:
                task_id, topic_id = str(UUID(item["task_id"])), str(UUID(item["topic_id"]))
                if task_id in task_ids or topic_id not in topics:
                    raise ValueError()
                task_ids.add(task_id)
                task_links.append((task_id, topic_id))
        return {
            "subjects": subjects,
            "topics": topics,
            "cards": cards,
            "linked_cards": linked_cards,
            "reviews": reviews,
            "review_count": len(bundle["reviews"]),
            "task_links": task_links,
            "task_link_count": len(bundle["task_topics"]),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        UnicodeError,
        RecursionError,
        OverflowError,
        HTTPException,
    ):
        raise HTTPException(422, "Invalid Knowly learning export") from None


def _plan(c, user, bundle, include_linked, include_history, include_task_links):
    from app.study_station import load, review_question_ids

    existing = set()
    if include_linked and bundle["linked_cards"]:
        existing = {
            (row["task_id"], row["resource_id"], row["question_hash"])
            for row in c.execute(
                "SELECT task_id,resource_id,question_hash FROM learning_linked_cards WHERE user_id=? LIMIT ?",
                (user, MAX_ROWS + 1),
            ).fetchall()
        }
        if len(existing) > MAX_ROWS:
            raise HTTPException(413, "Too many existing linked cards")
    selected = []
    if include_linked:
        sources = {}
        for card in bundle["linked_cards"]:
            reference = card[3]
            if reference is None or reference in existing:
                continue
            key = reference[:2]
            if key not in sources:
                if len(sources) >= 100:
                    raise HTTPException(413, "Too many distinct linked sources for one import")
                try:
                    station = load(c, user, *key)
                    sources[key] = {
                        question_hash(ident) for ident in review_question_ids(c, user, station)
                    }
                except (HTTPException, ValidationError) as error:
                    if isinstance(error, HTTPException) and error.status_code not in (
                        403,
                        404,
                        409,
                    ):
                        raise
                    sources[key] = set()
            if reference[2] in sources[key]:
                selected.append(card)
                existing.add(reference)
    selected_ids = {card[0] for card in bundle["cards"]} | {card[0] for card in selected}
    reviews = (
        [review for review in bundle["reviews"] if review[1] in selected_ids]
        if include_history
        else []
    )
    tasks = set()
    if include_task_links:
        ids = [item[0] for item in bundle["task_links"]]
        for offset in range(0, len(ids), 100):
            batch = ids[offset : offset + 100]
            placeholders = ",".join("?" for _ in batch)
            tasks.update(
                row["id"]
                for row in c.execute(
                    "SELECT t.id FROM tasks t LEFT JOIN learning_task_topics l ON l.user_id=t.user_id AND l.task_id=t.id WHERE t.user_id=? AND l.task_id IS NULL AND t.id IN ("
                    + placeholders
                    + ")",
                    (user, *batch),
                ).fetchall()
            )
    links = (
        [item for item in bundle["task_links"] if item[0] in tasks] if include_task_links else []
    )
    signature = hashlib.sha256(
        json.dumps(
            [
                bundle["sha256"],
                include_linked,
                include_history,
                include_task_links,
                [card[0] for card in selected],
                [item[0] for item in reviews],
                links,
            ],
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    return selected, reviews, links, signature


def preview(user, data, include_linked=False, include_history=False, include_task_links=False):
    bundle = parse(data, include_history, include_task_links)
    with db(read_only=True) as c:
        active(c, user)
        row = c.execute("SELECT revision FROM user_state WHERE user_id=?", (user,)).fetchone()
        linked, reviews, links, plan_hash = _plan(
            c, user, bundle, include_linked, include_history, include_task_links
        )
    return {
        "sha256": bundle["sha256"],
        "revision": row["revision"] if row else 0,
        "subjects": len(bundle["subjects"]),
        "topics": len(bundle["topics"]),
        "manual_cards": len(bundle["cards"]),
        "archived_manual_cards": sum(card[6] for card in bundle["cards"]),
        "schedule_reset": True,
        "linked_cards": len(linked),
        "imported_reviews": len(reviews),
        "skipped_linked_cards": len(bundle["linked_cards"]) - len(linked),
        "skipped_reviews": bundle["review_count"] - len(reviews),
        "task_links": len(links),
        "skipped_task_links": bundle["task_link_count"] - len(links),
        "plan_hash": plan_hash,
        "include_linked": include_linked,
        "include_history": include_history,
        "include_task_links": include_task_links,
    }


def apply(
    user,
    data,
    expected_hash,
    expected_revision,
    request_id,
    include_linked=False,
    include_history=False,
    expected_plan_hash=None,
    include_task_links=False,
):
    bundle = parse(data, include_history, include_task_links)
    if bundle["sha256"] != expected_hash:
        raise HTTPException(409, "File changed since preview")
    receipt_id = "learning-import:" + str(request_id)
    fingerprint = (
        bundle["sha256"]
        if not include_linked and not include_history and not include_task_links
        else hashlib.sha256(
            json.dumps(
                [bundle["sha256"], include_linked, include_history, include_task_links]
            ).encode()
        ).hexdigest()
    )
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
        linked, reviews, links, plan_hash = _plan(
            c, user, bundle, include_linked, include_history, include_task_links
        )
        if (
            include_linked or include_history or include_task_links
        ) and plan_hash != expected_plan_hash:
            raise HTTPException(409, "Import selection changed; preview again")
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
        if total + len(bundle["cards"]) + len(linked) > 5000:
            raise HTTPException(429, "Card limit reached")
        card_ids = {}
        for original, topic, kind, prompt, answer, note, archived in bundle["cards"]:
            ident = str(uuid4())
            c.execute(
                "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,?)",
                (
                    ident,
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
            card_ids[original] = ident
        for original, topic, archived, reference in linked:
            ident = str(uuid4())
            c.execute(
                "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,?)",
                (
                    ident,
                    user,
                    topic_ids[topic],
                    "mistake",
                    LINKED_PROMPT,
                    UNAVAILABLE,
                    "",
                    now,
                    now,
                    archived,
                ),
            )
            c.execute(
                "INSERT INTO learning_linked_cards VALUES(?,?,?,?,?)", (user, ident, *reference)
            )
            card_ids[original] = ident
        for original, original_card, rating, stamp in reviews:
            ident = str(uuid4())
            card = card_ids[original_card]
            c.execute(
                "INSERT INTO learning_reviews VALUES(?,?,?,?,?,?,?,?)",
                (
                    ident,
                    user,
                    card,
                    "learning-import-review:" + ident,
                    hashlib.sha256((fingerprint + original).encode()).hexdigest(),
                    rating,
                    stamp,
                    json.dumps({"id": card, "rating": rating, "imported": True}),
                ),
            )
        for task_id, topic in links:
            c.execute(
                "INSERT INTO learning_task_topics VALUES(?,?,?)", (user, task_id, topic_ids[topic])
            )
        result = {
            "imported_manual_cards": len(bundle["cards"]),
            "imported_linked_cards": len(linked),
            "imported_reviews": len(reviews),
            "skipped_linked_cards": len(bundle["linked_cards"]) - len(linked),
            "skipped_reviews": bundle["review_count"] - len(reviews),
            "imported_task_links": len(links),
            "skipped_task_links": bundle["task_link_count"] - len(links),
        }
        changed(c, user, "learning.imported", receipt_id)
        c.execute(
            "INSERT INTO sync_receipts VALUES(?,?,?,?)",
            (user, receipt_id, fingerprint, json.dumps(result)),
        )
        return {**result, "replayed": False}
