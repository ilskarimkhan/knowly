"""Measure synthetic review scans on a disposable local SQLite database only.

Never opens an application database or contacts an external service. Timings are
local comparisons, not estimates for Supabase, a phone, or Telegram.
"""

import argparse
import hashlib
import json
import os
import statistics
import tempfile
import time
from pathlib import Path
from unittest.mock import patch


class Counter:
    def __init__(self, connection):
        self.connection = connection
        self.calls = 0

    def execute(self, sql, args=()):
        self.calls += 1
        return self.connection.execute(sql, args)

    def __getattr__(self, name):
        return getattr(self.connection, name)


def seed(count):
    from app.db import db
    from app.learning_linked import LINKED_PROMPT, UNAVAILABLE, question_hash
    from app.models import StudyPack

    pack = StudyPack(
        title="Synthetic",
        summary="Synthetic",
        slides=[{"title": "Practice", "bullets": ["Synthetic"]}],
        drills=[
            {
                "id": "q",
                "question": "Synthetic question?",
                "options": ["A", "B"],
                "answer_index": 0,
                "explanation": "Synthetic",
            }
        ],
    ).model_dump_json()
    with db(write=True) as c:
        for user in ("blocked", "available"):
            c.execute(
                "INSERT INTO users VALUES(?,?)", (user, hashlib.sha256(user.encode()).hexdigest())
            )
            c.execute(
                "INSERT INTO learning_subjects VALUES(?,?,?,?,1,0)", (user, user, "Test", "test")
            )
            c.execute(
                "INSERT INTO learning_topics VALUES(?,?,?,?,?,1,0)",
                (user, user, user, "Test", "test"),
            )
        for index in range(count + 1):
            user = "blocked" if index < count else "available"
            task, resource, document, card = (
                f"{prefix}-{index}" for prefix in ("t", "r", "d", "c")
            )
            c.execute(
                "INSERT INTO tasks VALUES(?,?,NULL,?,30,?)",
                (task, user, "Synthetic", "2030-01-01T00:00:00Z"),
            )
            c.execute("INSERT INTO resources VALUES(?,?,?,?)", (resource, user, task, pack))
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (document, user, "test.txt", "txt", "", ""),
            )
            c.execute(
                "INSERT INTO document_policy VALUES(?,?,?,NULL,NULL)",
                (user, document, int(user == "available")),
            )
            c.execute(
                "INSERT INTO artifact_origins VALUES(?,?,?,?,?,?)",
                (user, "resource", resource, "document", document, "agent"),
            )
            c.execute(
                "INSERT INTO artifact_origins VALUES(?,?,?,?,?,?)",
                (user, "task", task, "user", task, "source"),
            )
            c.execute(
                "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
                (card, user, user, "mistake", LINKED_PROMPT, UNAVAILABLE, "", 0, index),
            )
            c.execute(
                "INSERT INTO learning_linked_cards VALUES(?,?,?,?,?)",
                (user, card, task, resource, question_hash("q")),
            )
        c.execute(
            "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
            ("manual", "blocked", "blocked", "flashcard", "Available", "Answer", "", 0, count),
        )


def measure(count):
    from app.db import db
    from app.learning_linked import due_page, scan_due

    pages, elapsed, calls, after = 0, [], 0, None
    with db(read_only=True) as connection:
        c = Counter(connection)
        before = c.calls
        started = time.perf_counter()
        page = due_page(c, "blocked", count + 1)
        listing_ms = (time.perf_counter() - started) * 1000
        listing_calls = c.calls - before
        assert all(item["source_unavailable"] for item in page["items"][: min(count, 5)])
        while True:
            started, before = time.perf_counter(), c.calls
            result = scan_due(c, "blocked", count + 1, after)
            elapsed.append((time.perf_counter() - started) * 1000)
            calls += c.calls - before
            pages += 1
            if result["card"]:
                assert result["card"]["id"] == "manual"
                break
            assert result["after"]
            after = (result["after"]["due_at"], result["after"]["id"])
        before = c.calls
        started = time.perf_counter()
        available = scan_due(c, "available", count + 1)
        available_ms = (time.perf_counter() - started) * 1000
        available_calls = c.calls - before
        assert available["card"]["prompt"] == "Synthetic question?"
    ordered = sorted(elapsed)
    return {
        "backend": "temporary-sqlite",
        "blocked_cards": count,
        "pages": pages,
        "blocked_listing_sql_statements": listing_calls,
        "blocked_listing_ms": round(listing_ms, 2),
        "blocked_total_sql_statements": calls,
        "blocked_page_p50_ms": round(statistics.median(ordered), 2),
        "blocked_page_p95_ms": round(ordered[max(0, (95 * len(ordered) + 99) // 100 - 1)], 2),
        "available_sql_statements": available_calls,
        "available_ms": round(available_ms, 2),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cards", type=int, default=4999, help="Distinct denied synthetic cards (1–4999)"
    )
    args = parser.parse_args()
    # The one later available card keeps this account within the 5,000-card cap.
    if not 1 <= args.cards <= 4999:
        parser.error("--cards must be between 1 and 4999")
    with tempfile.TemporaryDirectory(prefix="knowly-review-probe-") as folder:
        environment = {
            "KNOWLY_DB": str(Path(folder) / "db.sqlite"),
            "DATABASE_URL": "",
            "KNOWLY_NODE_ROLE": "device",
            "KNOWLY_MODE": "cloud",
            "KNOWLY_AUTH_MODE": "local",
        }
        with patch.dict(os.environ, environment, clear=True):
            seed(args.cards)
            print(json.dumps(measure(args.cards), indent=2))


if __name__ == "__main__":
    main()
