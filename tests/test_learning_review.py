"""Self-rated recall, account isolation and safe ownership of topics."""

import hashlib
import os
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet

from app.db import db
from app.main import app
from app.models import Task
from app.service import add_task


class LearningReview(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user, self.other = str(uuid4()), str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            },
            clear=True,
        )
        self.env.start()
        with db(write=True) as c:
            for u in (self.user, self.other):
                c.execute(
                    "INSERT INTO users VALUES(?,?)", (u, hashlib.sha256(u.encode()).hexdigest())
                )
            self.task = add_task(
                c,
                self.user,
                Task(title="Math", duration_minutes=30, deadline="2030-01-10T18:00:00Z"),
            )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=(self.user, 1)),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        )
        self.other_client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=(self.other, 1)),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.other},
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.other_client.aclose()
        self.env.stop()
        self.tmp.cleanup()

    async def setup_card(self):
        subject = await self.client.post("/api/learning/subjects", json={"name": "Математика"})
        self.assertEqual(subject.status_code, 201, subject.text)
        sub = subject.json()["id"]
        topic = await self.client.post(
            f"/api/learning/subjects/{sub}/topics", json={"name": "Уравнения"}
        )
        self.assertEqual(topic.status_code, 201, topic.text)
        top = topic.json()["id"]
        body = {
            "topic_id": top,
            "kind": "mistake",
            "prompt": "2 + 2?",
            "answer": "4",
            "note": "Проверить сложение",
        }
        card = await self.client.post("/api/learning/cards", json=body)
        self.assertEqual(card.status_code, 201, card.text)
        return sub, top, card.json(), body

    async def test_export_is_private_and_does_not_materialize_linked_sources(self):
        from app.learning_linked import LINKED_PROMPT

        sub, top, card, body = await self.setup_card()
        linked = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
                (linked, self.user, top, "mistake", LINKED_PROMPT, "secret", "secret", 0, 0),
            )
            c.execute(
                "INSERT INTO learning_linked_cards VALUES(?,?,?,?,?)",
                (self.user, linked, self.task, str(uuid4()), "hash"),
            )
        response = await self.client.get("/api/learning/export")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        data = response.json()
        self.assertEqual(data["subjects"][0]["id"], sub)
        cards = {item["id"]: item for item in data["cards"]}
        self.assertEqual(cards[card["id"]]["answer"], body["answer"])
        self.assertIsNone(cards[linked]["prompt"])
        self.assertIsNone(cards[linked]["answer"])
        self.assertNotIn("secret", response.text)
        other = await self.other_client.get("/api/learning/export")
        self.assertEqual(other.status_code, 200)
        self.assertEqual(other.json()["cards"], [])
        self.assertEqual(other.json()["subjects"], [])
        with db(write=True) as c:
            c.execute(
                "UPDATE learning_cards SET prompt='corrupt private source' WHERE user_id=? AND id=?",
                (self.user, linked),
            )
        self.assertNotIn(
            "corrupt private source", (await self.client.get("/api/learning/export")).text
        )
        with patch("app.learning_export.MAX_ROWS", 1):
            limited = await self.client.get("/api/learning/export")
        self.assertEqual(limited.status_code, 413)
        self.assertNotIn(body["answer"], limited.text)

    async def test_hierarchy_link_and_isolation(self):
        sub, top, card, _ = await self.setup_card()
        self.assertEqual(
            (await self.other_client.get(f"/api/learning/subjects/{sub}/topics")).status_code, 404
        )
        self.assertEqual(
            (await self.other_client.get(f"/api/learning/cards/{card['id']}")).status_code, 404
        )
        self.assertEqual(
            (
                await self.client.put(
                    f"/api/learning/tasks/{self.task}/topic", json={"topic_id": top}
                )
            ).json()["topic_id"],
            top,
        )
        self.assertEqual(
            (await self.client.get(f"/api/learning/tasks/{self.task}/topic")).json()["topic_id"],
            top,
        )
        self.assertEqual(
            (await self.client.delete(f"/api/learning/subjects/{sub}?version=1")).status_code, 409
        )
        self.assertEqual(
            (await self.client.delete(f"/api/learning/topics/{top}?version=1")).status_code, 409
        )
        self.assertEqual(
            (
                await self.client.post("/api/learning/subjects", json={"name": "  МАТЕМАТИКА "})
            ).status_code,
            409,
        )
        self.assertEqual(
            (
                await self.client.put(
                    f"/api/learning/tasks/{self.task}/topic", json={"topic_id": None}
                )
            ).status_code,
            200,
        )
        self.assertEqual(
            (await self.client.delete(f"/api/learning/cards/{card['id']}?version=1")).status_code,
            200,
        )
        self.assertEqual(
            (await self.client.delete(f"/api/learning/topics/{top}?version=1")).status_code, 200
        )
        self.assertEqual(
            (await self.client.delete(f"/api/learning/subjects/{sub}?version=1")).status_code, 200
        )

    async def test_card_cursor_returns_remaining_cards(self):
        _, _, _, body = await self.setup_card()
        self.assertEqual(
            (await self.client.post("/api/learning/cards", json=body)).status_code, 201
        )
        first = (await self.client.get("/api/learning/cards?limit=1")).json()[0]
        next_page = await self.client.get(
            "/api/learning/cards",
            params={"limit": 1, "after_due": first["due_at"], "after_id": first["id"]},
        )
        self.assertEqual(len(next_page.json()), 1)
        self.assertNotEqual(first["id"], next_page.json()[0]["id"])
        self.assertEqual(
            (await self.client.get("/api/learning/cards?after_due=1")).status_code, 422
        )

    async def test_activity_report_is_owner_scoped_and_records_timing(self):
        _, _, card, _ = await self.setup_card()
        for version, rating in ((1, "good"), (2, "again")):
            result = await self.client.post(
                f"/api/learning/cards/{card['id']}/review",
                json={
                    "rating": rating,
                    "expected_version": version,
                    "request_id": f"activity-{version}",
                },
            )
            self.assertEqual(result.status_code, 200, result.text)
        report = (await self.client.get("/api/learning/activity")).json()
        self.assertEqual(report["review_count"], 2)
        self.assertEqual((report["ratings"]["good"], report["ratings"]["again"]), (1, 1))
        self.assertEqual((report["timing"]["on_time"], report["timing"]["early"]), (1, 1))
        self.assertEqual(report["interpretation"], "self_reported_not_mastery")
        self.assertEqual(
            (await self.other_client.get("/api/learning/activity")).json()["review_count"], 0
        )

    async def test_all_six_intervals_are_reachable(self):
        _, _, card, _ = await self.setup_card()
        for version, days in enumerate((1, 3, 7, 14, 30, 60), 1):
            result = await self.client.post(
                f"/api/learning/cards/{card['id']}/review",
                json={
                    "rating": "good",
                    "expected_version": version,
                    "request_id": f"round-{version}",
                },
            )
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json()["box"], version)
            self.assertAlmostEqual(result.json()["due_at"] - card["due_at"], days * 86400, delta=3)

    async def test_due_cards_hide_answer_and_reviews_are_idempotent(self):
        _, _, card, _ = await self.setup_card()
        ident = card["id"]
        listing = (await self.client.get("/api/learning/cards?due=true")).json()
        self.assertEqual(len(listing), 1)
        self.assertNotIn("answer", listing[0])
        self.assertNotIn("note", listing[0])
        overview = (await self.client.get("/api/learning/overview")).json()
        self.assertEqual((overview[0]["cards"], overview[0]["due"]), (1, 1))
        self.assertEqual(
            (await self.client.get(f"/api/learning/cards/{ident}")).json()["answer"], "4"
        )
        body = {"rating": "good", "expected_version": 1, "request_id": "review-1"}
        first = await self.client.post(f"/api/learning/cards/{ident}/review", json=body)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertAlmostEqual(first.json()["due_at"] - card["due_at"], 86400, delta=2)
        self.assertEqual(
            (await self.client.post(f"/api/learning/cards/{ident}/review", json=body)).json(),
            first.json(),
        )
        self.assertEqual(
            (
                await self.client.post(
                    f"/api/learning/cards/{ident}/review", json={**body, "rating": "again"}
                )
            ).status_code,
            409,
        )
        self.assertEqual(
            (
                await self.client.post(
                    f"/api/learning/cards/{ident}/review", json={**body, "request_id": "review-2"}
                )
            ).status_code,
            409,
        )
        self.assertEqual(
            len((await self.client.get(f"/api/learning/cards/{ident}/history")).json()), 1
        )
        self.assertEqual((await self.client.get("/api/learning/cards?due=true")).json(), [])

    async def test_edit_resets_schedule_archive_and_review_conflict(self):
        _, _, card, body = await self.setup_card()
        ident = card["id"]
        result = await self.client.post(
            f"/api/learning/cards/{ident}/review",
            json={"rating": "easy", "expected_version": 1, "request_id": "first"},
        )
        self.assertEqual(result.json()["box"], 2)
        result = await self.client.put(
            f"/api/learning/cards/{ident}", json={**body, "answer": "четыре", "expected_version": 2}
        )
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["box"], 0)
        self.assertEqual(len((await self.client.get("/api/learning/cards?due=true")).json()), 1)
        self.assertEqual(
            (
                await self.client.put(
                    f"/api/learning/cards/{ident}/archive",
                    json={"archived": True, "expected_version": 3},
                )
            ).status_code,
            200,
        )
        self.assertEqual((await self.client.get("/api/learning/cards?due=true")).json(), [])
        self.assertEqual(
            len((await self.client.get("/api/learning/cards?archived=true")).json()), 1
        )
        self.assertEqual(
            (
                await self.client.post(
                    f"/api/learning/cards/{ident}/review",
                    json={"rating": "good", "expected_version": 4, "request_id": "second"},
                )
            ).status_code,
            409,
        )


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class LearningReviewPostgreSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.tearDownClass()

    def test_learning_import_replay_is_serialized(self):
        from concurrent.futures import ThreadPoolExecutor

        from app import learning
        from app.api_review import Card
        from app.learning_export import export
        from app.learning_import import apply, preview

        source, target = str(uuid4()), str(uuid4())
        try:
            subject = learning.create_subject(source, "Math")["id"]
            topic = learning.create_topic(source, subject, "Algebra")["id"]
            learning.create_card(
                source, Card(topic_id=topic, kind="mistake", prompt="2+2", answer="4")
            )
            data = export(source)
            summary = preview(target, data)
            request_id = uuid4()

            def submit(_):
                return apply(target, data, summary["sha256"], summary["revision"], request_id)

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(submit, range(2)))
            self.assertEqual(sorted(item["replayed"] for item in results), [False, True])
            with db(read_only=True) as c:
                self.assertEqual(
                    c.execute(
                        "SELECT count(*) AS n FROM learning_cards WHERE user_id=?", (target,)
                    ).fetchone()["n"],
                    1,
                )
        finally:
            with db(write=True) as c:
                for user in (source, target):
                    c.execute("DELETE FROM learning_subjects WHERE user_id=?", (user,))
                    c.execute("DELETE FROM sync_receipts WHERE user_id=?", (user,))
                    c.execute("DELETE FROM user_state WHERE user_id=?", (user,))

    def test_learning_import_linked_and_history(self):
        import json
        from hashlib import sha256

        from fastapi import HTTPException

        from app import learning
        from app.api_review import Card, Review
        from app.learning_export import export
        from app.learning_import import apply, preview
        from app.learning_linked import LINKED_PROMPT, UNAVAILABLE
        from app.models import StudyPack, Task
        from app.provenance import add_origins, retire_origin
        from app.service import add_task
        from app.study_station import submit

        source, target = str(uuid4()), str(uuid4())
        try:
            subject = learning.create_subject(source, "Math")["id"]
            topic = learning.create_topic(source, subject, "Algebra")["id"]
            manual = learning.create_card(
                source, Card(topic_id=topic, kind="mistake", prompt="2+2", answer="4")
            )["id"]
            learning.review(
                source, manual, Review(rating="good", expected_version=1, request_id="review")
            )
            with db(write=True) as c:
                ident = str(uuid4())
                c.execute(
                    "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
                    (ident, source, topic, "mistake", LINKED_PROMPT, UNAVAILABLE, "", 0, 0),
                )
                c.execute(
                    "INSERT INTO learning_linked_cards VALUES(?,?,?,?,?)",
                    (source, ident, str(uuid4()), str(uuid4()), sha256(b"q").hexdigest()),
                )
            with db(write=True) as c:
                target_task = add_task(
                    c,
                    target,
                    Task(title="Target", duration_minutes=30, deadline="2030-01-01T00:00:00Z"),
                )
                resource = str(uuid4())
                pack = StudyPack(
                    title="Math",
                    summary="Summary",
                    slides=[{"title": "Practice", "bullets": ["2+2=4"]}],
                    drills=[
                        {
                            "id": "q",
                            "question": "2+2?",
                            "options": ["3", "4"],
                            "answer_index": 1,
                            "explanation": "Four",
                        }
                    ],
                )
                c.execute(
                    "INSERT INTO resources VALUES(?,?,?,?)",
                    (resource, target, target_task, pack.model_dump_json()),
                )
                add_origins(
                    c,
                    target,
                    "resource",
                    resource,
                    [{"kind": "user", "id": target_task, "scope": "source"}],
                )
                submit(c, target, target_task, "q", 0, "wrong-answer", resource)
            bundle = json.loads(export(source))
            bundle["task_topics"] = [{"task_id": target_task, "topic_id": topic}]
            next(card for card in bundle["cards"] if card["prompt"] is None)["source_reference"] = {
                "task_id": target_task,
                "resource_id": resource,
                "question_hash": sha256(b"q").hexdigest(),
            }
            data = json.dumps(bundle).encode()
            plan = preview(target, data, True, True, True)
            result = apply(
                target,
                data,
                plan["sha256"],
                plan["revision"],
                uuid4(),
                True,
                True,
                plan["plan_hash"],
                True,
            )
            self.assertEqual((result["imported_linked_cards"], result["imported_reviews"]), (1, 1))
            self.assertEqual(result["imported_task_links"], 1)
            with db(read_only=True) as c:
                link = c.execute(
                    "SELECT card_id FROM learning_linked_cards WHERE user_id=?", (target,)
                ).fetchone()
                history = c.execute(
                    "SELECT result FROM learning_reviews WHERE user_id=?", (target,)
                ).fetchone()
            self.assertEqual(learning.reveal(target, link["card_id"])["answer"], "4")
            with db(write=True) as c:
                retire_origin(c, target, "resource", resource)
            with self.assertRaises(HTTPException):
                learning.reveal(target, link["card_id"])
            self.assertIn('"imported": true', history["result"])
        finally:
            with db(write=True) as c:
                for user in (source, target):
                    c.execute("DELETE FROM learning_subjects WHERE user_id=?", (user,))
                    c.execute("DELETE FROM sync_receipts WHERE user_id=?", (user,))
                    c.execute("DELETE FROM attempts WHERE user_id=?", (user,))
                    c.execute("DELETE FROM resources WHERE user_id=?", (user,))
                    c.execute("DELETE FROM task_details WHERE user_id=?", (user,))
                    c.execute("DELETE FROM tasks WHERE user_id=?", (user,))
                    c.execute("DELETE FROM user_state WHERE user_id=?", (user,))

    def test_private_tables_and_concurrent_review(self):
        from concurrent.futures import ThreadPoolExecutor

        from fastapi import HTTPException

        from app import learning
        from app.api_review import Card, Review

        user = str(uuid4())
        subject = learning.create_subject(user, "Math")["id"]
        try:
            topic = learning.create_topic(user, subject, "Algebra")["id"]
            card = learning.create_card(
                user, Card(topic_id=topic, kind="mistake", prompt="2+2", answer="4")
            )["id"]

            def submit(i):
                try:
                    return learning.review(
                        user,
                        card,
                        Review(rating="good", expected_version=1, request_id=f"parallel-{i}"),
                    )["version"]
                except HTTPException as error:
                    return error.status_code

            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertEqual(sorted(pool.map(submit, range(2))), [2, 409])
            self.assertEqual(learning.overview(user)[0]["cards"], 1)
            with db(read_only=True) as c:
                rows = c.execute(
                    "SELECT c.relname,c.relrowsecurity,has_table_privilege('anon',c.oid,'SELECT') AS anon_read,has_table_privilege('authenticated',c.oid,'SELECT') AS auth_read FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relname IN ('learning_subjects','learning_topics','learning_task_topics','learning_cards','learning_reviews','learning_creation_receipts')"
                ).fetchall()
                self.assertEqual(len(rows), 6)
                for row in rows:
                    self.assertTrue(row["relrowsecurity"])
                    self.assertFalse(row["anon_read"])
                    self.assertFalse(row["auth_read"])
        finally:
            with db(write=True) as c:
                c.execute("DELETE FROM learning_subjects WHERE user_id=?", (user,))
                c.execute("DELETE FROM user_state WHERE user_id=?", (user,))
