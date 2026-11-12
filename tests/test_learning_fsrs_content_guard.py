"""Recall estimates cannot follow edited or unverifiable card content."""

import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet

from app.db import db
from app.learning_fsrs_guard import GUARD_KEY
from tests import test_learning_review as fixture


class LearningFSRSContentGuard(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.LearningReview.asyncSetUp
    asyncTearDown = fixture.LearningReview.asyncTearDown
    setup_card = fixture.LearningReview.setup_card

    async def rate(self, ident, version, request, rating="good"):
        response = await self.client.post(
            f"/api/learning/cards/{ident}/review",
            json={"rating": rating, "expected_version": version, "request_id": request},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn(GUARD_KEY, response.json())
        return response.json()

    async def state(self, ident):
        response = await self.client.get(f"/api/learning/cards/{ident}/fsrs")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def test_content_edit_and_revert_reset_model_but_keep_history_and_receipts(self):
        _, _, card, original = await self.setup_card()
        ident = card["id"]
        first = await self.rate(ident, 1, "r1")
        second = await self.rate(ident, 2, "r2", rating="easy")
        self.assertEqual((await self.state(ident))["fsrs"]["repetitions"], 2)
        note = await self.client.put(
            f"/api/learning/cards/{ident}",
            json={**original, "note": "Новая заметка", "expected_version": 3},
        )
        self.assertEqual(note.status_code, 200, note.text)
        self.assertEqual((await self.state(ident))["fsrs_history_status"], "verified")
        archive = await self.client.put(
            f"/api/learning/cards/{ident}/archive", json={"archived": True, "expected_version": 4}
        )
        self.assertEqual(archive.status_code, 200, archive.text)
        restore = await self.client.put(
            f"/api/learning/cards/{ident}/archive", json={"archived": False, "expected_version": 5}
        )
        self.assertEqual(restore.status_code, 200, restore.text)
        self.assertEqual((await self.state(ident))["fsrs"]["repetitions"], 2)
        with patch("app.learning.time.time", return_value=second["due_at"]):
            edit = await self.client.put(
                f"/api/learning/cards/{ident}",
                json={**original, "answer": "четыре", "expected_version": 6},
            )
            self.assertEqual(edit.status_code, 200, edit.text)
            self.assertNotEqual(edit.json()["due_at"], second["due_at"])
            revert = await self.client.put(
                f"/api/learning/cards/{ident}", json={**original, "expected_version": 7}
            )
            self.assertEqual(revert.status_code, 200, revert.text)
            self.assertNotEqual(revert.json()["due_at"], second["due_at"])
        state = await self.state(ident)
        self.assertEqual(state["fsrs_history_status"], "changed_or_unverifiable")
        self.assertEqual(state["fsrs"]["repetitions"], 0)
        self.assertIsNone(state["fsrs"]["current_retrievability"])
        deck = (await self.client.get("/api/learning/fsrs/analytics")).json()
        self.assertEqual(deck["unverified_history_cards"], 1)
        session = (await self.client.get("/api/learning/session/adaptive")).json()
        self.assertEqual(session["cards"][0]["fsrs_history_status"], "changed_or_unverifiable")
        self.assertIsNone(session["cards"][0]["current_retrievability"])
        self.assertNotIn("answer", session["cards"][0])
        history = (await self.client.get(f"/api/learning/cards/{ident}/history")).json()
        self.assertEqual(len(history), 2)
        replay = await self.client.post(
            f"/api/learning/cards/{ident}/review",
            json={"rating": "good", "expected_version": 1, "request_id": "r1"},
        )
        self.assertEqual(replay.json(), first)
        latest = await self.rate(ident, 8, "r3")
        self.assertEqual(latest["fsrs"]["repetitions"], 1)
        self.assertEqual((await self.state(ident))["fsrs_history_status"], "verified")
        self.assertEqual(
            len((await self.client.get(f"/api/learning/cards/{ident}/history")).json()), 3
        )

    async def test_legacy_history_is_visible_but_not_used_as_verified_state(self):
        _, _, card, _ = await self.setup_card()
        ident = card["id"]
        first = await self.rate(ident, 1, "legacy")
        with db(write=True) as c:
            row = c.execute(
                "SELECT id,result FROM learning_reviews WHERE user_id=? AND card_id=?",
                (self.user, ident),
            ).fetchone()
            receipt = json.loads(row["result"])
            receipt.pop(GUARD_KEY)
            c.execute(
                "UPDATE learning_reviews SET result=? WHERE id=?", (json.dumps(receipt), row["id"])
            )
        state = await self.state(ident)
        self.assertEqual(state["fsrs_history_status"], "legacy_unverified")
        self.assertIsNone(state["fsrs"]["current_retrievability"])
        self.assertEqual(state["due_at"], first["due_at"])
        self.assertEqual(
            len((await self.client.get(f"/api/learning/cards/{ident}/history")).json()), 1
        )
        fresh = await self.rate(ident, 2, "after-legacy")
        self.assertEqual(fresh["fsrs"]["repetitions"], 1)
        self.assertEqual((await self.state(ident))["fsrs_history_status"], "verified")

    async def test_manual_state_survives_encryption_key_change(self):
        _, _, card, _ = await self.setup_card()
        await self.rate(card["id"], 1, "manual")
        from app.sync import CardData, snapshot

        with db(read_only=True) as c:
            payload = snapshot(c, self.user, "card", card["id"])
        transferred = CardData.model_validate(payload)
        self.assertIn(GUARD_KEY, transferred.reviews[0].result)
        with patch.dict(os.environ, {"KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode()}):
            self.assertEqual((await self.state(card["id"]))["fsrs_history_status"], "verified")

    async def test_malformed_private_guard_fails_closed_without_error_or_exposure(self):
        _, _, card, _ = await self.setup_card()
        ident = card["id"]
        await self.rate(ident, 1, "corrupt")
        with db(write=True) as c:
            row = c.execute(
                "SELECT id,result FROM learning_reviews WHERE user_id=? AND card_id=?",
                (self.user, ident),
            ).fetchone()
            value = json.loads(row["result"])
            value[GUARD_KEY] = "не-ascii"
            c.execute(
                "UPDATE learning_reviews SET result=? WHERE id=?", (json.dumps(value), row["id"])
            )
        state = await self.state(ident)
        self.assertEqual(state["fsrs_history_status"], "legacy_unverified")
        self.assertIsNone(state["fsrs"]["current_retrievability"])
        replay = await self.client.post(
            f"/api/learning/cards/{ident}/review",
            json={"rating": "good", "expected_version": 1, "request_id": "corrupt"},
        )
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertNotIn(GUARD_KEY, replay.json())

    async def test_linked_source_change_revocation_and_key_change_fail_closed(self):
        from app.learning_linked import LINKED_PROMPT, question_hash
        from app.models import StudyPack, Task
        from app.provenance import add_origins, origins_for
        from app.service import add_task

        _, _, card, _ = await self.setup_card()
        ident, resource = card["id"], str(uuid4())
        pack = StudyPack(
            title="Сложение",
            summary="Практика",
            slides=[{"title": "Пример", "bullets": ["2+2"]}],
            drills=[
                {
                    "id": "q",
                    "question": "2+2?",
                    "options": ["3", "4"],
                    "answer_index": 1,
                    "explanation": "4",
                }
            ],
        )
        with db(write=True) as c:
            task = add_task(
                c,
                self.user,
                Task(
                    title="Задача",
                    duration_minutes=30,
                    deadline=datetime.now(timezone.utc) + timedelta(days=2),
                ),
            )
            c.execute(
                "INSERT INTO resources VALUES(?,?,?,?)",
                (resource, self.user, task, pack.model_dump_json()),
            )
            add_origins(c, self.user, "resource", resource, origins_for(c, self.user, "task", task))
            c.execute(
                "UPDATE learning_cards SET prompt=?,answer='' WHERE user_id=? AND id=?",
                (LINKED_PROMPT, self.user, ident),
            )
            c.execute(
                "INSERT INTO learning_linked_cards VALUES(?,?,?,?,?)",
                (self.user, ident, task, resource, question_hash("q")),
            )
        await self.rate(ident, 1, "linked")
        self.assertEqual((await self.state(ident))["fsrs_history_status"], "verified")
        self.assertEqual(
            (await self.client.get("/api/learning/fsrs/analytics")).json()[
                "unverified_history_cards"
            ],
            0,
        )
        session = (await self.client.get("/api/learning/session/adaptive")).json()
        self.assertEqual(session["cards"][0]["fsrs_history_status"], "verified")
        self.assertNotIn("answer", session["cards"][0])
        with patch.dict(os.environ, {"KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode()}):
            self.assertEqual(
                (await self.state(ident))["fsrs_history_status"], "changed_or_unverifiable"
            )
        with db(write=True) as c:
            changed = pack.model_copy(deep=True)
            changed.drills[0].options[1] = "четыре"
            c.execute(
                "UPDATE resources SET content=? WHERE user_id=? AND id=?",
                (changed.model_dump_json(), self.user, resource),
            )
        self.assertEqual(
            (await self.state(ident))["fsrs_history_status"], "changed_or_unverifiable"
        )
        self.assertEqual(
            (await self.client.get("/api/learning/fsrs/analytics")).json()[
                "unverified_history_cards"
            ],
            1,
        )
        with db(write=True) as c:
            c.execute("DELETE FROM resources WHERE user_id=? AND id=?", (self.user, resource))
        self.assertEqual((await self.state(ident))["fsrs_history_status"], "source_unavailable")
        other = await self.other_client.get(f"/api/learning/cards/{ident}/fsrs")
        self.assertEqual(other.status_code, 404)
