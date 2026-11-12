"""Explicit, bounded export of one account's learning data."""

import json

from fastapi import HTTPException

from app.db import db, revision
from app.learning_linked import LINKED_PROMPT

MAX_ROWS = 5000
MAX_BYTES = 5 * 1024 * 1024


def export(user):
    # A user revision lock serializes normal learning mutations throughout the
    # snapshot on both supported database engines.
    with db(write=True) as c:
        version = revision(c, user)
        queries = {
            "subjects": "SELECT id,name,version,created_at FROM learning_subjects WHERE user_id=? ORDER BY id LIMIT ?",
            "topics": "SELECT id,subject_id,name,version,created_at FROM learning_topics WHERE user_id=? ORDER BY id LIMIT ?",
            "task_topics": "SELECT task_id,topic_id FROM learning_task_topics WHERE user_id=? ORDER BY task_id LIMIT ?",
            "cards": "SELECT id,topic_id,kind,prompt,answer,note,created_at,due_at,box,version,archived FROM learning_cards WHERE user_id=? ORDER BY id LIMIT ?",
            "reviews": "SELECT id,card_id,rating,reviewed_at FROM learning_reviews WHERE user_id=? ORDER BY id LIMIT ?",
        }
        result = {"format": "knowly-learning", "version": 1, "revision": version}
        links = {
            row["card_id"]: {key: row[key] for key in ("task_id", "resource_id", "question_hash")}
            for row in c.execute(
                "SELECT card_id,task_id,resource_id,question_hash FROM learning_linked_cards WHERE user_id=? ORDER BY card_id LIMIT ?",
                (user, MAX_ROWS + 1),
            ).fetchall()
        }
        if len(links) > MAX_ROWS:
            raise HTTPException(413, "Learning export exceeds the item limit")
        size = 0
        for name, sql in queries.items():
            rows = c.execute(sql, (user, MAX_ROWS + 1)).fetchall()
            if len(rows) > MAX_ROWS:
                raise HTTPException(413, "Learning export exceeds the item limit")
            items = []
            for raw in rows:
                item = dict(raw)
                if name == "cards" and (item["prompt"] == LINKED_PROMPT or item["id"] in links):
                    # Never materialize linked source text into an export.
                    item.update(
                        prompt=None, answer=None, note=None, source_reference=links.get(item["id"])
                    )
                size += len(json.dumps(item, ensure_ascii=False).encode("utf-8"))
                if size > MAX_BYTES:
                    raise HTTPException(413, "Learning export exceeds the size limit")
                items.append(item)
            result[name] = items
        data = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(data) > MAX_BYTES:
            raise HTTPException(413, "Learning export exceeds the size limit")
        return data


def export_anki(user: str, subject_id: str | None = None, topic_id: str | None = None) -> bytes:
    """Exports user's active flashcards to standard Anki TSV format (Front \t Back \t Tags)."""
    with db(read_only=True) as c:
        sql = """
            SELECT c.id, c.kind, c.prompt, c.answer, c.note, c.box,
                   t.id AS topic_id, t.name AS topic_name,
                   s.id AS subject_id, s.name AS subject_name
            FROM learning_cards c
            JOIN learning_topics t ON t.id=c.topic_id AND t.user_id=c.user_id
            JOIN learning_subjects s ON s.id=t.subject_id AND s.user_id=c.user_id
            WHERE c.user_id=? AND c.archived=0
        """
        params = [user]
        if subject_id:
            sql += " AND s.id=?"
            params.append(subject_id)
        if topic_id:
            sql += " AND t.id=?"
            params.append(topic_id)
        sql += " ORDER BY s.name, t.name, c.created_at LIMIT ?"
        params.append(MAX_ROWS + 1)

        rows = c.execute(sql, params).fetchall()
        if len(rows) > MAX_ROWS:
            raise HTTPException(413, "Learning export exceeds the item limit")

        linked_card_ids = {
            r["card_id"]
            for r in c.execute(
                "SELECT card_id FROM learning_linked_cards WHERE user_id=? LIMIT ?",
                (user, MAX_ROWS + 1),
            ).fetchall()
        }

    lines = [
        "#separator:tab",
        "#html:false",
        "#tags column:3",
    ]

    for row in rows:
        if row["id"] in linked_card_ids or row["prompt"] == LINKED_PROMPT:
            continue

        front = (row["prompt"] or "").strip().replace("\t", " ").replace("\n", "<br>")
        back_text = (row["answer"] or "").strip()
        if row["note"]:
            back_text += f"\nПояснение: {row['note'].strip()}"
        back = back_text.replace("\t", " ").replace("\n", "<br>")

        subj_tag = row["subject_name"].strip().replace(" ", "_")
        topic_tag = row["topic_name"].strip().replace(" ", "_")
        kind_tag = row["kind"]
        box_tag = f"Box_{row['box']}"
        tags = f"Knowly::{subj_tag}::{topic_tag} {kind_tag} {box_tag}"

        lines.append(f"{front}\t{back}\t{tags}")

    data = "\n".join(lines).encode("utf-8")
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Learning export exceeds the size limit")
    return data
