"""Automated unit and integration tests for learning card and review sync."""

import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.db import changed, db
from app.learning import create_subject, create_topic
from app.learning_linked import LINKED_PROMPT, question_hash
from app.models import StudyPack
from app.sync import dumps, run, snapshot
from tests import test_offline as fixture


class LearningSyncTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.Offline.asyncSetUp
    asyncTearDown = fixture.Offline.asyncTearDown
    task = fixture.Offline.task
    remote_request = fixture.Offline.remote_request

    async def test_sync_subjects_and_topics_push_and_pull(self):
        """Subjects and topics sync with dependency ordering and CAS versioning."""
        sub = create_subject(self.user, "Mathematics")
        sub_id = sub["id"]
        top = create_topic(self.user, sub_id, "Algebra")
        top_id = top["id"]

        status = (await self.client.get("/api/sync/status")).json()
        self.assertEqual(status["learning_data_sync"], "active")
        self.assertEqual(status["pending"], 2)

        result = await run(self.user, self.remote_token, self.remote)
        self.assertEqual(result["pushed"], 2)

        status_after = (await self.client.get("/api/sync/status")).json()
        self.assertEqual(status_after["pending"], 0)

        # Verify remote server database has the subject and topic
        with patch.dict(os.environ, self.remote_env), db(read_only=True) as c:
            remote_sub = c.execute(
                "SELECT * FROM learning_subjects WHERE user_id=? AND id=?",
                (self.remote_user, sub_id),
            ).fetchone()
            self.assertIsNotNone(remote_sub)
            self.assertEqual(remote_sub["name"], "Mathematics")

            remote_top = c.execute(
                "SELECT * FROM learning_topics WHERE user_id=? AND id=?",
                (self.remote_user, top_id),
            ).fetchone()
            self.assertIsNotNone(remote_top)
            self.assertEqual(remote_top["name"], "Algebra")
            self.assertEqual(remote_top["subject_id"], sub_id)

    async def test_sync_manual_cards_and_reviews_atomic(self):
        """Cards and their review history are synchronized atomically."""
        sub = create_subject(self.user, "Biology")
        top = create_topic(self.user, sub["id"], "Cell Theory")

        # Create flashcard
        card_resp = await self.client.post(
            "/api/learning/cards",
            json={
                "topic_id": top["id"],
                "kind": "flashcard",
                "prompt": "What is the powerhouse of the cell?",
                "answer": "Mitochondria",
                "note": "Organelle",
            },
        )
        self.assertEqual(card_resp.status_code, 201, card_resp.text)
        card_id = card_resp.json()["id"]

        # Review card with 'good' rating
        req_id_1 = str(uuid4())
        review_resp = await self.client.post(
            f"/api/learning/cards/{card_id}/review",
            json={"request_id": req_id_1, "rating": "good", "expected_version": 1},
        )
        self.assertEqual(review_resp.status_code, 200, review_resp.text)
        review_data = review_resp.json()
        self.assertEqual(review_data["box"], 1)

        # Inspect local snapshot: card payload must include reviews
        with db(read_only=True) as c:
            snap = snapshot(c, self.user, "card", card_id)
            self.assertEqual(snap["prompt"], "What is the powerhouse of the cell?")
            self.assertEqual(snap["answer"], "Mitochondria")
            self.assertEqual(snap["box"], 1)
            self.assertEqual(len(snap["reviews"]), 1)
            self.assertEqual(snap["reviews"][0]["request_id"], req_id_1)
            self.assertEqual(snap["reviews"][0]["rating"], "good")

        # Run sync pass
        result = await run(self.user, self.remote_token, self.remote)
        self.assertEqual(result["pushed"], 3)  # subject, topic, card

        # Verify remote server has both card and review record
        with patch.dict(os.environ, self.remote_env), db(read_only=True) as c:
            rcard = c.execute(
                "SELECT * FROM learning_cards WHERE user_id=? AND id=?",
                (self.remote_user, card_id),
            ).fetchone()
            self.assertIsNotNone(rcard)
            self.assertEqual(rcard["box"], 1)
            self.assertEqual(rcard["prompt"], "What is the powerhouse of the cell?")

            rreviews = c.execute(
                "SELECT * FROM learning_reviews WHERE user_id=? AND card_id=?",
                (self.remote_user, card_id),
            ).fetchall()
            self.assertEqual(len(rreviews), 1)
            self.assertEqual(rreviews[0]["request_id"], req_id_1)
            self.assertEqual(rreviews[0]["rating"], "good")

        # Add a second review locally
        req_id_2 = str(uuid4())
        review_resp_2 = await self.client.post(
            f"/api/learning/cards/{card_id}/review",
            json={"request_id": req_id_2, "rating": "easy", "expected_version": 2},
        )
        self.assertEqual(review_resp_2.status_code, 200)
        self.assertEqual(review_resp_2.json()["box"], 3)

        # Sync again
        result_2 = await run(self.user, self.remote_token, self.remote)
        self.assertEqual(result_2["pushed"], 1)  # only card updated

        # Verify remote server now has box=3 and 2 reviews
        with patch.dict(os.environ, self.remote_env), db(read_only=True) as c:
            rcard_2 = c.execute(
                "SELECT * FROM learning_cards WHERE user_id=? AND id=?",
                (self.remote_user, card_id),
            ).fetchone()
            self.assertEqual(rcard_2["box"], 3)
            rreviews_2 = c.execute(
                "SELECT * FROM learning_reviews WHERE user_id=? AND card_id=? ORDER BY reviewed_at ASC",
                (self.remote_user, card_id),
            ).fetchall()
            self.assertEqual(len(rreviews_2), 2)
            self.assertEqual(rreviews_2[1]["request_id"], req_id_2)

    async def test_sync_tombstones_and_deletion_propagation(self):
        """Deleting a card or topic propagates tombstones and prevents resurrection."""
        sub = create_subject(self.user, "History")
        top = create_topic(self.user, sub["id"], "WWII")
        card_resp = await self.client.post(
            "/api/learning/cards",
            json={
                "topic_id": top["id"],
                "kind": "flashcard",
                "prompt": "Year WWII ended?",
                "answer": "1945",
                "note": "",
            },
        )
        card_id = card_resp.json()["id"]

        # Push to remote
        await run(self.user, self.remote_token, self.remote)

        with patch.dict(os.environ, self.remote_env), db(read_only=True) as c:
            self.assertIsNotNone(
                c.execute(
                    "SELECT 1 FROM learning_cards WHERE user_id=? AND id=?",
                    (self.remote_user, card_id),
                ).fetchone()
            )

        # Delete card locally
        del_resp = await self.client.delete(f"/api/learning/cards/{card_id}?version=1")
        self.assertEqual(del_resp.status_code, 200)

        # Check outbox has tombstone
        with db(read_only=True) as c:
            outbox_row = c.execute(
                "SELECT * FROM sync_outbox WHERE user_id=? AND entity_type='card' AND entity_id=?",
                (self.user, card_id),
            ).fetchone()
            self.assertIsNotNone(outbox_row)
            self.assertEqual(outbox_row["deleted"], 1)

        # Sync deletion
        del_result = await run(self.user, self.remote_token, self.remote)
        self.assertEqual(del_result["pushed"], 1)

        # Remote server card is gone and recorded as tombstone in sync_entities
        with patch.dict(os.environ, self.remote_env), db(read_only=True) as c:
            self.assertIsNone(
                c.execute(
                    "SELECT 1 FROM learning_cards WHERE user_id=? AND id=?",
                    (self.remote_user, card_id),
                ).fetchone()
            )
            entity = c.execute(
                "SELECT * FROM sync_entities WHERE user_id=? AND entity_type='card' AND entity_id=?",
                (self.remote_user, card_id),
            ).fetchone()
            self.assertIsNotNone(entity)
            self.assertEqual(entity["deleted"], 1)

    async def test_sync_linked_card_withholds_question_and_answer_on_wire(self):
        """Linked study cards never transmit drill questions or answers across the sync wire."""
        task_id = await self.task()
        sub = create_subject(self.user, "Literature")
        top = create_topic(self.user, sub["id"], "Poetry")
        resource_id = str(uuid4())
        secret_q = "Confidential question from study pack that must stay local"
        secret_a = "Secret answer"

        pack = StudyPack(
            title="Poetry Pack",
            summary="Summary",
            slides=[{"title": "Meter", "bullets": ["Iambic"]}],
            drills=[
                {
                    "id": "q1",
                    "question": secret_q,
                    "options": ["Wrong", secret_a],
                    "answer_index": 1,
                    "explanation": "Correct",
                }
            ],
        )

        with db(write=True) as c:
            c.execute(
                "INSERT INTO resources VALUES(?,?,?,?)",
                (resource_id, self.user, task_id, pack.model_dump_json()),
            )
            card_id = str(uuid4())
            c.execute(
                "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
                (
                    card_id,
                    self.user,
                    top["id"],
                    "mistake",
                    LINKED_PROMPT,
                    "",
                    "",
                    1000.0,
                    1000.0,
                ),
            )
            c.execute(
                "INSERT INTO learning_linked_cards VALUES(?,?,?,?,?)",
                (self.user, card_id, task_id, resource_id, question_hash("q1")),
            )
            changed(c, self.user, "learning.card.created", card_id)

        # Inspect snapshot: prompt and answer must be withheld (None)
        with db(read_only=True) as c:
            snap = snapshot(c, self.user, "card", card_id)
            self.assertIsNone(snap["prompt"])
            self.assertIsNone(snap["answer"])
            self.assertEqual(snap["note"], "")
            self.assertIsNotNone(snap["linked"])
            self.assertEqual(snap["linked"]["task_id"], task_id)
            self.assertEqual(snap["linked"]["resource_id"], resource_id)

        # Push through sync
        result = await run(self.user, self.remote_token, self.remote)
        self.assertGreaterEqual(result["pushed"], 1)

        # Check pull response from server does NOT contain the secret question or answer
        pull_resp = await self.remote_request("GET", "/api/sync/pull?after=0")
        self.assertEqual(pull_resp.status_code, 200)
        self.assertNotIn(secret_q, pull_resp.text)
        self.assertNotIn(secret_a, pull_resp.text)

        # Server stored the linked card with LINKED_PROMPT placeholder and linked reference
        with patch.dict(os.environ, self.remote_env), db(read_only=True) as c:
            rcard = c.execute(
                "SELECT * FROM learning_cards WHERE user_id=? AND id=?",
                (self.remote_user, card_id),
            ).fetchone()
            self.assertIsNotNone(rcard)
            self.assertEqual(rcard["prompt"], LINKED_PROMPT)
            self.assertEqual(rcard["answer"], "")

            rlink = c.execute(
                "SELECT * FROM learning_linked_cards WHERE user_id=? AND card_id=?",
                (self.remote_user, card_id),
            ).fetchone()
            self.assertIsNotNone(rlink)
            self.assertEqual(rlink["question_hash"], question_hash("q1"))

    async def test_sync_cas_conflict_and_resolution(self):
        """Concurrent card edits trigger a CAS conflict and resolve cleanly."""
        sub = create_subject(self.user, "Chemistry")
        top = create_topic(self.user, sub["id"], "Periodic Table")

        card_resp = await self.client.post(
            "/api/learning/cards",
            json={
                "topic_id": top["id"],
                "kind": "flashcard",
                "prompt": "Symbol for Gold?",
                "answer": "Au",
                "note": "",
            },
        )
        card_id = card_resp.json()["id"]

        # Initial push: card is at version 1 everywhere
        await run(self.user, self.remote_token, self.remote)

        # Remote server mutates the card (e.g. reviewed on another device)
        with patch.dict(os.environ, self.remote_env):
            await self.remote_request(
                "POST",
                f"/api/learning/cards/{card_id}/review",
                json={"request_id": str(uuid4()), "rating": "again", "expected_version": 1},
            )

        # Local device concurrently mutates the card (e.g. reviewed locally while offline)
        await self.client.post(
            f"/api/learning/cards/{card_id}/review",
            json={"request_id": str(uuid4()), "rating": "easy", "expected_version": 1},
        )

        # Local sync run attempts to push base_version 1, but remote is at version 2 -> conflict!
        await run(self.user, self.remote_token, self.remote)

        status = (await self.client.get("/api/sync/status")).json()
        self.assertEqual(len(status["conflicts"]), 1)
        self.assertEqual(status["conflicts"][0]["entity_id"], card_id)
        self.assertEqual(status["conflicts"][0]["entity_type"], "card")

        # Resolve conflict by choosing 'remote'
        resolve_resp = await self.client.post(
            "/api/sync/resolve",
            json={"entity_type": "card", "entity_id": card_id, "keep": "remote"},
        )
        self.assertEqual(resolve_resp.status_code, 200)

        # Local card box is now 0 (from remote 'again' review)
        card_local = (await self.client.get(f"/api/learning/cards/{card_id}")).json()
        self.assertEqual(card_local["box"], 0)

        status_after = (await self.client.get("/api/sync/status")).json()
        self.assertEqual(len(status_after["conflicts"]), 0)

    async def test_sync_deferred_dependency_resolution(self):
        """A card or topic with a missing parent is deferred into sync_inbox until the parent arrives."""
        # Server creates subject and topic
        with patch.dict(os.environ, self.remote_env):
            sub_resp = await self.remote_request(
                "POST", "/api/learning/subjects", json={"name": "Physics"}
            )
            self.assertEqual(sub_resp.status_code, 201)
            r_sub_id = sub_resp.json()["id"]

            top_resp = await self.remote_request(
                "POST", f"/api/learning/subjects/{r_sub_id}/topics", json={"name": "Mechanics"}
            )
            self.assertEqual(top_resp.status_code, 201)
            self.assertTrue(bool(top_resp.json()["id"]))

        # Run sync on device: both subject and topic should be pulled and applied in dependency order
        result = await run(self.user, self.remote_token, self.remote)
        self.assertEqual(result["pulled"], 2)

        # Local device now has the subject and topic
        local_subs = (await self.client.get("/api/learning/subjects")).json()
        self.assertEqual(len(local_subs), 1)
        self.assertEqual(local_subs[0]["name"], "Physics")

        local_tops = (
            await self.client.get(f"/api/learning/subjects/{local_subs[0]['id']}/topics")
        ).json()
        self.assertEqual(len(local_tops), 1)
        self.assertEqual(local_tops[0]["name"], "Mechanics")

        # Now test orphan topic deferral directly:
        orphan_top_id = str(uuid4())
        non_existent_sub_id = str(uuid4())
        orphan_remote = {
            "entity_type": "topic",
            "entity_id": orphan_top_id,
            "version": 1,
            "seq": 999,
            "deleted": False,
            "payload": {
                "subject_id": non_existent_sub_id,
                "name": "Orphan Topic",
                "created_at": 1000.0,
            },
        }

        # Deliver orphan topic into device via sync inbox
        with db(write=True) as c:
            c.execute(
                "INSERT INTO sync_inbox VALUES(?,?,?,?)",
                (self.user, "topic", orphan_top_id, dumps(orphan_remote)),
            )

        # Pull pass will retain orphan in sync_inbox because parent subject does not exist
        status = (await self.client.get("/api/sync/status")).json()
        self.assertEqual(status["deferred"], 1)

        # Once parent subject exists, topic can be applied
        with db(write=True) as c:
            c.execute(
                "INSERT INTO learning_subjects VALUES(?,?,?,?,1,?)",
                (non_existent_sub_id, self.user, "Astronomy", "astronomy", 1000.0),
            )
            # Re-seed sync to detect local subject
            changed(c, self.user, "learning.subject.created", non_existent_sub_id)

        # Next sync pass processes deferred topic
        await run(self.user, self.remote_token, self.remote)

        with db(read_only=True) as c:
            # Topic was applied and removed from sync_inbox
            self.assertIsNotNone(
                c.execute(
                    "SELECT 1 FROM learning_topics WHERE user_id=? AND id=?",
                    (self.user, orphan_top_id),
                ).fetchone()
            )
            self.assertIsNone(
                c.execute(
                    "SELECT 1 FROM sync_inbox WHERE user_id=? AND entity_type='topic' AND entity_id=?",
                    (self.user, orphan_top_id),
                ).fetchone()
            )
