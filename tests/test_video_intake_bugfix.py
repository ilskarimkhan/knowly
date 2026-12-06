"""Regression tests for Telegram video-intake loop, Vibe-coding/Anthropic\\n3 bug, and HTML."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app import session_context
from app.video_agent import intake
from app.video_agent.schemas import CreativeBrief, IntakeSessionState


class VideoIntakeBugfixTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_env = {
            k: os.environ.get(k)
            for k in (
                "KNOWLY_OFFLINE",
                "KNOWLY_DB",
                "KNOWLY_STORAGE_DIR",
                "DATABASE_URL",
                "GEMINI_API_KEY",
                "GROQ_API_KEY",
            )
        }
        os.environ["KNOWLY_OFFLINE"] = "1"
        os.environ["KNOWLY_DB"] = str(Path(self._tmp.name) / "test_bugfix.db")
        os.environ["KNOWLY_STORAGE_DIR"] = str(Path(self._tmp.name) / "storage")
        os.environ.pop("DATABASE_URL", None)
        intake.reset_all_intake_sessions_for_tests()
        session_context.clear_session_cache()

    def tearDown(self) -> None:
        intake.reset_all_intake_sessions_for_tests()
        session_context.clear_session_cache()
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    async def test_vibecoding_anthropic_dialog_reproduction_no_loop_no_raw_markdown(self) -> None:
        sid = "bugfix_vibe_user"

        # Turn 1: Exact broken initial prompt
        t1 = await intake.process_intake_message(
            sid, "Сделай launch video про Vibe-coding в стиле Anthropic"
        )
        subj1 = f"{t1.brief.product_name} {t1.brief.topic_title}"
        self.assertIn("Vibe-coding", subj1)
        self.assertNotIn("Anthropic", t1.brief.product_name)
        self.assertNotEqual(t1.brief.product_name, "Vibe")
        self.assertEqual(t1.brief.visual_preset, "anthropic_editorial")
        self.assertEqual(t1.brief.subject_type, "concept_or_trend")
        self.assertNotIn("**", t1.reply_text)
        self.assertNotIn("процедурные SFX", t1.reply_text)
        # Style was already provided ("в стиле Anthropic"), so do not re-ask style on Turn 1
        self.assertNotIn("Формат и стиль оставляем", t1.reply_text)

        # Turn 2: Exact multiline numbered reply that previously caused "Anthropic\n3" + infinite loop
        t2 = await intake.process_intake_message(
            sid,
            "1. Вообщем про vibecoding по всему миру\n"
            "2.стиль Anthropic\n"
            "3.оставляем чистую музыку + процедурные SFX в бит",
        )
        self.assertEqual(t2.state, IntakeSessionState.AWAITING_PLAN_APPROVAL)
        self.assertIsNotNone(t2.plan)
        self.assertNotEqual(t2.brief.product_name, "Anthropic 3")
        self.assertNotIn("Anthropic", t2.brief.product_name)
        self.assertNotIn("\n", t2.brief.product_name)
        self.assertNotIn("\n", t2.brief.topic_title)
        self.assertIn("<b>", t2.reply_text)
        self.assertNotIn("**", t2.reply_text)
        self.assertEqual(t2.brief.audio_mode, "music_and_sfx_only")

        # Turn 3: Approval starts RENDERING
        t3 = await intake.process_intake_message(sid, "да, запускай")
        self.assertEqual(t3.state, IntakeSessionState.RENDERING)
        self.assertTrue(t3.should_render)

    async def test_impatience_and_clarification_round_cap_never_loop(self) -> None:
        sid = "bugfix_impatience_user"

        t1 = await intake.process_intake_message(
            sid, "Сделай launch video про Vibe-coding в стиле Anthropic"
        )
        self.assertEqual(t1.state, IntakeSessionState.NEEDS_CLARIFICATION)
        sess = intake.get_intake_session(sid)
        self.assertIsNotNone(sess)
        self.assertEqual(sess.clarification_rounds, 1)

        # Impatient reply ("я тебе говорю жее") MUST preserve Vibe-coding & advance to plan approval
        t2 = await intake.process_intake_message(sid, "я тебе говорю жее")
        self.assertEqual(t2.state, IntakeSessionState.AWAITING_PLAN_APPROVAL)
        self.assertIn("Vibe-coding", t2.brief.product_name)
        self.assertIsNotNone(t2.plan)
        self.assertGreaterEqual(len(t2.brief.key_features), 2)
        self.assertNotIn("**", t2.reply_text)

    async def test_max_one_clarification_round_even_with_vague_second_turn(self) -> None:
        sid = "bugfix_max1round"
        t1 = await intake.process_intake_message(sid, "Сделай launch ролик")
        self.assertEqual(t1.state, IntakeSessionState.NEEDS_CLARIFICATION)

        t2 = await intake.process_intake_message(sid, "про нейротехнологии будущего")
        self.assertEqual(t2.state, IntakeSessionState.AWAITING_PLAN_APPROVAL)
        self.assertIsNotNone(t2.plan)
        self.assertNotIn("**", t2.reply_text)

    async def test_html_escape_and_llm_guard_and_cancel(self) -> None:
        os.environ["KNOWLY_OFFLINE"] = "0"
        os.environ["GEMINI_API_KEY"] = "fake-key"
        bad_llm_brief = CreativeBrief(
            product_name="Anthropic\n3",
            topic_title="Anthropic",
            one_line_pitch="Разбор <script> & прочего",
            key_features=["Быстрый старт & тесты"],
        )
        sid = "bugfix_llm_guard"
        with patch(
            "app.ai_router.FreeAIRouter.chat_structured", new=AsyncMock(return_value=bad_llm_brief)
        ):
            t1 = await intake.process_intake_message(
                sid, "Сделай ролик для «R&D <Alpha>» в стиле Anthropic"
            )
            self.assertEqual(t1.brief.product_name, "R&D <Alpha>")
            self.assertIn("&lt;Alpha&gt;", t1.reply_text)
            self.assertIn("R&amp;D", t1.reply_text)
            self.assertNotIn("**", t1.reply_text)

        cancelled = await intake.process_intake_message(sid, "/cancel")
        self.assertEqual(cancelled.state, IntakeSessionState.DONE)
        self.assertIsNone(intake.get_intake_session(sid))

    async def test_telegram_cancel_command_and_html_passthrough(self) -> None:
        import run_telegram_bot as tg_bot

        await intake.process_intake_message("999888", "Сделай ролик про Vibe-coding")
        self.assertTrue(intake.has_active_intake_session("999888"))

        sent: list[dict] = []

        async def _fake_tg_post(client, method: str, **kwargs):
            sent.append({"method": method, **kwargs})
            return {"ok": True, "result": {"message_id": 1}}

        with patch.object(tg_bot, "tg_post", side_effect=_fake_tg_post):
            await tg_bot.handle_update(
                AsyncMock(),
                {
                    "update_id": 1,
                    "message": {
                        "chat": {"id": 999888},
                        "from": {"first_name": "Tester"},
                        "text": "/cancel",
                    },
                },
            )
            self.assertFalse(intake.has_active_intake_session("999888"))

            await tg_bot.send_smart_message(
                AsyncMock(),
                999888,
                "<b>Vibe-coding</b> &amp; тесты",
                already_html=True,
            )
            msg_payload = sent[-1]["json"]
            self.assertEqual(msg_payload["parse_mode"], "HTML")
            self.assertEqual(msg_payload["text"], "<b>Vibe-coding</b> &amp; тесты")

    async def test_telegram_active_intake_attachment_and_live_approve_and_edit_scenes_callback(
        self,
    ) -> None:
        from types import SimpleNamespace

        import run_telegram_bot as tg_bot

        uid = "888777"
        await intake.process_intake_message(uid, "Сделай launch video про Knowly Studio")
        self.assertTrue(intake.has_active_intake_session(uid))

        with tempfile.TemporaryDirectory() as tmp_d:
            img_path = Path(tmp_d) / "logo.png"
            img_path.write_bytes(b"\x89PNG\r\n\x1a\n")
            sent: list[dict] = []

            async def _fake_tg_post(client, method: str, **kwargs):
                sent.append({"method": method, **kwargs})
                if method == "sendMessage":
                    return {"ok": True, "result": {"message_id": 77}}
                return {"ok": True}

            async def _fake_ingest(client, msg, user_id, update_id):
                session_context.record_uploaded_file(
                    user_id,
                    filename="logo.png",
                    path=str(img_path),
                    ext="png",
                )
                return "logo.png", ""

            async def _fake_process(text: str, user_id: str, on_status=None, **_kw):
                if on_status:
                    await on_status("🎬 Stage 1 · Режиссёр проектирует сценарий...")
                return SimpleNamespace(
                    text="🎬 <b>Готово!</b>",
                    file_bytes=b"MP4_BYTES",
                    filename="Knowly.mp4",
                    reply_markup={
                        "inline_keyboard": [
                            [{"text": "✏️ Править сцену", "callback_data": "video_edit_scenes"}]
                        ]
                    },
                    metadata={
                        "parse_mode": "HTML",
                        "width": 1080,
                        "height": 1920,
                        "duration_sec": 24.0,
                    },
                )

            with (
                patch.object(tg_bot, "tg_post", side_effect=_fake_tg_post),
                patch.object(tg_bot, "_ingest_telegram_file", side_effect=_fake_ingest),
                patch.object(tg_bot, "send_smart_video", new=AsyncMock()) as mock_send_vid,
                patch.object(tg_bot, "process_user_request", side_effect=_fake_process),
            ):
                # 1. Upload logo photo without caption during active video intake
                await tg_bot.handle_update(
                    AsyncMock(),
                    {
                        "update_id": 10,
                        "message": {
                            "chat": {"id": 888777},
                            "from": {"first_name": "Creator"},
                            "photo": [{"file_id": "f1", "file_size": 100}],
                        },
                    },
                )
                sess = intake.get_intake_session(uid)
                self.assertIn(str(img_path), sess.brief.attachments)
                self.assertTrue(any("video_intake_approve" in str(m) for m in sent))

                # 2. Press video_intake_approve -> sends live status, edits it, deletes it, sends video
                await tg_bot.handle_update(
                    AsyncMock(),
                    {
                        "update_id": 11,
                        "callback_query": {
                            "id": "cb_approve",
                            "from": {"id": 888777},
                            "message": {"chat": {"id": 888777}},
                            "data": "video_intake_approve",
                        },
                    },
                )
                methods = [m["method"] for m in sent]
                self.assertIn("editMessageText", methods)
                self.assertIn("deleteMessage", methods)
                mock_send_vid.assert_awaited_once()

                # 3. Press video_edit_scenes -> sends HTML scenes list
                intake.save_last_rendered_video(
                    uid,
                    manifest_path=str(Path(tmp_d) / "m.json"),
                    product_name="Knowly Studio",
                    aspect_ratio="9:16",
                    scenes=[
                        {
                            "index": 1,
                            "headline": "Учись быстрее",
                            "subline": "",
                            "primitive": "ZDepthSlamIn",
                        }
                    ],
                )
                await tg_bot.handle_update(
                    AsyncMock(),
                    {
                        "update_id": 12,
                        "callback_query": {
                            "id": "cb_edit",
                            "from": {"id": 888777},
                            "message": {"chat": {"id": 888777}},
                            "data": "video_edit_scenes",
                        },
                    },
                )
                last_msg = [m for m in sent if m["method"] == "sendMessage"][-1]["json"]
                self.assertIn("Редактор сцен", last_msg["text"])
                self.assertIn("Учись быстрее", last_msg["text"])


if __name__ == "__main__":
    unittest.main()
