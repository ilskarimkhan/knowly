"""Phase 3 tests: Gemini Omni provider, agent tool, reflex routing, and Telegram video delivery."""

from __future__ import annotations

import math
import os
import struct
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import google.genai as genai
from PIL import Image

from app import (
    agentic_engine,
    artifact_store,
    brain_orchestrator,
    ffmpeg_engine,
    reflex_gate,
    session_context,
    video_ai_provider,
)


def _create_tiny_mp4_with_audio(root: Path) -> Path:
    img = root / "tiny.png"
    Image.new("RGB", (640, 360), (20, 40, 80)).save(img, format="PNG")
    vid = root / "tiny_vid.mp4"
    ffmpeg_engine.render_image_motion_clip(
        img, vid, duration_sec=1.0, width=640, height=360, fps=20, motion="static"
    )
    wav = root / "tiny_aud.wav"
    with wave.open(str(wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(44100)
        frames = bytearray()
        for i in range(44100):
            val = int(4000 * math.sin(2 * math.pi * 440 * (i / 44100)))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))
    muxed = root / "tiny_muxed.mp4"
    ffmpeg_engine.mux_video_audio_subtitles(vid, wav, muxed, preset="ultrafast")
    return muxed


class GeminiOmniProviderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._orig_env = {
            "KNOWLY_OFFLINE": os.environ.get("KNOWLY_OFFLINE"),
            "KNOWLY_ENABLE_OMNI_VIDEO": os.environ.get("KNOWLY_ENABLE_OMNI_VIDEO"),
            "GEMINI_API_KEY": os.environ.get("GEMINI_API_KEY"),
        }

    def tearDown(self) -> None:
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_availability_sanitization_and_param_resolution(self) -> None:
        os.environ["GEMINI_API_KEY"] = "AIzaSyTestSecretKey9876543210ABC"
        os.environ["KNOWLY_OFFLINE"] = "1"
        self.assertFalse(video_ai_provider.is_omni_video_available())

        os.environ["KNOWLY_OFFLINE"] = "0"
        os.environ["KNOWLY_ENABLE_OMNI_VIDEO"] = "0"
        self.assertFalse(video_ai_provider.is_omni_video_available())

        os.environ["KNOWLY_ENABLE_OMNI_VIDEO"] = "1"
        self.assertTrue(video_ai_provider.is_omni_video_available())

        os.environ.pop("GEMINI_API_KEY", None)
        self.assertFalse(video_ai_provider.is_omni_video_available())

        os.environ["GEMINI_API_KEY"] = "AIzaSyTestSecretKey9876543210ABC"
        sanitized = video_ai_provider.sanitize_omni_error(
            "Error using AIzaSyTestSecretKey9876543210ABC and Bearer tok_xyz?key=secret123"
        )
        self.assertNotIn("AIzaSyTestSecretKey9876543210ABC", sanitized)
        self.assertNotIn("tok_xyz", sanitized)
        self.assertNotIn("secret123", sanitized)
        self.assertIn("[REDACTED_KEY]", sanitized)

        self.assertEqual(
            video_ai_provider._resolve_omni_params(1.2, 1280, 720), (3, "16:9", "720p")
        )
        self.assertEqual(
            video_ai_provider._resolve_omni_params(25.0, 1080, 1920), (15, "9:16", "1080p")
        )

    async def test_mocked_omni_client_generates_strips_audio_and_tracks_interaction_id(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            sample_mp4 = _create_tiny_mp4_with_audio(root)
            sample_bytes = sample_mp4.read_bytes()

            os.environ["KNOWLY_OFFLINE"] = "0"
            os.environ["KNOWLY_ENABLE_OMNI_VIDEO"] = "1"
            os.environ["GEMINI_API_KEY"] = "AIzaSyTestSecretKey9876543210ABC"

            mock_client = MagicMock()
            mock_client.interactions.create.return_value = SimpleNamespace(
                id="int_omni_123",
                output_video=SimpleNamespace(
                    uri="https://generativelanguage.googleapis.com/files/v123"
                ),
            )
            mock_client.files.download.return_value = sample_bytes

            interaction_ids: dict[str, str] = {}
            fake_scene = SimpleNamespace(
                scene_id="s_omni",
                title="Solar energy glow",
                visual_prompt="Cinematic sunlit green leaf cross section with glowing energy particles",
            )

            with patch.object(genai, "Client", return_value=mock_client):
                renderer_cb = video_ai_provider.create_omni_video_renderer(interaction_ids)
                clip_path = await renderer_cb(
                    scene=fake_scene,
                    duration_sec=5.0,
                    width=1280,
                    height=720,
                    fps=24,
                    work_dir=root / "work",
                )

            self.assertIsNotNone(clip_path)
            self.assertTrue(clip_path.is_file())
            self.assertEqual(interaction_ids.get("s_omni"), "int_omni_123")
            create_kwargs = mock_client.interactions.create.call_args.kwargs
            self.assertEqual(create_kwargs["model"], "gemini-omni-1.2-flash")
            self.assertEqual(create_kwargs["response_format"]["aspect_ratio"], "16:9")

            probe = ffmpeg_engine.probe_media(clip_path)
            self.assertTrue(probe.has_video)
            self.assertFalse(probe.has_audio)


class VideoRoutingDisambiguationTests(unittest.TestCase):
    def test_video_generation_vs_youtube_search_and_study_artifact(self) -> None:
        r_edu = reflex_gate.extract_deterministic_intent("Сделай обучающее видео про фотосинтез")
        self.assertEqual(r_edu.intent, reflex_gate.IntentType.GENERATE_VIDEO)
        self.assertEqual(r_edu.attributes["style"], "educational")
        self.assertEqual(r_edu.attributes["aspect_ratio"], "16:9")

        r_reels = reflex_gate.extract_deterministic_intent(
            "Создай рекламный ролик для Reels про курс Python"
        )
        self.assertEqual(r_reels.intent, reflex_gate.IntentType.GENERATE_VIDEO)
        self.assertEqual(r_reels.attributes["style"], "ad")
        self.assertEqual(r_reels.attributes["aspect_ratio"], "9:16")

        r_launch = reflex_gate.extract_deterministic_intent("Сделай launch video для Knowly 2.0")
        self.assertEqual(r_launch.intent, reflex_gate.IntentType.GENERATE_VIDEO)
        self.assertEqual(r_launch.attributes["style"], "launch_video")

        r_motion = reflex_gate.extract_deterministic_intent(
            "Создай анимационное видео про ряды Фурье"
        )
        self.assertEqual(r_motion.intent, reflex_gate.IntentType.GENERATE_VIDEO)
        self.assertEqual(r_motion.attributes["style"], "motion_graphics")

        r_yt = reflex_gate.extract_deterministic_intent("Найди видеоурок про фотосинтез на YouTube")
        self.assertEqual(r_yt.intent, reflex_gate.IntentType.MEDIA_VIDEO)

        r_note = reflex_gate.extract_deterministic_intent(
            "Сделай конспект по этому видео https://youtu.be/dQw4w9WgXcQ"
        )
        self.assertNotEqual(r_note.intent, reflex_gate.IntentType.GENERATE_VIDEO)
        self.assertIn(
            r_note.intent,
            (reflex_gate.IntentType.STUDY_ARTIFACT, reflex_gate.IntentType.COMPLEX_AGENTIC),
        )

    def test_video_prompt_with_descriptive_slides_notes_or_colors_still_routes_to_video(
        self,
    ) -> None:
        r_launch_full = reflex_gate.extract_deterministic_intent(
            "Сделай launch video про запуск Knowly AI 2.0: единый учебный агент, "
            "который создаёт конспекты, слайды, графики и обучающие видео за пару минут. "
            "Стиль — динамичный и современный, 16:9."
        )
        self.assertEqual(r_launch_full.intent, reflex_gate.IntentType.GENERATE_VIDEO)
        self.assertEqual(r_launch_full.attributes["style"], "launch_video")
        self.assertEqual(r_launch_full.attributes["aspect_ratio"], "16:9")

        r_styled = reflex_gate.extract_deterministic_intent(
            "Создай лаунч-видео для YouTube: сервис превращает PDF и презентации в понятные "
            "материалы, в синих тонах на чёрном фоне, включи субтитры и фоновую музыку."
        )
        self.assertEqual(r_styled.intent, reflex_gate.IntentType.GENERATE_VIDEO)
        self.assertEqual(r_styled.attributes["style"], "launch_video")
        self.assertEqual(r_styled.attributes["aspect_ratio"], "16:9")

        r_ru_launch = reflex_gate.extract_deterministic_intent(
            "Сделай продукт лаунч видео для нового курса по ИИ"
        )
        self.assertEqual(r_ru_launch.intent, reflex_gate.IntentType.GENERATE_VIDEO)
        self.assertEqual(r_ru_launch.attributes["style"], "launch_video")

        r_pres_from_vid = reflex_gate.extract_deterministic_intent(
            "Сделай презентацию по этому видео"
        )
        self.assertEqual(r_pres_from_vid.intent, reflex_gate.IntentType.STUDY_ARTIFACT)
        self.assertEqual(r_pres_from_vid.attributes["format"], "pptx")

        r_note_about_vid = reflex_gate.extract_deterministic_intent(
            "Сделай конспект про создание launch video"
        )
        self.assertEqual(r_note_about_vid.intent, reflex_gate.IntentType.STUDY_ARTIFACT)
        self.assertEqual(r_note_about_vid.attributes["format"], "pdf")

        r_edit_scene = reflex_gate.extract_deterministic_intent("Переделай 2-ю сцену видео")
        self.assertEqual(r_edit_scene.intent, reflex_gate.IntentType.EDIT_ARTIFACT)

        r_edit_subs = reflex_gate.extract_deterministic_intent("Убери субтитры в видео")
        self.assertEqual(r_edit_subs.intent, reflex_gate.IntentType.EDIT_ARTIFACT)

        r_multi = reflex_gate.extract_deterministic_intent(
            "Сделай видео про фотосинтез и добавь в календарь на завтра в 18:00"
        )
        self.assertEqual(r_multi.intent, reflex_gate.IntentType.COMPLEX_AGENTIC)


class BrainOrchestratorAndToolE2ETests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_env = {
            "KNOWLY_DB": os.environ.get("KNOWLY_DB"),
            "KNOWLY_ARTIFACTS_DIR": os.environ.get("KNOWLY_ARTIFACTS_DIR"),
            "KNOWLY_OFFLINE": os.environ.get("KNOWLY_OFFLINE"),
            "KNOWLY_DISABLE_PLAYWRIGHT_VIDEO": os.environ.get("KNOWLY_DISABLE_PLAYWRIGHT_VIDEO"),
        }
        os.environ["KNOWLY_DB"] = str(Path(self._tmp.name) / "knowly_p3.db")
        os.environ["KNOWLY_ARTIFACTS_DIR"] = str(Path(self._tmp.name) / "artifacts")
        os.environ["KNOWLY_OFFLINE"] = "1"
        os.environ["KNOWLY_DISABLE_PLAYWRIGHT_VIDEO"] = "1"
        session_context.clear_session_cache()

    def tearDown(self) -> None:
        session_context.clear_session_cache()
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    async def test_orchestrator_end_to_end_and_clarification_flow(self) -> None:
        engine = agentic_engine.get_default_engine()
        self.assertIn("generate_video", engine._tools)

        statuses: list[str] = []

        async def _collect_status(msg: str) -> None:
            statuses.append(msg)

        res = await brain_orchestrator.process_user_request(
            text="Сделай короткое обучающее видео про круговорот воды в природе",
            user_id="p3_user",
            on_status=_collect_status,
        )
        self.assertEqual(res.action_type, "generate_video")
        self.assertEqual(res.format, "mp4")
        self.assertTrue(res.filename.endswith(".mp4"))
        self.assertIsNotNone(res.file_bytes)
        self.assertGreater(len(res.file_bytes), 5000)
        self.assertTrue(res.metadata["qa_report"]["passed"])
        self.assertGreaterEqual(len(statuses), 3)

        stored = artifact_store.get_artifact(res.metadata["artifact_id"], user_id="p3_user")
        self.assertIsNotNone(stored)
        self.assertEqual(stored.artifact_type, "video")

        # Underspecified request asks clarification, then resumes on topic reply
        clarify = await brain_orchestrator.process_user_request(
            text="Сделай видео",
            user_id="p3_clarify_user",
        )
        self.assertEqual(clarify.action_type, "clarify_topic")
        resumed = await brain_orchestrator.process_user_request(
            text="Фотосинтез",
            user_id="p3_clarify_user",
        )
        self.assertEqual(resumed.action_type, "generate_video")
        self.assertEqual(resumed.format, "mp4")


class TelegramVideoDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_send_smart_video_and_handle_update_dispatch(self) -> None:
        import run_telegram_bot as tg_bot

        calls: list[tuple[str, dict]] = []

        async def _fake_tg_post(client, method: str, **kwargs):
            calls.append((method, kwargs))
            if method == "sendMessage":
                return {"ok": True, "result": {"message_id": 101}}
            return {"ok": True, "result": {}}

        fake_client = AsyncMock()
        with patch.object(tg_bot, "tg_post", side_effect=_fake_tg_post):
            await tg_bot.send_smart_video(
                fake_client,
                12345,
                b"fake-mp4-bytes",
                filename="demo.mp4",
                caption="**Видео готово**",
                width=1280,
                height=720,
                duration=12,
            )

        video_calls = [(m, kw) for m, kw in calls if m == "sendVideo"]
        self.assertEqual(len(video_calls), 1)
        data = video_calls[0][1]["data"]
        self.assertEqual(data["supports_streaming"], "true")
        self.assertEqual(data["width"], "1280")
        self.assertEqual(data["height"], "720")
        self.assertEqual(data["duration"], "12")

        calls.clear()
        fake_res = brain_orchestrator.OrchestratorResult(
            text="🎬 **Видео готово**",
            file_bytes=b"mp4-payload",
            filename="Knowly_Demo_16x9.mp4",
            format="mp4",
            action_type="generate_video",
            metadata={"width": 1280, "height": 720, "duration_sec": 15},
        )
        update = {
            "update_id": 777,
            "message": {
                "message_id": 50,
                "chat": {"id": 555111},
                "text": "Сделай видео про оптику",
            },
        }
        with (
            patch.object(tg_bot, "tg_post", side_effect=_fake_tg_post),
            patch.object(tg_bot, "process_user_request", AsyncMock(return_value=fake_res)),
            patch.object(tg_bot, "record_conversation_turn"),
        ):
            await tg_bot.handle_update(fake_client, update)

        methods = [m for m, _ in calls]
        self.assertIn("sendVideo", methods)
        self.assertNotIn("sendDocument", methods)
        chat_actions = [kw["json"]["action"] for m, kw in calls if m == "sendChatAction"]
        self.assertIn("upload_video", chat_actions)


if __name__ == "__main__":
    unittest.main()
