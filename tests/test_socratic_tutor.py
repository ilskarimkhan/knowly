"""tests/test_socratic_tutor.py - Verification tests for Phase 1.1 Socratic Tutoring.

Verifies:
  - Step 1 -> 2 -> 3 Socratic scaffolding progression without answer dumping.
  - Intelligent handling of student errors (projection sign a < 0, SI unit conversions).
  - Escape hatch functionality ("просто дай ответ", "нет времени, реши сам").
  - Integration with session context, chat_actions, and agent.chat().
"""

import hashlib
import os
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet

from app.db import db
from app.models import Chat
from app.session_context import (
    get_socratic_state,
    reset_socratic_state,
)
from app.socratic_tutor import (
    SocraticStep,
    analyze_problem,
    handle_socratic_turn,
    is_escape_hatch,
    is_socratic_trigger,
)


class TestSocraticTutor(unittest.IsolatedAsyncioTestCase):
    """Test suite for Socratic tutoring engine and pedagogical scaffolding."""

    def setUp(self):
        self.user = f"user_{uuid4().hex[:8]}"
        reset_socratic_state(self.user)

    def tearDown(self):
        reset_socratic_state(self.user)

    def test_socratic_trigger_detection(self):
        """Validates recognition of academic problems vs tasks or searches."""
        valid_triggers = [
            "Помоги решить задачу: Поезд тормозит со скорости 72 км/ч с постоянным ускорением 2 м/с². Сколько времени займет торможение?",
            "Разбери со мной задачу по кинематике",
            "Пошагово объясни как решить задачу: автомобиль разгоняется с ускорением 3 м/с2",
            "Задача: поезд тормозит со скорости 54 км/ч, найти время остановки",
            "Как решать задачу: тело брошено вверх со скоростью 20 м/с, найти высоту",
            "Поезд тормозит со скорости 72 км/ч с ускорением 2 м/с², сколько времени займет остановка?",
        ]
        for text in valid_triggers:
            self.assertTrue(is_socratic_trigger(text), f"Failed to trigger on: {text}")

        invalid_triggers = [
            "Запланируй задачу по физике на завтра в 18:00",
            "Напомни сделать домашку по геометрии",
            "Поставь задачу: прочитать параграф 5",
            "Найди в моих материалах конспект по физике",
            "Привет, как дела?",
        ]
        for text in invalid_triggers:
            self.assertFalse(is_socratic_trigger(text), f"Falsely triggered on: {text}")

    def test_escape_hatch_detection(self):
        """Verifies detection of explicit demands for immediate answers."""
        escapes = [
            "просто дай ответ",
            "дай готовый ответ",
            "нет времени, реши сам",
            "хватит вопросов, просто ответ",
            "реши полностью",
            "сдаюсь",
            "скажи ответ",
            "реши задачу сам",
            "дай сразу ответ",
        ]
        for text in escapes:
            self.assertTrue(is_escape_hatch(text), f"Failed escape hatch on: {text}")

        non_escapes = [
            "v = v0 - at",
            "время равно 10 секунд",
            "ускорение отрицательное",
            "подскажи пожалуйста",
        ]
        for text in non_escapes:
            self.assertFalse(is_escape_hatch(text), f"Falsely flagged escape on: {text}")

    def test_problem_analysis_braking(self):
        """Checks automatic parameter extraction for deceleration problems."""
        text = "Поезд тормозит со скорости 72 км/ч с постоянным ускорением 2 м/с². Сколько времени займет торможение до полной остановки?"
        analysis = analyze_problem(text)

        self.assertEqual(analysis["type"], "kinematics_braking")
        self.assertEqual(analysis["v0"], 20.0)  # 72 / 3.6
        self.assertEqual(analysis["acc"], 2.0)
        self.assertEqual(analysis["target_value"], 10.0)
        self.assertIn("10", analysis["target_display"])
        self.assertIn("v = v_0 - at", analysis["full_solution"])

    def test_full_socratic_dialogue_flow_1_to_3_and_completion(self):
        """Verifies step-by-step Socratic inquiry: Step 1 -> Step 2 -> Step 3 -> Completion."""
        problem = "Поезд тормозит со скорости 72 км/ч с постоянным ускорением 2 м/с². Сколько времени займет торможение до полной остановки?"

        # Turn 1: Initial problem submission (Initiates Step 1)
        r1 = handle_socratic_turn(self.user, problem)
        self.assertEqual(r1["step"], int(SocraticStep.GIVEN_AND_LAWS))
        self.assertTrue(r1["is_active"])
        self.assertEqual(r1["status"], "started")
        self.assertIn("Шаг 1", r1["text"])
        self.assertIn("Дано", r1["text"])
        # Invariant: Opening turn does NOT reveal the final answer (10 seconds)
        self.assertNotIn("Ответ: 10", r1["text"])
        self.assertNotIn("t = 10 с", r1["text"])

        # Turn 2: Student correctly identifies knowns and base formula
        r2 = handle_socratic_turn(
            self.user,
            "Начальная скорость v0 = 72 км/ч это 20 м/с, конечное v = 0, закон v = v0 + at",
        )
        self.assertEqual(r2["step"], int(SocraticStep.REASONING_AND_MATH))
        self.assertTrue(r2["is_active"])
        self.assertEqual(r2["status"], "step_progress")
        self.assertIn("Шаг 2", r2["text"])
        self.assertIn("знаком проекции", r2["text"])

        # Turn 3: Student correctly reasons about the negative projection sign and expresses t
        r3 = handle_socratic_turn(
            self.user, "Ускорение с минусом так как тормозит, 0 = v0 - at, значит t = v0 / a"
        )
        self.assertEqual(r3["step"], int(SocraticStep.FINAL_AND_SUMMARY))
        self.assertTrue(r3["is_active"])
        self.assertEqual(r3["status"], "step_progress")
        self.assertIn("Шаг 3", r3["text"])
        self.assertIn("Финальный расчёт", r3["text"])

        # Turn 4: Student provides final numerical calculation and units
        r4 = handle_socratic_turn(self.user, "Получается t = 20 / 2 = 10 секунд")
        self.assertEqual(r4["step"], int(SocraticStep.COMPLETED))
        self.assertFalse(r4["is_active"])
        self.assertEqual(r4["status"], "completed")
        self.assertIn("10 секунд", r4["text"])
        self.assertIn("Итог решения", r4["text"])

        # Invariant: session state is now inactive
        state = get_socratic_state(self.user)
        self.assertFalse(state.is_active)

    def test_student_error_handling_si_unit_conversion(self):
        """Verifies gentle pedagogical guidance when student forgets to convert km/h to m/s."""
        problem = "Поезд тормозит со скорости 72 км/ч с постоянным ускорением 2 м/с². Сколько времени займет торможение?"
        handle_socratic_turn(self.user, problem)

        # Student mentions 72 directly without converting to m/s
        r2 = handle_socratic_turn(self.user, "Дано скорость 72 и ускорение 2")
        self.assertEqual(r2["step"], int(SocraticStep.GIVEN_AND_LAWS))
        self.assertTrue(r2["is_active"])
        self.assertEqual(r2["status"], "hint")
        self.assertIn("единицам измерения", r2["text"].lower())
        self.assertIn("3.6", r2["text"])

    def test_student_error_handling_projection_sign(self):
        """Verifies physical explanation when student makes a sign error leading to negative time."""
        problem = "Поезд тормозит со скорости 72 км/ч с постоянным ускорением 2 м/с². Сколько времени займет торможение?"
        handle_socratic_turn(self.user, problem)
        handle_socratic_turn(self.user, "v0 = 20 м/с, a = 2 м/с2, v = v0 + at")

        # Student claims positive acceleration or gets negative time
        r_err = handle_socratic_turn(self.user, "ускорение со знаком плюс, значит t = -10 секунд")
        self.assertEqual(r_err["step"], int(SocraticStep.REASONING_AND_MATH))
        self.assertTrue(r_err["is_active"])
        self.assertEqual(r_err["status"], "hint")
        self.assertIn("не может быть отрицательным", r_err["text"])
        self.assertIn("тормозит", r_err["text"])

    def test_student_error_handling_calculation_slip(self):
        """Verifies tutor catches arithmetic slips in final calculation (e.g. 72 / 2 = 36)."""
        problem = "Поезд тормозит со скорости 72 км/ч с постоянным ускорением 2 м/с². Сколько времени займет торможение?"
        handle_socratic_turn(self.user, problem)
        handle_socratic_turn(self.user, "v0 = 20 м/с, a = 2 м/с2, v = v0 + at")
        handle_socratic_turn(self.user, "t = v0 / a")

        # Student calculates 36 using 72 instead of 20
        r_slip = handle_socratic_turn(self.user, "Ответ 36 секунд")
        self.assertEqual(r_slip["step"], int(SocraticStep.FINAL_AND_SUMMARY))
        self.assertTrue(r_slip["is_active"])
        self.assertEqual(r_slip["status"], "hint")
        self.assertIn("перевод единиц", r_slip["text"].lower())

    def test_escape_hatch_provides_full_solution(self):
        """Verifies student can break out of Socratic mode at any step and receive full solution."""
        problem = "Поезд тормозит со скорости 72 км/ч с постоянным ускорением 2 м/с². Сколько времени займет торможение?"
        handle_socratic_turn(self.user, problem)

        # Student demands immediate answer
        r_escape = handle_socratic_turn(self.user, "просто дай ответ, нет времени")
        self.assertEqual(r_escape["step"], int(SocraticStep.COMPLETED))
        self.assertFalse(r_escape["is_active"])
        self.assertEqual(r_escape["status"], "escape_hatch")
        self.assertIn("Полное оформленное решение задачи", r_escape["text"])
        self.assertIn("v = v_0 - at", r_escape["text"])
        self.assertIn("10", r_escape["text"])

        state = get_socratic_state(self.user)
        self.assertFalse(state.is_active)

    def test_cancel_request(self):
        """Verifies user can stop the tutoring session cleanly."""
        problem = "Поезд тормозит со скорости 72 км/ч с ускорением 2 м/с²"
        handle_socratic_turn(self.user, problem)
        self.assertTrue(get_socratic_state(self.user).is_active)

        r_cancel = handle_socratic_turn(self.user, "стоп")
        self.assertEqual(r_cancel["status"], "cancelled")
        self.assertFalse(r_cancel["is_active"])
        self.assertFalse(get_socratic_state(self.user).is_active)

    def test_chat_actions_intent_and_execution_integration(self):
        """Verifies integration with parse_task_intent and execute_chat_action."""
        from app.chat_actions import execute_chat_action, parse_task_intent

        problem = "Помоги решить задачу: поезд тормозит со скорости 72 км/ч с ускорением 2 м/с²"

        # 1. Parsing intent
        intent = parse_task_intent(problem, user_id=self.user)
        self.assertIsNotNone(intent)
        self.assertEqual(intent["action"], "socratic")

        # 2. Executing chat action
        res = execute_chat_action(None, self.user, problem)
        self.assertIsNotNone(res)
        self.assertIn("Шаг 1", res["text"])
        self.assertEqual(res["socratic_step"], 1)

        # 3. Follow-up turn within active session
        followup_intent = parse_task_intent("v0 = 20 м/с, v = 0, a = 2", user_id=self.user)
        self.assertEqual(followup_intent["action"], "socratic")
        self.assertTrue(followup_intent["is_ongoing"])

        res2 = execute_chat_action(None, self.user, "v0 = 20 м/с, v = 0, a = 2")
        self.assertEqual(res2["socratic_step"], 2)
        self.assertIn("Шаг 2", res2["text"])

    async def test_agent_chat_socratic_integration(self):
        """Verifies direct agent.chat() integration with database persistence and Socratic step tracking."""
        from app.agent import chat

        tmp = tempfile.TemporaryDirectory()
        env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": tmp.name + "/db",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            },
            clear=True,
        )
        env.start()
        try:
            with db(write=True) as c:
                c.execute(
                    "INSERT INTO users VALUES(?,?)",
                    (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
                )

            body = Chat(
                text="Помоги решить задачу: Поезд тормозит со скорости 72 км/ч с постоянным ускорением 2 м/с². Сколько времени займет торможение?",
                request_id="req_socr_1",
            )
            resp = await chat(self.user, body)

            self.assertIn("Шаг 1", resp["reply"])
            self.assertEqual(resp.get("socratic_step"), 1)
            self.assertEqual(resp.get("socratic_status"), "started")

            # Check that conversation turn was persisted in DB
            with db(read_only=True) as c:
                stored = c.execute(
                    "SELECT response FROM conversations WHERE user_id=? AND request_id=?",
                    (self.user, "req_socr_1"),
                ).fetchone()
                self.assertIsNotNone(stored)
                self.assertIn("Шаг 1", stored["response"])

            # Follow-up turn: escape hatch
            body_esc = Chat(text="просто дай ответ", request_id="req_socr_2")
            resp_esc = await chat(self.user, body_esc)
            self.assertIn("Полное оформленное решение", resp_esc["reply"])
            self.assertEqual(resp_esc.get("socratic_status"), "escape_hatch")

        finally:
            env.stop()
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
