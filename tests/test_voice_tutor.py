"""Tests for the Realtime Voice Tutor Session Engine."""

from __future__ import annotations

import hashlib
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.db import db, revision
from app.main import app
from app.models import StudyPack, Task
from app.provenance import add_origins
from app.service import add_task
from app.voice_tutor import (
    AUDIO_RETENTION_POLICY,
    CreateVoiceSessionRequest,
    VoiceConsent,
    VoiceSessionStatus,
    VoiceTurnRequest,
    execute_voice_turn,
    get_voice_session,
    list_voice_sessions,
    signal_barge_in,
    start_voice_session,
    terminate_voice_session,
)


class TestVoiceTutor(unittest.TestCase):
    def setUp(self):
        self.user = str(uuid4())
        self.other = str(uuid4())
        self.raw_token = f"test-token-{self.user}"
        self.other_token = f"test-token-{self.other}"

        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_ENCRYPTION_KEY": "test-key-32-bytes-long-for-tests!!",
                "KNOWLY_STORAGE": "local",
            },
            clear=True,
        )
        self.env.start()

        with db(write=True) as c:
            for u, tok in [(self.user, self.raw_token), (self.other, self.other_token)]:
                c.execute(
                    "INSERT INTO users VALUES(?,?)", (u, hashlib.sha256(tok.encode()).hexdigest())
                )
                revision(c, u)

            self.task_id = add_task(
                c,
                self.user,
                Task(
                    title="Закон всемирного тяготения",
                    duration_minutes=45,
                    deadline="2030-01-10T18:00:00Z",
                ),
            )

            self.resource_id = str(uuid4())
            pack = StudyPack(
                title="Гравитация",
                summary="Изучение закона всемирного тяготения F = G * m1 * m2 / r^2.",
                slides=[
                    {
                        "title": "Закон тяготения",
                        "bullets": [
                            "Сила пропорциональна массам тел",
                            "Сила обратно пропорциональна квадрату расстояния",
                        ],
                    }
                ],
                drills=[
                    {
                        "id": "q_grav",
                        "question": "Как изменится сила притяжения при увеличении расстояния в 2 раза?",
                        "options": [
                            "Уменьшится в 4 раза",
                            "Уменьшится в 2 раза",
                            "Увеличится в 4 раза",
                        ],
                        "answer_index": 0,
                        "explanation": "Согласно закону тяготения сила обратно пропорциональна квадрату расстояния.",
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

        self.client = TestClient(app)

    def tearDown(self):
        self.env.stop()

    def test_voice_consent_validation(self):
        # Missing explicit consent raises error
        with self.assertRaises(ValidationError):
            CreateVoiceSessionRequest(
                task_id=self.task_id,
                consent={"acknowledged_audio_processing": False},  # type: ignore
            )

        consent = VoiceConsent(acknowledged_audio_processing=True)
        self.assertEqual(consent.recording_storage_policy, "do_not_store")

    def test_voice_session_creation_multilingual(self):
        with db(write=True) as c:
            # 1. Russian session
            req_ru = CreateVoiceSessionRequest(
                task_id=self.task_id,
                language="ru",
                consent=VoiceConsent(acknowledged_audio_processing=True),
            )
            sess_ru = start_voice_session(c, self.user, req_ru)
            self.assertEqual(sess_ru.status, VoiceSessionStatus.LISTENING)
            self.assertEqual(sess_ru.language, "ru")
            self.assertIn("Закон всемирного тяготения", sess_ru.turns[0].message_text)
            self.assertEqual(sess_ru.turns[0].speaker, "tutor")
            self.assertGreater(sess_ru.turns[0].audio_duration_seconds, 0.0)
            self.assertGreaterEqual(len(sess_ru.turns[0].audio_chunks), 1)
            self.assertEqual(sess_ru.audio_storage_policy, AUDIO_RETENTION_POLICY)

            # 2. Kazakh session
            req_kk = CreateVoiceSessionRequest(
                task_id=self.task_id,
                language="kk",
                consent=VoiceConsent(acknowledged_audio_processing=True),
            )
            sess_kk = start_voice_session(c, self.user, req_kk)
            self.assertEqual(sess_kk.language, "kk")
            self.assertIn("Сәлеметсіз бе", sess_kk.turns[0].message_text)

            # 3. English session
            req_en = CreateVoiceSessionRequest(
                task_id=self.task_id,
                language="en",
                consent=VoiceConsent(acknowledged_audio_processing=True),
            )
            sess_en = start_voice_session(c, self.user, req_en)
            self.assertEqual(sess_en.language, "en")
            self.assertIn("Hello! I am your voice tutor", sess_en.turns[0].message_text)

    def test_socratic_voice_turn_progression_and_anti_spoonfeeding(self):
        with db(write=True) as c:
            req = CreateVoiceSessionRequest(
                task_id=self.task_id,
                language="ru",
                consent=VoiceConsent(acknowledged_audio_processing=True),
            )
            sess = start_voice_session(c, self.user, req)

            # Turn 1: Student asks for direct answer
            turn_1_req = VoiceTurnRequest(student_transcript="Скажи готовый ответ пожалуйста")
            s1 = execute_voice_turn(c, self.user, sess.session_id, turn_1_req)

            # Socratic guard: Tutor refuses to spoon-feed
            tutor_turn = s1.turns[-1]
            self.assertEqual(tutor_turn.speaker, "tutor")
            self.assertIn("не могу назвать готовый ответ", tutor_turn.message_text)
            self.assertEqual(tutor_turn.socratic_stage, "scaffold")

            # Turn 2: Student engages with context
            turn_2_req = VoiceTurnRequest(
                student_transcript="Сила тяготения зависит от расстояния между телами"
            )
            s2 = execute_voice_turn(c, self.user, sess.session_id, turn_2_req)
            self.assertEqual(s2.current_turn_index, 5)
            self.assertIn("следующий шаг", s2.turns[-1].message_text)

    def test_barge_in_and_cancellation(self):
        with db(write=True) as c:
            req = CreateVoiceSessionRequest(
                task_id=self.task_id,
                language="ru",
                consent=VoiceConsent(acknowledged_audio_processing=True),
            )
            sess = start_voice_session(c, self.user, req)

            # Student signals barge-in while tutor is speaking
            barge_res = signal_barge_in(c, self.user, sess.session_id)
            self.assertEqual(barge_res["status"], "interrupted")

            sess_updated = get_voice_session(c, self.user, sess.session_id)
            self.assertEqual(sess_updated.status, VoiceSessionStatus.INTERRUPTED)
            self.assertTrue(sess_updated.turns[-1].barge_in_occurred)

            # Subsequent turn can resume normally
            next_turn = execute_voice_turn(
                c,
                self.user,
                sess.session_id,
                VoiceTurnRequest(student_transcript="Я хочу уточнить про радиус"),
            )
            self.assertEqual(next_turn.status, VoiceSessionStatus.LISTENING)

    def test_session_duration_expiration(self):
        with db(write=True) as c:
            now = 1000.0
            req = CreateVoiceSessionRequest(
                task_id=self.task_id,
                max_duration_seconds=60,
                consent=VoiceConsent(acknowledged_audio_processing=True),
            )
            sess = start_voice_session(c, self.user, req, now=now)
            self.assertEqual(sess.remaining_seconds, 60.0)

            # Check after 70 seconds -> expired
            expired_sess = get_voice_session(c, self.user, sess.session_id, now=now + 70.0)
            self.assertEqual(expired_sess.status, VoiceSessionStatus.EXPIRED)
            self.assertEqual(expired_sess.remaining_seconds, 0.0)

            # Trying to submit turn after expiration raises 409
            with self.assertRaises(HTTPException) as ctx:
                execute_voice_turn(
                    c,
                    self.user,
                    sess.session_id,
                    VoiceTurnRequest(student_transcript="Слишком поздно"),
                    now=now + 75.0,
                )
            self.assertEqual(ctx.exception.status_code, 409)

    def test_session_turn_quota(self):
        with db(write=True) as c:
            req = CreateVoiceSessionRequest(
                task_id=self.task_id,
                max_turns=3,  # Initial greeting is 1, next student+tutor is 3 turns total
                consent=VoiceConsent(acknowledged_audio_processing=True),
            )
            sess = start_voice_session(c, self.user, req)

            # Turn 1 (student + tutor = 3 total turns)
            s1 = execute_voice_turn(
                c,
                self.user,
                sess.session_id,
                VoiceTurnRequest(student_transcript="Первый вопрос"),
            )
            self.assertEqual(s1.status, VoiceSessionStatus.COMPLETED)

            # Subsequent turn fails with quota limit
            with self.assertRaises(HTTPException) as ctx:
                execute_voice_turn(
                    c,
                    self.user,
                    sess.session_id,
                    VoiceTurnRequest(student_transcript="Лишний вопрос"),
                )
            self.assertEqual(ctx.exception.status_code, 409)

    def test_session_termination_and_listing(self):
        with db(write=True) as c:
            req = CreateVoiceSessionRequest(
                task_id=self.task_id,
                consent=VoiceConsent(acknowledged_audio_processing=True),
            )
            sess = start_voice_session(c, self.user, req)

            sessions_list = list_voice_sessions(c, self.user)
            self.assertGreaterEqual(len(sessions_list), 1)
            self.assertEqual(sessions_list[0]["session_id"], sess.session_id)

            term_res = terminate_voice_session(c, self.user, sess.session_id)
            self.assertEqual(term_res["status"], "completed")

            sess_after = get_voice_session(c, self.user, sess.session_id)
            self.assertEqual(sess_after.status, VoiceSessionStatus.COMPLETED)

    def test_multi_user_isolation(self):
        with db(write=True) as c:
            req = CreateVoiceSessionRequest(
                task_id=self.task_id,
                consent=VoiceConsent(acknowledged_audio_processing=True),
            )
            sess = start_voice_session(c, self.user, req)

            # Other user cannot access session
            with self.assertRaises(HTTPException) as ctx:
                get_voice_session(c, self.other, sess.session_id)
            self.assertEqual(ctx.exception.status_code, 404)

            with self.assertRaises(HTTPException) as ctx:
                execute_voice_turn(
                    c,
                    self.other,
                    sess.session_id,
                    VoiceTurnRequest(student_transcript="Вторжение"),
                )
            self.assertEqual(ctx.exception.status_code, 404)

    def test_http_api_endpoints_and_cache_control(self):
        headers = {"Authorization": f"Bearer {self.raw_token}"}

        # 1. POST /api/voice/sessions
        create_payload = {
            "task_id": self.task_id,
            "language": "ru",
            "max_duration_seconds": 600,
            "max_turns": 10,
            "consent": {
                "acknowledged_audio_processing": True,
                "recording_storage_policy": "do_not_store",
            },
        }
        resp = self.client.post("/api/voice/sessions", json=create_payload, headers=headers)
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.headers.get("Cache-Control"), "private, no-store")
        data = resp.json()
        session_id = data["session_id"]
        self.assertEqual(data["status"], "listening")
        self.assertIn("Закон всемирного тяготения", data["task_title"])

        # 2. GET /api/voice/sessions
        list_resp = self.client.get("/api/voice/sessions", headers=headers)
        self.assertEqual(list_resp.status_code, 200)
        self.assertEqual(list_resp.headers.get("Cache-Control"), "private, no-store")
        self.assertGreaterEqual(len(list_resp.json()), 1)

        # 3. GET /api/voice/sessions/{id}
        get_resp = self.client.get(f"/api/voice/sessions/{session_id}", headers=headers)
        self.assertEqual(get_resp.status_code, 200)
        self.assertEqual(get_resp.json()["session_id"], session_id)

        # 4. POST /api/voice/sessions/{id}/turn
        turn_payload = {
            "student_transcript": "Масса одного тела удвоилась",
            "audio_duration_seconds": 3.2,
            "barge_in": False,
        }
        turn_resp = self.client.post(
            f"/api/voice/sessions/{session_id}/turn", json=turn_payload, headers=headers
        )
        self.assertEqual(turn_resp.status_code, 200)
        turn_data = turn_resp.json()
        self.assertEqual(turn_data["current_turn_index"], 3)
        self.assertGreaterEqual(len(turn_data["turns"][-1]["audio_chunks"]), 1)

        # 5. POST /api/voice/sessions/{id}/barge-in
        barge_resp = self.client.post(f"/api/voice/sessions/{session_id}/barge-in", headers=headers)
        self.assertEqual(barge_resp.status_code, 200)
        self.assertEqual(barge_resp.json()["status"], "interrupted")

        # 6. POST /api/voice/sessions/{id}/terminate
        term_resp = self.client.post(f"/api/voice/sessions/{session_id}/terminate", headers=headers)
        self.assertEqual(term_resp.status_code, 200)
        self.assertEqual(term_resp.json()["status"], "completed")


if __name__ == "__main__":
    unittest.main()
