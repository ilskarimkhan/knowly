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
