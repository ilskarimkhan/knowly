"""Topic Mastery & Knowledge State Engine — comprehensive tests.

Validates:
  1. Empty taxonomy returns zero-topic summary
  2. All-new cards yield novice status
  3. Reviewed cards with high stability yield mastered status
  4. Lapsed cards regress mastery score
  5. Stale detection after inactivity
  6. Subject-scoped filtering
  7. Multi-user isolation
  8. Weakest-topics ordering (ascending by score)
  9. Interpretation disclosure
"""

import hashlib
import json
import os
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet

from app.main import app


class MasteryEngineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_DB": self.tmp.name + "/db",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            },
            clear=True,
        )
        self.env.start()
        self.user = str(uuid4())
        self.other = str(uuid4())
        from app.db import db

        with db(write=True) as c:
            for u in (self.user, self.other):
                c.execute(
                    "INSERT INTO users VALUES(?,?)",
                    (u, hashlib.sha256(u.encode()).hexdigest()),
                )
                c.execute(
                    "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                    (u, "cloud", "adult", "KZ"),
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

    def _create_subject(self, user, name="Math"):
        from app.learning import create_subject

        return create_subject(user, name)["id"]

    def _create_topic(self, user, subject_id, name="Algebra"):
        from app.learning import create_topic

        return create_topic(user, subject_id, name)["id"]

    def _create_card(self, user, topic_id, kind="flashcard", prompt="Q?", answer="A"):
        from app.db import db

        card_id = str(uuid4())
        now = time.time()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
                (card_id, user, topic_id, kind, prompt, answer, "", now, now),
            )
        return card_id

    def _add_review(
        self,
        user,
        card_id,
        rating="good",
        fsrs_state=None,
        stability=30.0,
        difficulty=5.0,
        lapses=0,
        repetitions=3,
        reviewed_at=None,
    ):
        """Insert a review record with an FSRS result snapshot."""
        from app.db import db

        now = reviewed_at or time.time()
        fsrs_data = {
            "stability": stability,
            "difficulty": difficulty,
            "retrievability": 0.95,
            "interval_days": stability,
            "state": fsrs_state or "review",
            "repetitions": repetitions,
            "lapses": lapses,
            "last_reviewed_at": now,
        }
        result = json.dumps({"fsrs": fsrs_data})
        review_id = str(uuid4())
        request_id = str(uuid4())
        fingerprint = hashlib.sha256(request_id.encode()).hexdigest()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO learning_reviews VALUES(?,?,?,?,?,?,?,?)",
                (review_id, user, card_id, request_id, fingerprint, rating, now, result),
            )

    # ── Test 1: Empty taxonomy ─────────────────────────────────────────

    async def test_empty_taxonomy_returns_zero_topics(self):
        """No subjects/topics → empty list, null average, interpretation disclosed."""
        from app.mastery import topic_mastery

        result = topic_mastery(self.user)
        self.assertEqual(result["topics"], [])
        self.assertEqual(result["summary"]["total_topics"], 0)
        self.assertIsNone(result["summary"]["average_score"])
        self.assertIn("interpretation", result)
        self.assertEqual(
            result["interpretation"], "heuristic_mastery_estimate_not_certified_competence"
        )

    # ── Test 2: All-new cards yield novice ──────────────────────────────

    async def test_new_cards_are_novice(self):
        """Topics with only unreviewed cards should have status 'novice' or 'learning'."""
        subj = self._create_subject(self.user, "Physics")
        topic = self._create_topic(self.user, subj, "Mechanics")
        for i in range(3):
            self._create_card(self.user, topic, prompt=f"Q{i}?")

        from app.mastery import topic_mastery

        result = topic_mastery(self.user)
        self.assertEqual(len(result["topics"]), 1)
        t = result["topics"][0]
        self.assertEqual(t["topic_id"], topic)
        self.assertEqual(t["card_count"], 3)
        self.assertEqual(t["new_count"], 3)
        # Unreviewed cards have R=1.0 but zero coverage/maturity → low score
        self.assertIn(t["status"], ("novice", "learning"))
        self.assertIsNone(t["last_reviewed_at"])

    # ── Test 3: High-stability reviewed cards → mastered ───────────────

    async def test_high_stability_cards_mastered(self):
        """Cards reviewed recently with high stability → mastered status."""
        subj = self._create_subject(self.user, "History")
        topic = self._create_topic(self.user, subj, "Ancient Rome")
        now = time.time()

        for i in range(5):
            cid = self._create_card(self.user, topic, prompt=f"Rome Q{i}?")
            self._add_review(
                self.user,
                cid,
                rating="good",
                stability=60.0,  # very stable
                difficulty=3.0,
                repetitions=10,
                lapses=0,
                reviewed_at=now - 86400,  # yesterday
            )

        from app.mastery import topic_mastery

        result = topic_mastery(self.user, now=now)
        self.assertEqual(len(result["topics"]), 1)
        t = result["topics"][0]
        self.assertEqual(t["status"], "mastered")
        self.assertGreaterEqual(t["score"], 0.85)
        self.assertEqual(t["total_lapses"], 0)

    # ── Test 4: Lapsed cards regress mastery ───────────────────────────

    async def test_lapses_reduce_mastery(self):
        """High-lapse cards pull down score vs identical cards without lapses."""
        subj = self._create_subject(self.user, "Chem")
        topic_good = self._create_topic(self.user, subj, "Organic")
        topic_bad = self._create_topic(self.user, subj, "Inorganic")
        now = time.time()

        # Good topic: 3 cards, high stability, zero lapses
        for i in range(3):
            cid = self._create_card(self.user, topic_good, prompt=f"Org Q{i}?")
            self._add_review(
                self.user,
                cid,
                stability=50.0,
                difficulty=3.0,
                lapses=0,
                repetitions=8,
                reviewed_at=now - 3600,
            )

        # Bad topic: 3 cards, low stability, many lapses
        for i in range(3):
            cid = self._create_card(self.user, topic_bad, prompt=f"Inorg Q{i}?")
            self._add_review(
                self.user,
                cid,
                stability=2.0,
                difficulty=8.0,
                lapses=5,
                repetitions=10,
                reviewed_at=now - 3600,
            )

        from app.mastery import topic_mastery

        result = topic_mastery(self.user, now=now)
        self.assertEqual(len(result["topics"]), 2)

        by_id = {t["topic_id"]: t for t in result["topics"]}
        self.assertGreater(by_id[topic_good]["score"], by_id[topic_bad]["score"])
        self.assertGreater(by_id[topic_bad]["total_lapses"], 0)

    # ── Test 5: Stale detection ────────────────────────────────────────

    async def test_stale_detection_after_inactivity(self):
        """Topic with no reviews for >30 days should show 'stale' status."""
        subj = self._create_subject(self.user, "Languages")
        topic = self._create_topic(self.user, subj, "Latin")
        now = time.time()
        old = now - (45 * 86400)  # 45 days ago

        for i in range(3):
            cid = self._create_card(self.user, topic, prompt=f"Latin Q{i}?")
            self._add_review(
                self.user,
                cid,
                stability=10.0,
                difficulty=5.0,
                lapses=1,
                repetitions=3,
                reviewed_at=old,
            )

        from app.mastery import topic_mastery

        result = topic_mastery(self.user, now=now)
        self.assertEqual(len(result["topics"]), 1)
        self.assertEqual(result["topics"][0]["status"], "stale")

    # ── Test 6: Subject-scoped filtering ───────────────────────────────

    async def test_subject_filter(self):
        """When subject_id is provided, only that subject's topics appear."""
        subj_a = self._create_subject(self.user, "Bio")
        subj_b = self._create_subject(self.user, "Geo")
        topic_a = self._create_topic(self.user, subj_a, "Cells")
        topic_b = self._create_topic(self.user, subj_b, "Continents")
        self._create_card(self.user, topic_a, prompt="Cell Q?")
        self._create_card(self.user, topic_b, prompt="Geo Q?")

        from app.mastery import topic_mastery

        result_a = topic_mastery(self.user, subject_id=subj_a)
        self.assertEqual(len(result_a["topics"]), 1)
        self.assertEqual(result_a["topics"][0]["topic_id"], topic_a)

        result_b = topic_mastery(self.user, subject_id=subj_b)
        self.assertEqual(len(result_b["topics"]), 1)
        self.assertEqual(result_b["topics"][0]["topic_id"], topic_b)

    # ── Test 7: Multi-user isolation ───────────────────────────────────

    async def test_multi_user_isolation(self):
        """User A's mastery data is invisible to User B."""
        subj_a = self._create_subject(self.user, "Music")
        topic_a = self._create_topic(self.user, subj_a, "Piano")
        self._create_card(self.user, topic_a, prompt="Piano Q?")

        subj_b = self._create_subject(self.other, "Art")
        topic_b = self._create_topic(self.other, subj_b, "Painting")
        self._create_card(self.other, topic_b, prompt="Art Q?")

        from app.mastery import topic_mastery

        result_a = topic_mastery(self.user)
        result_b = topic_mastery(self.other)

        self.assertEqual(len(result_a["topics"]), 1)
        self.assertEqual(result_a["topics"][0]["topic_id"], topic_a)

        self.assertEqual(len(result_b["topics"]), 1)
        self.assertEqual(result_b["topics"][0]["topic_id"], topic_b)

    # ── Test 8: Weakest-first ordering ─────────────────────────────────

    async def test_weakest_first_ordering(self):
        """Topics should be sorted ascending by score (weakest first)."""
        subj = self._create_subject(self.user, "CS")
        topic_weak = self._create_topic(self.user, subj, "Assembly")
        topic_strong = self._create_topic(self.user, subj, "Python")
        now = time.time()

        # Weak topic: new cards only
        for i in range(3):
            self._create_card(self.user, topic_weak, prompt=f"ASM Q{i}?")

        # Strong topic: well-reviewed cards
        for i in range(3):
            cid = self._create_card(self.user, topic_strong, prompt=f"Py Q{i}?")
            self._add_review(
                self.user,
                cid,
                stability=50.0,
                difficulty=3.0,
                lapses=0,
                repetitions=8,
                reviewed_at=now - 3600,
            )

        from app.mastery import topic_mastery

        result = topic_mastery(self.user, now=now)
        self.assertEqual(len(result["topics"]), 2)
        self.assertLessEqual(
            result["topics"][0]["score"],
            result["topics"][1]["score"],
        )
        # Weak topic should be first
        self.assertEqual(result["topics"][0]["topic_id"], topic_weak)

        # Weakest topics in summary
        weakest = result["summary"]["weakest_topics"]
        self.assertTrue(len(weakest) >= 1)
        self.assertEqual(weakest[0]["topic_id"], topic_weak)

    # ── Test 9: Interpretation disclosure ──────────────────────────────

    async def test_interpretation_always_disclosed(self):
        """Every response carries the interpretation field."""
        from app.mastery import INTERPRETATION, topic_mastery

        result = topic_mastery(self.user)
        self.assertEqual(result["interpretation"], INTERPRETATION)
        self.assertEqual(
            result["interpretation"], "heuristic_mastery_estimate_not_certified_competence"
        )

    # ── Test 10: HTTP API & Cache-Control ──────────────────────────────

    async def test_mastery_http_api_and_cache_control(self):
        """GET /api/learning/mastery returns 200 with private, no-store."""
        subj = self._create_subject(self.user, "Astronomy")
        top = self._create_topic(self.user, subj, "Planets")
        self._create_card(self.user, top, prompt="Mars?")

        resp = await self.client.get("/api/learning/mastery")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("cache-control"), "private, no-store")
        data = resp.json()
        self.assertEqual(len(data["topics"]), 1)
        self.assertEqual(data["topics"][0]["topic_id"], top)
        self.assertEqual(data["summary"]["total_topics"], 1)
        self.assertEqual(
            data["interpretation"], "heuristic_mastery_estimate_not_certified_competence"
        )

    # ── Test 11: HTTP API Subject Filter & 404 ─────────────────────────

    async def test_mastery_http_api_subject_filter_and_validation(self):
        """GET /api/learning/mastery?subject_id=... filters or returns 404."""
        subj_a = self._create_subject(self.user, "Literature")
        subj_b = self._create_subject(self.user, "Poetry")
        top_a = self._create_topic(self.user, subj_a, "Novels")
        self._create_topic(self.user, subj_b, "Haiku")

        resp_a = await self.client.get(f"/api/learning/mastery?subject_id={subj_a}")
        self.assertEqual(resp_a.status_code, 200)
        self.assertEqual(len(resp_a.json()["topics"]), 1)
        self.assertEqual(resp_a.json()["topics"][0]["topic_id"], top_a)

        resp_invalid = await self.client.get(f"/api/learning/mastery?subject_id={str(uuid4())}")
        self.assertEqual(resp_invalid.status_code, 404)

        # Other user cannot access User A's subject
        resp_forbidden = await self.other_client.get(f"/api/learning/mastery?subject_id={subj_a}")
        self.assertEqual(resp_forbidden.status_code, 404)


if __name__ == "__main__":
    unittest.main()
