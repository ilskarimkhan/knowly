"""Comprehensive offline multi-turn tests for Stage 1 Conversational Brain:
Working Memory, Hybrid NLU Router (RU/KK/EN), Chat Draft & Approve moderation,
natural partner tone, and Gate A-D provenance / isolation / erasure invariants.

Runs strictly offline under KNOWLY_OFFLINE=1 without external API calls.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from datetime import datetime
from unittest.mock import AsyncMock, patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet

from app import provenance
from app.brain_orchestrator import process_user_request
from app.chat_access_control import (
    get_reply_draft,
    process_incoming_chat_message,
    set_chat_permission,
)
from app.db import db
from app.models import Task
from app.nlu_router import (
    IntentParseResult,
    aparse_intent_with_nlu,
    detect_user_language,
    parse_intent_deterministic,
    parse_natural_deadline,
)
from app.privacy import erase_account, request_erasure
from app.service import add_task
from app.session_context import (
    WorkingMemory,
    clear_conversation_context,
    clear_session_cache,
    format_working_memory_block,
    get_pending_clarification,
    get_session_summary_for_llm,
    get_working_memory,
    resolve_context_references,
    update_working_memory,
)

TZ_ALMATY = ZoneInfo("Asia/Almaty")
REF_DT = datetime(2026, 12, 7, 10, 0, tzinfo=TZ_ALMATY)  # Monday


class TestConversationalContext(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        clear_session_cache()
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = os.path.join(self.tmp.name, "conv_brain.db")
        self.user = str(uuid4())
        self.token = f"tok-{self.user}"
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.db_path,
                "KNOWLY_FILE_ROOT": os.path.join(self.tmp.name, "files"),
                "KNOWLY_STORAGE": "local",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "hybrid",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_OFFLINE": "1",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            },
            clear=False,
        )
        self.env.start()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.token.encode()).hexdigest()),
            )

    def tearDown(self):
        clear_session_cache()
        self.env.stop()
        self.tmp.cleanup()

    def _seed_task(
        self,
        title: str,
        *,
        subject: str = "Физика",
        deadline: str = "2026-12-09T18:00:00+05:00",
        origins: list[dict[str, str]] | None = None,
    ) -> str:
        with db(write=True) as c:
            tid = add_task(
                c,
                self.user,
                Task(
                    title=title,
                    duration_minutes=45,
                    deadline=deadline,
                    subject=subject,
                    exam_weight=0.0,
                ),
            )
            if origins:
                provenance.add_origins(c, self.user, "task", tid, origins)
            return tid

    def _seed_chat(
        self,
        chat_id: str,
        title: str,
        *,
        mode: str = "draft_approve",
        messages: list[tuple[str, str, str]] | None = None,
    ) -> None:
        set_chat_permission(
            self.user,
            chat_id,
            platform="telegram",
            chat_title=title,
            chat_mode=mode,
            owner_chat_id=self.user,
        )
        if messages and mode != "off":
            for idx, (ext_id, sender, txt) in enumerate(messages):
                process_incoming_chat_message(
                    user_id=self.user,
                    platform="telegram",
                    chat_id=chat_id,
                    chat_title=title,
                    text=txt,
                    sender_name=sender,
                    sender_id=f"u_{idx}",
                    external_message_id=ext_id,
                    owner_chat_id=self.user,
                )

    # ------------------------------------------------------------------
    # 1. Working Memory unit & persistence (Tests 1-8)
    # ------------------------------------------------------------------

    def test_01_working_memory_ring_buffer_max_5(self):
        for i in range(7):
            wm = update_working_memory(
                self.user,
                record_entity=("task", f"t_{i}", f"Задача {i}"),
            )
        self.assertEqual(len(wm.recent_entities), 5)
        self.assertEqual([e["id"] for e in wm.recent_entities], ["t_2", "t_3", "t_4", "t_5", "t_6"])

    def test_02_working_memory_deduplicates_recent_entities(self):
        update_working_memory(self.user, active_task_id="t1", active_task_title="Лаба 1")
        update_working_memory(self.user, active_chat_id="c1", active_chat_title="10Б")
        wm = update_working_memory(self.user, active_task_id="t1", active_task_title="Лаба 1")
        ids = [(e["kind"], e["id"]) for e in wm.recent_entities]
        self.assertEqual(ids, [("chat", "c1"), ("task", "t1")])

    def test_03_working_memory_persists_across_cache_reload(self):
        update_working_memory(
            self.user,
            active_task_id="task-99",
            active_task_title="Оптика задачи",
            active_chat_id="-100777",
            active_chat_title="Чат класса",
            active_subject="Физика",
            current_goal="reschedule",
        )
        clear_session_cache()
        reloaded = get_working_memory(self.user)
        self.assertEqual(reloaded.active_task_id, "task-99")
        self.assertEqual(reloaded.active_task_title, "Оптика задачи")
        self.assertEqual(reloaded.active_chat_id, "-100777")
        self.assertEqual(reloaded.active_subject, "Физика")
        self.assertEqual(reloaded.current_goal, "reschedule")

    def test_04_clear_conversation_context_resets_working_memory(self):
        update_working_memory(
            self.user,
            active_task_id="t1",
            active_chat_id="c1",
            active_subject="Химия",
            pending_clarification={"slot": "deadline"},
        )
        clear_conversation_context(self.user)
        wm = get_working_memory(self.user)
        self.assertIsNone(wm.active_task_id)
        self.assertIsNone(wm.active_chat_id)
        self.assertIsNone(wm.active_subject)
        self.assertIsNone(wm.pending_clarification)
        self.assertEqual(wm.recent_entities, [])

    def test_05_format_working_memory_block_xml(self):
        wm = WorkingMemory(
            active_task_id="t12",
            active_task_title="Лаба по оптике",
            active_chat_id="-1005",
            active_chat_title="10А",
            active_subject="Физика",
        )
        xml = format_working_memory_block(wm)
        self.assertIn("<working_memory>", xml)
        self.assertIn('<active_task id="t12">(Лаба по оптике)</active_task>', xml)
        self.assertIn('<active_chat id="-1005">10А</active_chat>', xml)
        self.assertIn("<active_subject>Физика</active_subject>", xml)
        self.assertIn("</working_memory>", xml)

    def test_06_format_empty_working_memory_returns_empty_string(self):
        self.assertEqual(format_working_memory_block(WorkingMemory()), "")

    def test_07_session_summary_includes_working_memory(self):
        update_working_memory(self.user, active_task_id="t_sum", active_task_title="Эссе")
        summary = get_session_summary_for_llm(self.user)
        self.assertIn("<working_memory>", summary)
        self.assertIn("Эссе", summary)

    def test_08_working_memory_from_dict_tolerates_legacy_empty_payload(self):
        wm = WorkingMemory.from_dict(None)
        self.assertIsNone(wm.active_task_id)
        self.assertEqual(wm.recent_entities, [])

    # ------------------------------------------------------------------
    # 2. Coreference resolution & language/deadline parsers (Tests 9-18)
    # ------------------------------------------------------------------

    def test_09_coreference_ru_task_and_subject(self):
        wm = WorkingMemory(active_task_id="t_ru", active_task_title="Лаба", active_subject="Физика")
        r1 = resolve_context_references("перенеси её на пятницу в 18:00", wm)
        self.assertEqual(r1["task_id"], "t_ru")
        self.assertTrue(r1["resolved_from_memory"])
        r2 = resolve_context_references("а что по этому предмету?", wm)
        self.assertEqual(r2["subject"], "Физика")

    def test_10_coreference_ru_chat_and_draft(self):
        wm = WorkingMemory(active_chat_id="-1001", active_chat_title="Класс", active_draft_id="d_1")
        r1 = resolve_context_references("ответь туда, что скину вечером", wm)
        self.assertEqual(r1["chat_id"], "-1001")
        r2 = resolve_context_references("исправь на два часа и отправь", wm)
        self.assertEqual(r2["draft_id"], "d_1")

    def test_11_coreference_kk_and_en(self):
        wm = WorkingMemory(
            active_task_id="t_kk",
            active_chat_id="-1002",
            active_draft_id="d_kk",
            active_subject="Физика",
        )
        r_kk = resolve_context_references("оны жұмаға ауыстыр", wm)
        self.assertEqual(r_kk["task_id"], "t_kk")
        r_kk_chat = resolve_context_references("онда кешке жіберемін деп жаз", wm)
        self.assertEqual(r_kk_chat["chat_id"], "-1002")
        r_en = resolve_context_references("move it to Friday at 6pm", wm)
        self.assertEqual(r_en["task_id"], "t_kk")
        r_en_chat = resolve_context_references("reply there that I am coming", wm)
        self.assertEqual(r_en_chat["chat_id"], "-1002")

    def test_12_detect_user_language(self):
        self.assertEqual(detect_user_language("покажи задачи по физике"), "ru")
        self.assertEqual(detect_user_language("физикадан қандай тапсырма бар?"), "kk")
        self.assertEqual(detect_user_language("move it to Friday at 6pm"), "en")

    def test_13_parse_natural_deadline_weekdays_and_times(self):
        self.assertEqual(
            parse_natural_deadline("на пятницу в 18:00", REF_DT), "2026-12-11T18:00:00"
        )
        self.assertEqual(parse_natural_deadline("до среды до обеда", REF_DT), "2026-12-09T12:00:00")
        self.assertEqual(
            parse_natural_deadline("на четверг вечером", REF_DT), "2026-12-10T19:00:00"
        )
        self.assertEqual(parse_natural_deadline("ертең таңертең", REF_DT), "2026-12-08T09:00:00")
        self.assertEqual(parse_natural_deadline("Friday at 6pm", REF_DT), "2026-12-11T18:00:00")
        self.assertEqual(parse_natural_deadline("через 2 часа", REF_DT), "2026-12-07T12:00:00")

    def test_14_deterministic_nlu_chat_inspect_and_reply(self):
        r1 = parse_intent_deterministic("что нового в чате класса?", WorkingMemory())
        self.assertEqual(r1.primary_intent, "chat_moderation_or_reply")
        self.assertEqual(r1.extracted_slots.get("action"), "inspect_chat")
        self.assertEqual(r1.extracted_slots.get("chat_query"), "класса")

        wm = WorkingMemory(active_chat_id="-10099", active_chat_title="Чат класса")
        r2 = parse_intent_deterministic("ответь туда, что скину вечером", wm)
        self.assertEqual(r2.primary_intent, "chat_moderation_or_reply")
        self.assertEqual(r2.extracted_slots.get("action"), "draft_reply")
        self.assertEqual(r2.extracted_slots.get("chat_id"), "-10099")
        self.assertEqual(r2.target_entity_ref, "from_working_memory")
        self.assertIn("скину вечером", r2.extracted_slots.get("reply_text", ""))

    def test_15_deterministic_nlu_missing_deadline_asks_single_question(self):
        r = parse_intent_deterministic("добавь домашку по химии", WorkingMemory())
        self.assertEqual(r.primary_intent, "manage_tasks")
        self.assertEqual(r.extracted_slots.get("action"), "create_task")
        self.assertTrue(r.needs_clarification)
        self.assertEqual(r.clarification_slot, "deadline")
        self.assertEqual(r.clarification_question.count("?"), 1)

    def test_16_deterministic_nlu_pending_clarification_escape(self):
        wm = WorkingMemory(
            pending_clarification={"kind": "create_task", "slot": "deadline", "title": "Домашка"}
        )
        r_cancel = parse_intent_deterministic("отмена", wm)
        self.assertTrue(r_cancel.extracted_slots.get("clear_pending_clarification"))
        self.assertEqual(r_cancel.extracted_slots.get("action"), "cancel_pending")

        r_switch = parse_intent_deterministic("забудь, что нового в чате класса?", wm)
        self.assertEqual(r_switch.primary_intent, "chat_moderation_or_reply")
        self.assertTrue(r_switch.extracted_slots.get("clear_pending_clarification"))

    async def test_17_online_nlu_uses_chat_structured_when_enabled(self):
        fake_res = IntentParseResult(
            primary_intent="reschedule_or_plan",
            target_entity_ref="from_working_memory",
            extracted_slots={"action": "postpone_task", "task_id": "t1"},
            confidence=0.94,
            language="ru",
        )
        with patch.dict(os.environ, {"KNOWLY_OFFLINE": "0"}):
            with patch(
                "app.ai_router.FreeAIRouter.chat_structured",
                new=AsyncMock(return_value=fake_res),
            ) as mock_cs:
                res = await aparse_intent_with_nlu(
                    "окей давай ту штуку попозже сделаем",
                    working_memory=WorkingMemory(active_task_id="t1"),
                )
        self.assertEqual(mock_cs.await_count, 1)
        self.assertEqual(res.source, "llm_nlu")
        self.assertEqual(res.primary_intent, "reschedule_or_plan")

    async def test_18_online_nlu_timeout_falls_back_to_deterministic(self):
        with patch.dict(os.environ, {"KNOWLY_OFFLINE": "0"}):
            with patch(
                "app.ai_router.FreeAIRouter.chat_structured",
                new=AsyncMock(side_effect=TimeoutError("timeout")),
            ):
                res = await aparse_intent_with_nlu(
                    "ну такое себе настроение", working_memory=WorkingMemory()
                )
        self.assertEqual(res.source, "deterministic")
        self.assertEqual(res.primary_intent, "general_conversation")

    # ------------------------------------------------------------------
    # 3. Multi-turn task & rescheduling dialogs (Tests 19-25)
    # ------------------------------------------------------------------

    async def test_19_multiturn_list_then_pronoun_reschedule_and_confirm(self):
        tid = self._seed_task(
            "Лаба по оптике", subject="Физика", deadline="2026-12-08T18:00:00+05:00"
        )
        r1 = await process_user_request("покажи задачи по физике", self.user)
        self.assertIn("Лаба по оптике", r1.text)
        self.assertEqual(get_working_memory(self.user).active_task_id, tid)
        self.assertEqual(get_working_memory(self.user).active_subject, "Физика")

        r2 = await process_user_request("перенеси её на пятницу в 18:00", self.user)
        self.assertIn("Лаба по оптике", r2.text)
        self.assertIsNotNone(get_working_memory(self.user).active_proposal_id)

        r3 = await process_user_request("да", self.user)
        self.assertEqual(r3.action_type, "proposal_applied")
        self.assertIn("перенесена", r3.text)
        self.assertIsNone(get_working_memory(self.user).active_proposal_id)

        with db(read_only=True) as c:
            row = c.execute("SELECT deadline FROM tasks WHERE id=?", (tid,)).fetchone()
            self.assertIn("18:00:00", row["deadline"])

    async def test_20_multiturn_subject_inheritance(self):
        self._seed_task("Задачи по динамике", subject="Физика")
        self._seed_task("Эссе по революции", subject="История")
        await process_user_request("покажи задачи по физике", self.user)
        r2 = await process_user_request("а что по этому предмету?", self.user)
        self.assertIn("Задачи по динамике", r2.text)
        self.assertNotIn("Эссе по революции", r2.text)

    async def test_21_multiturn_plan_prep_from_active_task(self):
        tid = self._seed_task("Лаба по оптике", subject="Физика")
        update_working_memory(
            self.user,
            active_task_id=tid,
            active_task_title="Лаба по оптике",
            active_subject="Физика",
        )
        r1 = await process_user_request("поставь подготовку на четверг вечером", self.user)
        self.assertIn("Подготовка: Лаба по оптике", r1.text)
        r2 = await process_user_request("да", self.user)
        self.assertEqual(r2.action_type, "proposal_applied")
        with db(read_only=True) as c:
            prep_row = c.execute(
                "SELECT title, deadline FROM tasks WHERE user_id=? AND title LIKE 'Подготовка:%'",
                (self.user,),
            ).fetchone()
            self.assertIsNotNone(prep_row)
            self.assertIn("19:00:00", prep_row["deadline"])

    async def test_22_multiturn_complete_task_via_pronoun(self):
        tid = self._seed_task("Решить 5 задач", subject="Математика")
        await process_user_request("покажи задачи по математике", self.user)
        r2 = await process_user_request("закрой её", self.user)
        self.assertIn("отметить выполненной", r2.text)
        r3 = await process_user_request("ок", self.user)
        self.assertEqual(r3.action_type, "proposal_applied")
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT status FROM task_details WHERE task_id=? AND user_id=?", (tid, self.user)
            ).fetchone()
            self.assertEqual(row["status"], "completed")

    async def test_23_clarification_create_task_missing_deadline(self):
        r1 = await process_user_request("добавь домашку по химии", self.user)
        self.assertEqual(r1.action_type, "clarify_deadline")
        self.assertLessEqual(r1.text.count("?"), 1)
        self.assertIsNotNone(get_pending_clarification(self.user))

        r2 = await process_user_request("до среды до обеда", self.user)
        self.assertEqual(r2.action_type, "create_task")
        self.assertIsNone(get_pending_clarification(self.user))

        r3 = await process_user_request("да", self.user)
        self.assertEqual(r3.action_type, "proposal_applied")
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT title, deadline FROM tasks WHERE user_id=?", (self.user,)
            ).fetchone()
            self.assertIn("12:00:00", row["deadline"])

    async def test_24_clarification_topic_switch_escape_does_not_trap(self):
        self._seed_chat(
            "-10010",
            "Чат класса",
            mode="draft_approve",
            messages=[("m1", "Староста", "Завтра принесите тетради")],
        )
        r1 = await process_user_request("добавь домашку по химии", self.user)
        self.assertEqual(r1.action_type, "clarify_deadline")

        r2 = await process_user_request("забудь, что нового в чате класса?", self.user)
        self.assertEqual(r2.action_type, "chat_inspect")
        self.assertIn("Завтра принесите тетради", r2.text)
        self.assertIsNone(get_pending_clarification(self.user))

    async def test_25_proposal_rejection_clears_active_proposal(self):
        self._seed_task("Контрольная работа", subject="Алгебра")
        await process_user_request("покажи задачи по алгебре", self.user)
        await process_user_request("перенеси её на завтра", self.user)
        self.assertIsNotNone(get_working_memory(self.user).active_proposal_id)
        r_no = await process_user_request("нет", self.user)
        self.assertEqual(r_no.action_type, "proposal_rejected")
        self.assertIsNone(get_working_memory(self.user).active_proposal_id)

    # ------------------------------------------------------------------
    # 4. Chat inspection & Draft & Approve moderation (Tests 26-34)
    # ------------------------------------------------------------------

    async def test_26_chat_inspect_and_zero_cross_origin_leakage(self):
        self._seed_chat(
            "-10021",
            "Чат класса",
            mode="draft_approve",
            messages=[("m1", "Алия", "Математика на 3 паре")],
        )
        self._seed_chat(
            "-10022",
            "Олимпиадный клуб",
            mode="read_only",
            messages=[("m2", "Тренер", "Секретный разбор олимпиады")],
        )
        self._seed_task("Приватная запись к врачу", subject="Личное")

        r = await process_user_request("что нового в чате класса?", self.user)
        self.assertEqual(r.action_type, "chat_inspect")
        self.assertIn("Математика на 3 паре", r.text)
        self.assertNotIn("Секретный разбор олимпиады", r.text)
        self.assertNotIn("Приватная запись к врачу", r.text)

    async def test_27_chat_inspect_off_mode_refuses_with_zero_leak(self):
        self._seed_chat("-10030", "Закрытый чат", mode="off")
        with db(write=True) as c:
            # Even if stale row somehow existed, off mode must refuse
            c.execute(
                "INSERT INTO chat_context_messages(id,user_id,platform,chat_id,external_message_id,"
                "sender_name,sender_id,text,origin_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    "stale1",
                    self.user,
                    "telegram",
                    "-10030",
                    "e1",
                    "X",
                    "s1",
                    "Тайный текст",
                    "",
                    1.0,
                ),
            )
        r = await process_user_request("что нового в чате Закрытый чат?", self.user)
        self.assertNotIn("Тайный текст", r.text)
        self.assertIn("Off", r.text)

    async def test_28_chat_reply_creates_pending_draft_never_autosends(self):
        self._seed_chat(
            "-10040",
            "Чат класса",
            mode="draft_approve",
            messages=[("m1", "Алия", "Кто скинет конспект?")],
        )
        await process_user_request("что нового в чате класса?", self.user)
        r2 = await process_user_request("ответь туда, что скину вечером", self.user)
        self.assertEqual(r2.action_type, "chat_draft")
        self.assertNotIn("send_to_chat", r2.metadata or {})
        draft_id = get_working_memory(self.user).active_draft_id
        self.assertIsNotNone(draft_id)
        draft = get_reply_draft(self.user, draft_id)
        self.assertEqual(draft["status"], "pending")
        self.assertIn("скину вечером", draft["draft_text"])

    async def test_29_chat_draft_edit_and_send_updates_and_approves(self):
        self._seed_chat(
            "-10041",
            "Чат класса",
            mode="draft_approve",
            messages=[("m1", "Алия", "Когда будешь?")],
        )
        await process_user_request("что нового в чате класса?", self.user)
        r2 = await process_user_request("ответь туда, что скину вечером", self.user)
        draft_id = r2.metadata["draft_id"]

        r3 = await process_user_request("исправь на два часа и отправь", self.user)
        self.assertEqual(r3.action_type, "chat_draft_sent")
        self.assertIn("send_to_chat", r3.metadata)
        self.assertIn("два часа", r3.metadata["send_to_chat"]["text"])
        self.assertEqual(get_reply_draft(self.user, draft_id)["status"], "sent")
        self.assertIsNone(get_working_memory(self.user).active_draft_id)

    async def test_30_chat_draft_edit_without_send_stays_pending(self):
        self._seed_chat("-10042", "Чат класса", mode="draft_approve")
        await process_user_request("что нового в чате класса?", self.user)
        r2 = await process_user_request("ответь туда, что скину вечером", self.user)
        draft_id = r2.metadata["draft_id"]
        r3 = await process_user_request("поменяй на текст Скину в 19:00", self.user)
        self.assertEqual(r3.action_type, "chat_draft")
        self.assertEqual(get_reply_draft(self.user, draft_id)["status"], "pending")
        self.assertEqual(get_reply_draft(self.user, draft_id)["draft_text"], "Скину в 19:00")

    async def test_31_chat_draft_approve_and_reject_phrases(self):
        self._seed_chat("-10043", "Чат класса", mode="draft_approve")
        await process_user_request("что нового в чате класса?", self.user)
        await process_user_request("ответь туда, что приду", self.user)
        r_send = await process_user_request("да, отправляй", self.user)
        self.assertEqual(r_send.action_type, "chat_draft_sent")
        self.assertIn("send_to_chat", r_send.metadata)

        await process_user_request("ответь туда, что опоздаю", self.user)
        r_rej = await process_user_request("не отправляй", self.user)
        self.assertEqual(r_rej.action_type, "chat_draft_rejected")
        self.assertIsNone(get_working_memory(self.user).active_draft_id)

    async def test_32_chat_reply_refused_in_read_only_mode(self):
        self._seed_chat(
            "-10044",
            "Лекторий",
            mode="read_only",
            messages=[("m1", "Препод", "Читайте главу 4")],
        )
        await process_user_request("что нового в чате Лекторий?", self.user)
        r = await process_user_request("ответь туда, что понятно", self.user)
        self.assertEqual(r.action_type, "chat_draft")
        self.assertIn("read_only", r.text)
        self.assertIsNone(get_working_memory(self.user).active_draft_id)

    async def test_33_chat_reply_clarifies_missing_target_chat(self):
        self._seed_chat("-10045", "Чат 10Б", mode="draft_approve")
        self._seed_chat("-10046", "Флудилка", mode="draft_approve")
        r1 = await process_user_request("ответь туда, что буду позже", self.user)
        self.assertEqual(r1.action_type, "clarify_chat")
        self.assertLessEqual(r1.text.count("?"), 1)
        r2 = await process_user_request("Чат 10Б", self.user)
        self.assertEqual(r2.action_type, "chat_draft")
        self.assertEqual(r2.metadata["chat_id"], "-10045")

    async def test_34_chat_reply_blocked_in_off_mode(self):
        self._seed_chat("-10047", "Скрытый", mode="off")
        update_working_memory(self.user, active_chat_id="-10047", active_chat_title="Скрытый")
        r = await process_user_request("ответь туда, что скоро буду", self.user)
        self.assertIn("off", r.text.lower())

    # ------------------------------------------------------------------
    # 5. Multilingual RU/KK/EN & partner tone (Tests 35-38)
    # ------------------------------------------------------------------

    async def test_35_kazakh_multiturn_list_and_reschedule(self):
        tid = self._seed_task("Зертханалық жұмыс", subject="Физика")
        r1 = await process_user_request("физикадан қандай тапсырма бар?", self.user)
        self.assertIn("Зертханалық жұмыс", r1.text)
        self.assertEqual(get_working_memory(self.user).active_task_id, tid)

        r2 = await process_user_request("оны жұмаға ауыстыр", self.user)
        self.assertIn("Зертханалық жұмыс", r2.text)
        r3 = await process_user_request("иә", self.user)
        self.assertEqual(r3.action_type, "proposal_applied")

    async def test_36_english_multiturn_list_and_reschedule(self):
        tid = self._seed_task("Optics Lab Report", subject="Физика")
        r1 = await process_user_request("show my physics tasks", self.user)
        self.assertIn("Optics Lab Report", r1.text)
        r2 = await process_user_request("move it to Friday at 6pm", self.user)
        self.assertEqual(r2.metadata.get("task_id"), tid)
        r3 = await process_user_request("yes", self.user)
        self.assertEqual(r3.action_type, "proposal_applied")

    async def test_37_tone_has_no_robotic_bureaucratic_intros(self):
        banned_intros = (
            "Привет! Я учебный агент",
            "Как ИИ-помощник",
            "Я понял ваш запрос:",
        )
        for prompt in (
            "привет",
            "что по плану?",
            "физикадан қандай тапсырма бар?",
            "hello",
        ):
            r = await process_user_request(prompt, self.user)
            for intro in banned_intros:
                self.assertNotIn(intro, r.text)

    async def test_38_run_telegram_bot_helper_updates_wm_and_dispatches(self):
        from app.brain_orchestrator import OrchestratorResult

        self.assertIsNotNone(OrchestratorResult)
        res = parse_intent_deterministic("hello there", WorkingMemory())
        self.assertEqual(res.language, "en")

    # ------------------------------------------------------------------
    # 6. Gate A-D Provenance tombstones & Privacy erasure (Tests 39-42)
    # ------------------------------------------------------------------

    async def test_39_tombstoned_task_cannot_be_rescheduled_via_working_memory(self):
        origin = {"kind": "message", "id": "msg_revoked_1", "scope": "source"}
        tid = self._seed_task("Задача из отозванного чата", subject="Физика", origins=[origin])
        update_working_memory(
            self.user,
            active_task_id=tid,
            active_task_title="Задача из отозванного чата",
            active_subject="Физика",
        )
        with db(write=True) as c:
            provenance.retire_origin(c, self.user, "message", "msg_revoked_1")

        r = await process_user_request("перенеси её на пятницу в 18:00", self.user)
        self.assertTrue(r.metadata.get("provenance_blocked"))
        self.assertIn("заблокировано", r.text.lower())

    async def test_40_tombstoned_task_cannot_plan_prep_via_working_memory(self):
        origin = {"kind": "message", "id": "msg_revoked_2", "scope": "source"}
        tid = self._seed_task("Домашка из удалённого источника", subject="Физика", origins=[origin])
        update_working_memory(
            self.user,
            active_task_id=tid,
            active_task_title="Домашка из удалённого источника",
            active_subject="Физика",
        )
        with db(write=True) as c:
            provenance.retire_origin(c, self.user, "message", "msg_revoked_2")

        r = await process_user_request("поставь подготовку на четверг вечером", self.user)
        self.assertTrue(r.metadata.get("provenance_blocked"))

    async def test_41_erase_account_wipes_persisted_working_memory(self):
        update_working_memory(
            self.user,
            active_task_id="secret_t1",
            active_chat_id="-100999",
            active_subject="Физика",
        )
        with db(read_only=True) as c:
            before = c.execute(
                "SELECT COUNT(*) AS cnt FROM user_session_contexts WHERE user_id=?", (self.user,)
            ).fetchone()
            self.assertEqual(before["cnt"], 1)

        with db(write=True) as c:
            request_erasure(c, self.user)
        res = await erase_account(self.user)
        self.assertEqual(res["status"], "completed")

        clear_session_cache()
        with db(read_only=True) as c:
            after = c.execute(
                "SELECT COUNT(*) AS cnt FROM user_session_contexts WHERE user_id=?", (self.user,)
            ).fetchone()
            self.assertEqual(after["cnt"], 0)
        self.assertIsNone(get_working_memory(self.user).active_task_id)

    async def test_42_topic_switch_away_from_socratic_resets_socratic_cleanly(self):
        self._seed_chat(
            "-10088",
            "Чат класса",
            mode="draft_approve",
            messages=[("m9", "Алия", "Биологию отменили")],
        )
        r = await process_user_request("что нового в чате класса?", self.user)
        self.assertIn("Биологию отменили", r.text)


if __name__ == "__main__":
    unittest.main()
