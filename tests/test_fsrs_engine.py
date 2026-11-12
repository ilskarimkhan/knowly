"""Comprehensive tests for the calibrated spaced repetition engine (FSRS-4.5 DSR model)

and retention analytics API.
"""

import hashlib
import os
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet

from app import fsrs
from app.db import db
from app.main import app
from app.models import Task
from app.service import add_task


class FSRSMathModelTests(unittest.TestCase):
    """Unit tests verifying the mathematical properties and invariants of the DSR model."""

    def test_initial_stability_and_difficulty_ordering(self):
        # Initial stability: S0(again) < S0(hard) < S0(good) < S0(easy)
        s_again = fsrs.initial_stability(1)
        s_hard = fsrs.initial_stability(2)
        s_good = fsrs.initial_stability(3)
        s_easy = fsrs.initial_stability(4)

        self.assertLess(s_again, s_hard)
        self.assertLess(s_hard, s_good)
        self.assertLess(s_good, s_easy)

        # Initial difficulty: D0(easy) < D0(good) < D0(hard) < D0(again)
        d_easy = fsrs.initial_difficulty(4)
        d_good = fsrs.initial_difficulty(3)
        d_hard = fsrs.initial_difficulty(2)
        d_again = fsrs.initial_difficulty(1)

        self.assertLess(d_easy, d_good)
        self.assertLess(d_good, d_hard)
        self.assertLess(d_hard, d_again)

        # Invariant: Difficulty is clamped strictly within [1.0, 10.0]
        for grade in range(-5, 10):
            d = fsrs.initial_difficulty(grade)
            self.assertGreaterEqual(d, 1.0)
            self.assertLessEqual(d, 10.0)

    def test_retrievability_properties(self):
        stability = 5.0

        # R(0, S) == 1.0 (immediate recall probability is 100%)
        self.assertEqual(fsrs.retrievability(0.0, stability), 1.0)
        self.assertEqual(fsrs.retrievability(-1.0, stability), 1.0)

        # Canonical FSRS identity: R(S, S) == 0.90 exactly
        # With FACTOR = 19/81 and DECAY = -0.5:
        # (1 + 19/81 * 1)^(-0.5) = (100/81)^(-0.5) = (10/9)^(-1) = 0.90
        r_at_s = fsrs.retrievability(stability, stability)
        self.assertAlmostEqual(r_at_s, 0.90, places=6)

        # Monotonic decay over time: R(t2, S) < R(t1, S) for t2 > t1
        r_1 = fsrs.retrievability(1.0, stability)
        r_5 = fsrs.retrievability(5.0, stability)
        r_10 = fsrs.retrievability(10.0, stability)
        r_30 = fsrs.retrievability(30.0, stability)

        self.assertGreater(r_1, r_5)
        self.assertGreater(r_5, r_10)
        self.assertGreater(r_10, r_30)
        self.assertGreater(r_30, 0.0)

        # Stability scaling: for fixed elapsed time, higher stability yields higher retention
        elapsed = 7.0
        self.assertLess(fsrs.retrievability(elapsed, 2.0), fsrs.retrievability(elapsed, 10.0))

    def test_difficulty_mean_reversion_and_clamping(self):
        d_initial = 8.0
        # Consecutive 'good' ratings (grade=3) should pull difficulty towards d0_good
        d_current = d_initial
        d0_good = fsrs.initial_difficulty(3)
        for _ in range(20):
            d_next = fsrs.next_difficulty(d_current, 3)
            # Should move strictly closer to d0_good
            self.assertLess(abs(d_next - d0_good), abs(d_current - d0_good))
            d_current = d_next

        # Consecutive 'again' ratings should increase difficulty, capped at 10.0
        d_hard_curr = 5.0
        for _ in range(50):
            d_hard_curr = fsrs.next_difficulty(d_hard_curr, 1)
        self.assertAlmostEqual(d_hard_curr, 10.0, places=1)

        # Consecutive 'easy' ratings should decrease difficulty, floored at 1.0
        d_easy_curr = 5.0
        for _ in range(50):
            d_easy_curr = fsrs.next_difficulty(d_easy_curr, 4)
        self.assertAlmostEqual(d_easy_curr, 1.0, places=1)

    def test_stability_growth_and_lapse(self):
        now = 1000000.0
        # Initial review
        item1 = fsrs.step(None, "good", now)
        self.assertEqual(item1.state, "review")
        self.assertEqual(item1.repetitions, 1)
        self.assertEqual(item1.lapses, 0)
        initial_s = item1.stability

        # Second successful review after 3 days
        now += 3 * 86400.0
        item2 = fsrs.step(item1, "good", now)
        self.assertEqual(item2.repetitions, 2)
        self.assertEqual(item2.lapses, 0)
        self.assertGreater(item2.stability, initial_s)

        # Third successful review with "easy" rating yields higher growth
        now += item2.stability * 86400.0
        item3_easy = fsrs.step(item2, "easy", now)
        item3_hard = fsrs.step(item2, "hard", now)
        self.assertGreater(item3_easy.stability, item3_hard.stability)

        # Lapse on card ("again")
        item_lapsed = fsrs.step(item2, "again", now)
        self.assertEqual(item_lapsed.state, "relearning")
        self.assertEqual(item_lapsed.repetitions, 3)
        self.assertEqual(item_lapsed.lapses, 1)
        self.assertLess(item_lapsed.stability, item2.stability)
        # Interval for lapsed card is 10 minutes (~0.00694 days)
        self.assertAlmostEqual(item_lapsed.interval_days, 600.0 / 86400.0, places=4)

    def test_interval_calculation_and_target_retention(self):
        stability = 10.0
        # Default retention target 0.90 -> interval == stability
        self.assertAlmostEqual(fsrs.interval_for_retention(stability, 0.90), stability, places=5)

        # Stricter retention target (e.g. 0.95) requires shorter interval
        interval_95 = fsrs.interval_for_retention(stability, 0.95)
        self.assertLess(interval_95, stability)

        # Relaxed retention target (e.g. 0.80) allows longer interval
        interval_80 = fsrs.interval_for_retention(stability, 0.80)
        self.assertGreater(interval_80, stability)

    def test_honest_mastery_disclosure(self):
        self.assertEqual(
            fsrs.INTERPRETATION, "fsrs_statistical_retention_estimate_not_guaranteed_mastery"
        )


class FSRSAPITests(unittest.IsolatedAsyncioTestCase):
    """End-to-end API tests for FSRS state tracking, reviews, and deck analytics."""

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

    async def setup_card(self, client=None, prompt="2 + 2?"):
        c = client or self.client
        sub_resp = await c.post("/api/learning/subjects", json={"name": "Mathematics"})
        self.assertEqual(sub_resp.status_code, 201)
        sub_id = sub_resp.json()["id"]

        top_resp = await c.post(
            f"/api/learning/subjects/{sub_id}/topics", json={"name": "Arithmetic"}
        )
        self.assertEqual(top_resp.status_code, 201)
        top_id = top_resp.json()["id"]

        card_resp = await c.post(
            "/api/learning/cards",
            json={
                "topic_id": top_id,
                "kind": "flashcard",
                "prompt": prompt,
                "answer": "4",
                "note": "Basic addition",
            },
        )
        self.assertEqual(card_resp.status_code, 201)
        return sub_id, top_id, card_resp.json()["id"]

    async def test_card_fsrs_state_new_unreviewed(self):
        _, _, card_id = await self.setup_card()

        resp = await self.client.get(f"/api/learning/cards/{card_id}/fsrs")
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(resp.headers["cache-control"], "private, no-store")

        data = resp.json()
        self.assertEqual(data["card_id"], card_id)
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["box"], 0)
        self.assertEqual(
            data["interpretation"], "fsrs_statistical_retention_estimate_not_guaranteed_mastery"
        )

        fsrs_info = data["fsrs"]
        self.assertEqual(fsrs_info["state"], "new")
        self.assertIsNone(fsrs_info["stability"])
        self.assertIsNone(fsrs_info["difficulty"])
        self.assertEqual(fsrs_info["repetitions"], 0)
        self.assertEqual(fsrs_info["lapses"], 0)
        self.assertEqual(fsrs_info["current_retrievability"], 1.0)

        # 4-interval preview for new card
        preview = data["next_intervals"]
        self.assertIn("again", preview)
        self.assertIn("hard", preview)
        self.assertIn("good", preview)
        self.assertIn("easy", preview)
        self.assertLess(preview["again"], preview["hard"])
        self.assertLess(preview["hard"], preview["good"])
        self.assertLess(preview["good"], preview["easy"])

    async def test_card_review_updates_fsrs_state_and_history(self):
        _, _, card_id = await self.setup_card()

        # Review card with "good"
        req_id = str(uuid4())
        review_resp = await self.client.post(
            f"/api/learning/cards/{card_id}/review",
            json={"rating": "good", "expected_version": 1, "request_id": req_id},
        )
        self.assertEqual(review_resp.status_code, 200, review_resp.text)
        res = review_resp.json()
        self.assertIn("fsrs", res)
        self.assertEqual(res["fsrs"]["state"], "review")
        self.assertEqual(res["fsrs"]["repetitions"], 1)
        self.assertEqual(res["fsrs"]["lapses"], 0)
        self.assertGreater(res["fsrs"]["stability"], 0.0)

        # Check card FSRS state endpoint
        state_resp = await self.client.get(f"/api/learning/cards/{card_id}/fsrs")
        self.assertEqual(state_resp.status_code, 200)
        state = state_resp.json()
        self.assertEqual(state["version"], 2)
        self.assertEqual(state["fsrs"]["repetitions"], 1)
        self.assertEqual(state["fsrs"]["state"], "review")
        self.assertAlmostEqual(state["fsrs"]["current_retrievability"], 1.0, delta=0.01)

        # Preview reflects updated state
        preview = state["next_intervals"]
        self.assertGreater(preview["good"], 1.0)
        self.assertGreater(preview["easy"], preview["good"])

    async def test_review_idempotency_preserves_fsrs_payload(self):
        _, _, card_id = await self.setup_card()

        req_id = str(uuid4())
        body = {"rating": "easy", "expected_version": 1, "request_id": req_id}
        first = await self.client.post(f"/api/learning/cards/{card_id}/review", json=body)
        self.assertEqual(first.status_code, 200)

        # Replay same request_id
        second = await self.client.post(f"/api/learning/cards/{card_id}/review", json=body)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.json(), second.json())
        self.assertIn("fsrs", second.json())

    async def test_deck_analytics_empty_and_populated(self):
        # Empty deck
        empty_resp = await self.client.get("/api/learning/fsrs/analytics")
        self.assertEqual(empty_resp.status_code, 200)
        empty_data = empty_resp.json()
        self.assertEqual(empty_data["total_cards"], 0)
        self.assertEqual(empty_data["new_cards"], 0)
        self.assertIsNone(empty_data["average_retrievability"])
        self.assertEqual(
            empty_data["interpretation"],
            "fsrs_statistical_retention_estimate_not_guaranteed_mastery",
        )

        # Create cards
        sub, top, card1 = await self.setup_card(prompt="Q1")
        # Second card in same topic
        card2_resp = await self.client.post(
            "/api/learning/cards",
            json={
                "topic_id": top,
                "kind": "flashcard",
                "prompt": "Q2",
                "answer": "A2",
                "note": "",
            },
        )
        self.assertEqual(card2_resp.status_code, 201)

        # Review card1 with "good"
        await self.client.post(
            f"/api/learning/cards/{card1}/review",
            json={"rating": "good", "expected_version": 1, "request_id": str(uuid4())},
        )
        # Card2 remains unreviewed (new)

        # Query deck analytics
        analytics_resp = await self.client.get("/api/learning/fsrs/analytics")
        self.assertEqual(analytics_resp.status_code, 200)
        self.assertEqual(analytics_resp.headers["cache-control"], "private, no-store")

        data = analytics_resp.json()
        self.assertEqual(data["total_cards"], 2)
        self.assertEqual(data["new_cards"], 1)
        self.assertEqual(data["review_cards"], 1)
        self.assertIsNotNone(data["average_retrievability"])
        self.assertGreaterEqual(data["average_retrievability"], 0.90)
        self.assertEqual(data["retention_distribution"]["high"], 1)

    async def test_deck_analytics_topic_filtering(self):
        sub, top1, card1 = await self.setup_card(prompt="Topic 1 Card")

        top2_resp = await self.client.post(
            f"/api/learning/subjects/{sub}/topics", json={"name": "Geometry"}
        )
        top2 = top2_resp.json()["id"]
        await self.client.post(
            "/api/learning/cards",
            json={
                "topic_id": top2,
                "kind": "flashcard",
                "prompt": "Topic 2 Card",
                "answer": "Triangle",
                "note": "",
            },
        )

        # Filter by top1
        resp_t1 = await self.client.get(f"/api/learning/fsrs/analytics?topic_id={top1}")
        self.assertEqual(resp_t1.status_code, 200)
        self.assertEqual(resp_t1.json()["total_cards"], 1)

        # Filter by top2
        resp_t2 = await self.client.get(f"/api/learning/fsrs/analytics?topic_id={top2}")
        self.assertEqual(resp_t2.status_code, 200)
        self.assertEqual(resp_t2.json()["total_cards"], 1)

        # Filter by non-existent topic returns 404
        bad_resp = await self.client.get(f"/api/learning/fsrs/analytics?topic_id={str(uuid4())}")
        self.assertEqual(bad_resp.status_code, 404)

    async def test_user_isolation(self):
        _, _, card_id = await self.setup_card()

        # Other user cannot access card's FSRS state
        resp = await self.other_client.get(f"/api/learning/cards/{card_id}/fsrs")
        self.assertEqual(resp.status_code, 404)

        # Other user's deck analytics sees 0 cards
        other_analytics = await self.other_client.get("/api/learning/fsrs/analytics")
        self.assertEqual(other_analytics.status_code, 200)
        self.assertEqual(other_analytics.json()["total_cards"], 0)


class AdaptiveStudySessionTests(unittest.IsolatedAsyncioTestCase):
    """Integration tests for the adaptive study session engine and topic interleaving."""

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

    async def create_taxonomy(self, subject_name="Physics", topic_name="Mechanics"):
        sub_resp = await self.client.post("/api/learning/subjects", json={"name": subject_name})
        sub_id = sub_resp.json()["id"]
        top_resp = await self.client.post(
            f"/api/learning/subjects/{sub_id}/topics", json={"name": topic_name}
        )
        top_id = top_resp.json()["id"]
        return sub_id, top_id

    async def create_card(self, topic_id, kind="flashcard", prompt="F = ma?"):
        card_resp = await self.client.post(
            "/api/learning/cards",
            json={
                "topic_id": topic_id,
                "kind": kind,
                "prompt": prompt,
                "answer": "Yes, Newton's second law",
                "note": "Private study note",
            },
        )
        return card_resp.json()["id"]

    async def test_empty_deck_returns_clean_session(self):
        resp = await self.client.get("/api/learning/session/adaptive")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers["cache-control"], "private, no-store")
        data = resp.json()
        self.assertEqual(data["cards"], [])
        self.assertEqual(data["total_cards"], 0)
        self.assertEqual(data["counts"]["due_review"], 0)
        self.assertEqual(data["counts"]["new"], 0)
        self.assertEqual(data["interleaved"], False)
        self.assertEqual(data["interpretation"], "adaptive_session_retrieval_priority_heuristic")

    async def test_new_cards_cap_and_mistake_priority(self):
        _, top_id = await self.create_taxonomy()
        for i in range(3):
            await self.create_card(top_id, kind="flashcard", prompt=f"Flashcard {i}")
        for i in range(3):
            await self.create_card(top_id, kind="mistake", prompt=f"Mistake {i}")

        resp = await self.client.get("/api/learning/session/adaptive?limit=10&max_new=2")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["total_cards"], 2)
        self.assertEqual(data["counts"]["new"], 2)
        for c in data["cards"]:
            self.assertEqual(c["kind"], "mistake")
            self.assertTrue(c["is_new"])
            self.assertNotIn("answer", c)
            self.assertNotIn("note", c)

    async def test_due_cards_urgency_and_fsrs_priority(self):
        _, top_id = await self.create_taxonomy()
        cid_lapsed = await self.create_card(top_id, prompt="Lapsed Card")
        await self.client.post(
            f"/api/learning/cards/{cid_lapsed}/review",
            json={"rating": "again", "expected_version": 1, "request_id": str(uuid4())},
        )

        cid_easy = await self.create_card(top_id, prompt="Easy Card")
        await self.client.post(
            f"/api/learning/cards/{cid_easy}/review",
            json={"rating": "easy", "expected_version": 1, "request_id": str(uuid4())},
        )

        resp = await self.client.get("/api/learning/session/adaptive?limit=1&max_new=0")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["total_cards"], 1)
        self.assertEqual(data["cards"][0]["id"], cid_lapsed)

    async def test_topic_interleaving(self):
        sub_id, top1 = await self.create_taxonomy("Science", "Biology")
        top2_resp = await self.client.post(
            f"/api/learning/subjects/{sub_id}/topics", json={"name": "Chemistry"}
        )
        top2 = top2_resp.json()["id"]

        for i in range(3):
            await self.create_card(top1, prompt=f"Bio {i}")
            await self.create_card(top2, prompt=f"Chem {i}")

        resp = await self.client.get("/api/learning/session/adaptive?limit=6&max_new=6")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["total_cards"], 6)
        self.assertTrue(data["interleaved"])
        self.assertEqual(len(data["topics_included"]), 2)

        topics = [c["topic_id"] for c in data["cards"]]
        for idx in range(len(topics) - 1):
            self.assertNotEqual(
                topics[idx],
                topics[idx + 1],
                f"Adjacent cards at index {idx} and {idx + 1} belong to the same topic {topics[idx]}",
            )

    async def test_topic_scoped_session_and_foreign_topic_guard(self):
        sub_id, top1 = await self.create_taxonomy("Lang", "Grammar")
        top2_resp = await self.client.post(
            f"/api/learning/subjects/{sub_id}/topics", json={"name": "Vocab"}
        )
        top2 = top2_resp.json()["id"]

        await self.create_card(top1, prompt="Grammar Card")
        await self.create_card(top2, prompt="Vocab Card")

        resp = await self.client.get(f"/api/learning/session/adaptive?topic_id={top1}")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["total_cards"], 1)
        self.assertEqual(data["cards"][0]["topic_id"], top1)
        self.assertFalse(data["interleaved"])

        bad_resp = await self.client.get(f"/api/learning/session/adaptive?topic_id={str(uuid4())}")
        self.assertEqual(bad_resp.status_code, 404)

        other_resp = await self.other_client.get(f"/api/learning/session/adaptive?topic_id={top1}")
        self.assertEqual(other_resp.status_code, 404)

    async def test_user_isolation_in_adaptive_session(self):
        _, top1 = await self.create_taxonomy()
        await self.create_card(top1, prompt="User 1 Secret Card")

        resp = await self.other_client.get("/api/learning/session/adaptive")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["total_cards"], 0)


if __name__ == "__main__":
    unittest.main()
