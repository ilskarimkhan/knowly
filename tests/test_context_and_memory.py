"""Tests for multi-turn conversation memory, persistent user facts, uploaded files, and clarification flow."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.agentic_engine import ToolResult
from app.brain_orchestrator import process_user_request
from app.session_context import (
    clear_session_cache,
    get_pending_clarification,
    get_recent_uploaded_files,
    get_session_summary_for_llm,
    get_user_session,
    list_user_memory_facts,
    record_conversation_turn,
    record_uploaded_file,
    save_user_memory_fact,
)
from tests.test_calendar import CalendarFixture


class TestContextAndMemory(CalendarFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.offline_env = patch.dict(os.environ, {"KNOWLY_OFFLINE": "1"})
        self.offline_env.start()
        clear_session_cache()

    async def asyncTearDown(self):
        clear_session_cache()
        self.offline_env.stop()
        await super().asyncTearDown()

    def test_turns_and_memory_facts_persist_across_cache_clear(self):
        for i in range(10):
            record_conversation_turn(
                self.user,
                "user" if i % 2 == 0 else "assistant",
                f"Сообщение {i}: разбор термодинамики",
                topic="Термодинамика",
                action_type="chat",
            )
        save_user_memory_fact(self.user, "grade", "10", category="profile")
        save_user_memory_fact(self.user, "exam_track", "ЕНТ", category="profile")
        save_user_memory_fact(
            self.user, "explicit:style", "Люблю краткие схемы", category="explicit"
        )

        clear_session_cache()

        sess = get_user_session(self.user)
        self.assertEqual(len(sess.recent_turns), 10)
        self.assertEqual(sess.user_profile.grade, 10)
        self.assertEqual(sess.user_profile.exam_track, "ЕНТ")
        self.assertIn("Люблю краткие схемы", sess.user_profile.facts)

        facts = list_user_memory_facts(self.user)
        fact_keys = {f["fact_key"] for f in facts}
        self.assertIn("grade", fact_keys)
        self.assertIn("exam_track", fact_keys)
        self.assertIn("explicit:style", fact_keys)

        summary = get_session_summary_for_llm(self.user)
        self.assertIn("класс=10", summary)
        self.assertIn("цель=ЕНТ", summary)
        self.assertIn("Сообщение 9: разбор термодинамики", summary)

    def test_multi_user_memory_isolation(self):
        save_user_memory_fact(self.user, "grade", "11", category="profile")
        record_conversation_turn(
            self.user, "user", "Секретный вопрос про молекулы", topic="Молекулы"
        )
        record_uploaded_file(
            self.user,
            filename="private_notes.pdf",
            ext="pdf",
            preview_text="Личный конспект по органической химии.",
        )

        self.assertEqual(list_user_memory_facts(self.other), [])
        self.assertEqual(get_user_session(self.other).recent_turns, [])
        self.assertEqual(get_recent_uploaded_files(self.other), [])
        self.assertEqual(get_session_summary_for_llm(self.other), "")

    async def test_explicit_memory_commands_save_recall_and_clear(self):
        res_save = await process_user_request(
            "Запомни, что я в 10 классе и готовлюсь к ЕНТ",
            user_id=self.user,
        )
        self.assertEqual(res_save.action_type, "memory_save")
        self.assertIn("10", res_save.text)
        self.assertIn("ЕНТ", res_save.text)

        res_info = await process_user_request("Что ты обо мне помнишь?", user_id=self.user)
        self.assertEqual(res_info.action_type, "memory_info")
        self.assertIn("10 класс", res_info.text)
        self.assertIn("ЕНТ", res_info.text)

        res_clear = await process_user_request("Очисти контекст", user_id=self.user)
        self.assertEqual(res_clear.action_type, "memory_clear")
        self.assertEqual(get_user_session(self.user).recent_turns, [])
        # Volatile dialog reset preserves long-term facts
        self.assertEqual(get_user_session(self.user).user_profile.grade, 10)

        res_wipe = await process_user_request("Очисти память полностью", user_id=self.user)
        self.assertEqual(res_wipe.action_type, "memory_clear")
        self.assertEqual(list_user_memory_facts(self.user), [])
        self.assertIsNone(get_user_session(self.user).user_profile.grade)

    async def test_fast_chat_receives_history_messages_and_profile(self):
        captured_calls: list[dict] = []

        async def _fake_chat(self_router, prompt, system_prompt="", **kwargs):
            captured_calls.append(
                {
                    "prompt": prompt,
                    "system_prompt": system_prompt,
                    "messages": kwargs.get("messages"),
                }
            )
            return f"Ответ на: {prompt}"

        with patch("app.ai_router.FreeAIRouter.chat_or_code", new=_fake_chat):
            save_user_memory_fact(self.user, "grade", "10", category="profile")
            r1 = await process_user_request("Объясни второй закон Ньютона", user_id=self.user)
            self.assertEqual(r1.action_type, "chat")
            r2 = await process_user_request("Приведи простой пример для него", user_id=self.user)
            self.assertEqual(r2.action_type, "chat")

        self.assertEqual(len(captured_calls), 2)
        second_msgs = captured_calls[1]["messages"] or []
        combined = " ".join(m.get("content", "") for m in second_msgs)
        self.assertIn("Объясни второй закон Ньютона", combined)
        self.assertIn("класс=10", captured_calls[1]["system_prompt"])

    async def test_anaphoric_study_artifact_resolves_topic_and_forwards_context(self):
        captured_args: dict = {}

        async def _fake_exec(self_tool, arguments, user_id="", on_status=None):
            captured_args.update(arguments)
            return ToolResult(
                name="generate_study_artifact",
                output="Готово!",
                file_bytes=b"%PDF-1.4\n",
                filename="Uchebnik_zakon_oma.pdf",
                metadata={
                    "format": "pdf",
                    "title": arguments.get("topic", ""),
                    "subject": "Физика",
                },
            )

        save_user_memory_fact(self.user, "grade", "10", category="profile")
        with patch(
            "app.ai_router.FreeAIRouter.chat_or_code", new=AsyncMock(return_value="I = U / R")
        ):
            await process_user_request("Объясни закон Ома для участка цепи", user_id=self.user)

        with patch("app.agentic_engine.GenerateStudyArtifactTool.execute", new=_fake_exec):
            res = await process_user_request("Сделай конспект по этому", user_id=self.user)

        self.assertEqual(res.action_type, "study_artifact")
        self.assertIn("закон ома", captured_args["topic"].lower())
        self.assertEqual(captured_args.get("grade"), 10)
        self.assertIn("10 класс", captured_args.get("teacher_context", ""))

    async def test_underspecified_artifact_triggers_clarification_then_executes(self):
        captured_args: dict = {}

        async def _fake_exec(self_tool, arguments, user_id="", on_status=None):
            captured_args.update(arguments)
            return ToolResult(
                name="generate_study_artifact",
                output="Конспект готов!",
                file_bytes=b"%PDF-1.4\n",
                filename="Uchebnik_termodinamika.pdf",
                metadata={
                    "format": arguments.get("format", "pdf"),
                    "title": arguments.get("topic", ""),
                },
            )

        res1 = await process_user_request("Сделай конспект", user_id=self.user)
        self.assertEqual(res1.action_type, "clarify_topic")
        self.assertIsNotNone(res1.reply_markup)
        self.assertIsNotNone(get_pending_clarification(self.user))

        with patch("app.agentic_engine.GenerateStudyArtifactTool.execute", new=_fake_exec):
            res2 = await process_user_request("Термодинамика 10 класс", user_id=self.user)

        self.assertEqual(res2.action_type, "study_artifact")
        self.assertEqual(captured_args.get("format"), "pdf")
        self.assertIn("термодинамика", captured_args.get("topic", "").lower())
        self.assertIsNone(get_pending_clarification(self.user))

        # Test explicit cancellation of clarification on fresh context (self.other)
        res3 = await process_user_request("Сделай презентацию", user_id=self.other)
        self.assertEqual(res3.action_type, "clarify_topic")
        res4 = await process_user_request("Отмена", user_id=self.other)
        self.assertEqual(res4.action_type, "clarify_cancelled")
        self.assertIsNone(get_pending_clarification(self.other))

    async def test_uploaded_file_flows_to_artifact_and_telegram_ingest(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            note_path = Path(tmpdir) / "Atmosphere_10.txt"
            note_path.write_text(
                "Тропосфера — нижний слой атмосферы Земли, температура убывает на 6.5°C на 1 км.",
                encoding="utf-8",
            )
            record_uploaded_file(
                self.user,
                filename="Atmosphere_10.txt",
                path=str(note_path),
                ext="txt",
                preview_text="Тропосфера — нижний слой атмосферы Земли, температура убывает на 6.5°C на 1 км.",
            )

            captured_args: dict = {}

            async def _fake_exec(self_tool, arguments, user_id="", on_status=None):
                captured_args.update(arguments)
                return ToolResult(
                    name="generate_study_artifact",
                    output="Готово по файлу!",
                    file_bytes=b"%PDF-1.4\n",
                    filename="Uchebnik_Atmosphere_10.pdf",
                    metadata={"format": "pdf", "title": arguments.get("topic", "")},
                )

            with patch("app.agentic_engine.GenerateStudyArtifactTool.execute", new=_fake_exec):
                res = await process_user_request(
                    "Сделай конспект по этому файлу", user_id=self.user
                )

            self.assertEqual(res.action_type, "study_artifact")
            self.assertIn(str(note_path), captured_args.get("user_files") or [])
            self.assertIn("Тропосфера", captured_args.get("teacher_context", ""))
            self.assertIn("Atmosphere", captured_args.get("topic", ""))

            # Test Telegram document upload handler with mocked Telegram HTTP calls
            with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "test_bot_token"}):
                import run_telegram_bot

                sent_messages: list[dict] = []

                async def _fake_tg_post(client, method, **kwargs):
                    if method == "getFile":
                        return {"ok": True, "result": {"file_path": "documents/geo_note.txt"}}
                    return {"ok": True, "result": {}}

                async def _fake_send_msg(client, chat_id, text, reply_markup=None):
                    sent_messages.append({"text": text, "reply_markup": reply_markup})

                class _FakeResp:
                    content = "Атмосферное давление измеряется барометром.".encode("utf-8")

                    def raise_for_status(self):
                        return None

                fake_client = AsyncMock()
                fake_client.get = AsyncMock(return_value=_FakeResp())

                tg_uid = "99887766"
                try:
                    with (
                        patch.object(run_telegram_bot, "tg_post", new=_fake_tg_post),
                        patch.object(run_telegram_bot, "send_smart_message", new=_fake_send_msg),
                    ):
                        await run_telegram_bot.handle_update(
                            fake_client,
                            {
                                "update_id": 1001,
                                "message": {
                                    "chat": {"id": int(tg_uid)},
                                    "from": {"first_name": "Ильяс"},
                                    "document": {
                                        "file_id": "file_123",
                                        "file_name": "geo_note.txt",
                                        "file_size": 120,
                                    },
                                },
                            },
                        )

                    uploads = get_recent_uploaded_files(tg_uid)
                    self.assertEqual(len(uploads), 1)
                    self.assertEqual(uploads[0].filename, "geo_note.txt")
                    self.assertIn("барометр", uploads[0].preview_text)
                    self.assertTrue(os.path.exists(uploads[0].path))
                    self.assertTrue(sent_messages)
                    self.assertIsNotNone(sent_messages[-1]["reply_markup"])
                finally:
                    # Cleanup uploaded file created during test
                    for uf in get_recent_uploaded_files(tg_uid):
                        if uf.path and os.path.exists(uf.path):
                            try:
                                os.remove(uf.path)
                            except OSError:
                                pass
                    up_dir = Path("work") / "uploads" / tg_uid
                    if up_dir.exists():
                        try:
                            up_dir.rmdir()
                        except OSError:
                            pass

    async def test_stage4_chat_citations_quick_buttons_and_chunking(self):
        from app.brain_orchestrator import resolve_chat_quick_prompt
        from app.media_orchestrator import MediaWebSource

        fake_sources = [
            MediaWebSource(
                title="Тропосфера — Википедия (RU)",
                url="https://ru.wikipedia.org/wiki/%D0%A2%D1%80%D0%BE%D0%BF%D0%BE%D1%81%D1%84%D0%B5%D1%80%D0%B0",
                domain="ru.wikipedia.org",
                snippet="Тропосфера — нижний, наиболее изученный слой атмосферы.",
            )
        ]
        with (
            patch.dict(os.environ, {"KNOWLY_OFFLINE": "0"}),
            patch(
                "app.media_orchestrator.search_educational_web",
                new=AsyncMock(return_value=fake_sources),
            ),
            patch(
                "app.ai_router.FreeAIRouter.chat_or_code",
                new=AsyncMock(
                    return_value="**Тропосфера** — нижний слой атмосферы Земли, содержащий до 80% всей массы воздуха [1]."
                ),
            ),
        ):
            res_chat = await process_user_request(
                "Почему погода формируется в тропосфере?", user_id=self.user
            )

        self.assertEqual(res_chat.action_type, "chat")
        self.assertIn("🔗 **Источники:**", res_chat.text)
        self.assertIn("[Тропосфера — Википедия (RU)](https://ru.wikipedia.org/", res_chat.text)
        self.assertTrue(res_chat.metadata.get("sources"))
        self.assertIsNotNone(res_chat.reply_markup)
        cbs = [
            btn.get("callback_data", "")
            for row in res_chat.reply_markup.get("inline_keyboard", [])
            for btn in row
        ]
        self.assertIn("k:cq:pdf", cbs)
        self.assertIn("k:cq:pptx", cbs)
        self.assertIn("k:cq:quiz", cbs)

        # Resolve follow-up quick action from stored focus topic
        q_prompt, q_topic = resolve_chat_quick_prompt(self.user, "pptx")
        self.assertIsNotNone(q_prompt)
        self.assertIn("pptx", q_prompt)
        self.assertTrue(len(q_topic) > 3)

        # Trivial greeting should not spam study action buttons
        with patch(
            "app.ai_router.FreeAIRouter.chat_or_code",
            new=AsyncMock(return_value="Привет! Чем помочь с учёбой?"),
        ):
            res_hi = await process_user_request("Привет", user_id="fresh_greeting_u")
        self.assertEqual(res_hi.action_type, "chat")
        self.assertIsNone(res_hi.reply_markup)

        # Verify Telegram chunk splitting helper & k:cq:pptx callback handling
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "test_bot_token"}):
            import run_telegram_bot

            long_text = (
                ("Абзац учебного материала. " * 80) + "\n\n" + ("Второй большой блок. " * 80)
            )
            chunks = run_telegram_bot._split_telegram_chunks(long_text, limit=1200)
            self.assertGreaterEqual(len(chunks), 2)
            self.assertTrue(all(len(c) <= 1200 for c in chunks))

            dispatched: list[str] = []

            async def _fake_process(text, user_id="", **kwargs):
                from app.brain_orchestrator import OrchestratorResult

                dispatched.append(text)
                return OrchestratorResult(text="Готово!", action_type="chat")

            async def _fake_tg_post(client, method, **kwargs):
                return {"ok": True, "result": {}}

            async def _fake_send_msg(client, chat_id, text, reply_markup=None, already_html=False):
                return None

            with (
                patch.object(run_telegram_bot, "tg_post", new=_fake_tg_post),
                patch.object(run_telegram_bot, "send_smart_message", new=_fake_send_msg),
                patch.object(run_telegram_bot, "process_user_request", new=_fake_process),
            ):
                await run_telegram_bot.handle_update(
                    AsyncMock(),
                    {
                        "update_id": 2002,
                        "callback_query": {
                            "id": "cq_1",
                            "data": "k:cq:pptx",
                            "message": {"chat": {"id": int("99887711")}},
                        },
                    },
                )
            # No active topic for unseen user -> prompts cleanly without crashing
            self.assertEqual(dispatched, [])

            with (
                patch.object(run_telegram_bot, "tg_post", new=_fake_tg_post),
                patch.object(run_telegram_bot, "send_smart_message", new=_fake_send_msg),
                patch.object(run_telegram_bot, "process_user_request", new=_fake_process),
                patch(
                    "app.brain_orchestrator.resolve_chat_quick_prompt",
                    return_value=(
                        "Сделай презентацию по теме «Тропосфера» в формате pptx",
                        "Тропосфера",
                    ),
                ),
            ):
                await run_telegram_bot.handle_update(
                    AsyncMock(),
                    {
                        "update_id": 2003,
                        "callback_query": {
                            "id": "cq_2",
                            "data": "k:cq:pptx",
                            "message": {"chat": {"id": 99887711}},
                        },
                    },
                )
            self.assertEqual(len(dispatched), 1)
            self.assertIn("Тропосфера", dispatched[0])
