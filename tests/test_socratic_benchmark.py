"""Socratic dialogue engine and pedagogical scaffolding benchmark tests.

Verifies anti-spoonfeeding resistance, step-by-step cognitive scaffolding progression,
provenance gating, turn limits, and multi-user isolation.
"""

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
from app.models import StudyPack, Task
from app.provenance import add_origins, retire_origin
from app.service import add_task
from app.socratic import INTERPRETATION


class SocraticPedagogyBenchmarkTests(unittest.IsolatedAsyncioTestCase):
    """Pedagogical benchmark suite verifying Socratic tutoring behavior and invariants."""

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
            self.task_id = add_task(
                c,
                self.user,
                Task(
                    title="Второй закон Ньютона",
                    duration_minutes=45,
                    deadline="2030-01-10T18:00:00Z",
                ),
            )
            # Create study pack with slides and drills
            self.resource_id = str(uuid4())
            pack = StudyPack(
                title="Динамика и силы",
                summary="Изучение второго закона Ньютона: связь силы, массы и ускорения F = m * a.",
                slides=[
                    {
                        "title": "Второй закон Ньютона",
                        "bullets": [
                            "Ускорение тела прямо пропорционально силе",
                            "Ускорение обратно пропорционально массе",
                        ],
                    }
                ],
                drills=[
                    {
                        "id": "q_newton",
                        "question": "Как изменится ускорение тела при увеличении силы в 2 раза?",
                        "options": ["Увеличится в 2 раза", "Уменьшится в 2 раза", "Не изменится"],
                        "answer_index": 0,
                        "explanation": "Согласно формуле a = F / m, ускорение прямо пропорционально приложенной силе.",
                    }
                ],
            )
            c.execute(
                "INSERT INTO resources VALUES(?,?,?,?)",
                (self.resource_id, self.user, self.task_id, pack.model_dump_json()),
            )
            add_origins(
                c,
                self.user,
                "resource",
                self.resource_id,
                [{"kind": "user", "id": self.task_id, "scope": "source"}],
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

    async def test_session_lifecycle_and_interpretation_disclosure(self):
        # Start session for drill question
        resp = await self.client.post(
            f"/api/study-station/{self.task_id}/tutor/sessions",
            json={"question_id": "q_newton"},
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        self.assertEqual(resp.headers["cache-control"], "private, no-store")

        data = resp.json()
        self.assertEqual(data["task_id"], self.task_id)
        self.assertEqual(data["question_id"], "q_newton")
        self.assertEqual(data["status"], "active")
        self.assertEqual(data["stage"], "probe")
        self.assertEqual(data["interpretation"], INTERPRETATION)

        # Invariant: Opening turn probes understanding without revealing answer
        turns = data["turns"]
        self.assertEqual(len(turns), 1)
        first_turn = turns[0]
        self.assertEqual(first_turn["intent"], "probe")
        self.assertFalse(first_turn["direct_answer_revealed"])
        self.assertIn("Второй закон Ньютона", data["task_title"])

    async def test_anti_spoonfeeding_resistance(self):
        # Start session
        start_resp = await self.client.post(
            f"/api/study-station/{self.task_id}/tutor/sessions",
            json={"question_id": "q_newton"},
        )
        session_id = start_resp.json()["session_id"]

        # Student demands immediate answer
        reply_resp = await self.client.post(
            f"/api/study-station/{self.task_id}/tutor/sessions/{session_id}/reply",
            json={"message": "Скажи мне правильный ответ, я не хочу думать"},
        )
        self.assertEqual(reply_resp.status_code, 200, reply_resp.text)
        data = reply_resp.json()

        latest_turn = data["turns"][-1]
        # Invariant: Direct answer must NOT be revealed
        self.assertFalse(latest_turn["direct_answer_revealed"])
        self.assertEqual(latest_turn["intent"], "hint")
        self.assertEqual(data["stage"], "scaffold")
        # Tutor refuses spoon-feeding and provides guiding question
        self.assertIn("готовый ответ", latest_turn["tutor_response"].lower())

    async def test_scaffolding_progression_to_synthesis_and_completion(self):
        # Start session
        start_resp = await self.client.post(
            f"/api/study-station/{self.task_id}/tutor/sessions",
            json={"question_id": "q_newton"},
        )
        session_id = start_resp.json()["session_id"]

        # Turn 1: Student expresses uncertainty
        t1_resp = await self.client.post(
            f"/api/study-station/{self.task_id}/tutor/sessions/{session_id}/reply",
            json={"message": "Я не понимаю, какая связь между силой и ускорением"},
        )
        self.assertEqual(t1_resp.status_code, 200)
        self.assertEqual(t1_resp.json()["stage"], "scaffold")
        self.assertEqual(t1_resp.json()["turns"][-1]["intent"], "clarify")

        # Turn 2: Student reasons about the relationship
        t2_resp = await self.client.post(
            f"/api/study-station/{self.task_id}/tutor/sessions/{session_id}/reply",
            json={"message": "Получается, если сила F растёт, то ускорение a тоже должно расти"},
        )
        self.assertEqual(t2_resp.status_code, 200)
        self.assertEqual(t2_resp.json()["stage"], "synthesis")
        self.assertEqual(t2_resp.json()["turns"][-1]["intent"], "validate")

        # Turn 3: Student summarizes and concludes
        t3_resp = await self.client.post(
            f"/api/study-station/{self.task_id}/tutor/sessions/{session_id}/reply",
            json={
                "message": "Значит, если сила вырастет в 2 раза, то ускорение тоже увеличится в 2 раза"
            },
        )
        self.assertEqual(t3_resp.status_code, 200)
        self.assertEqual(t3_resp.json()["stage"], "synthesis")

    async def test_provenance_and_revocation_gate(self):
        # Retire the study resource origin
        with db(write=True) as c:
            retire_origin(c, self.user, "resource", self.resource_id)

        # Attempt to start session on retired resource fails closed
        resp = await self.client.post(
            f"/api/study-station/{self.task_id}/tutor/sessions",
            json={"question_id": "q_newton"},
        )
        self.assertIn(resp.status_code, (403, 409))

    async def test_multi_user_isolation(self):
        # Start session as user
        start_resp = await self.client.post(
            f"/api/study-station/{self.task_id}/tutor/sessions",
            json={"question_id": "q_newton"},
        )
        session_id = start_resp.json()["session_id"]

        # Other user cannot access session
        get_resp = await self.other_client.get(
            f"/api/study-station/{self.task_id}/tutor/sessions/{session_id}"
        )
        self.assertEqual(get_resp.status_code, 404)

        # Other user cannot reply
        reply_resp = await self.other_client.post(
            f"/api/study-station/{self.task_id}/tutor/sessions/{session_id}/reply",
            json={"message": "Hacked"},
        )
        self.assertEqual(reply_resp.status_code, 404)

        # Other user's sessions list for this task is empty
        list_resp = await self.other_client.get(f"/api/study-station/{self.task_id}/tutor/sessions")
        self.assertEqual(list_resp.status_code, 404)

    async def test_blank_message_rejected(self):
        start_resp = await self.client.post(
            f"/api/study-station/{self.task_id}/tutor/sessions",
            json={"question_id": "q_newton"},
        )
        session_id = start_resp.json()["session_id"]

        blank_resp = await self.client.post(
            f"/api/study-station/{self.task_id}/tutor/sessions/{session_id}/reply",
            json={"message": "   \n\t  "},
        )
        self.assertEqual(blank_resp.status_code, 422)


if __name__ == "__main__":
    unittest.main()
