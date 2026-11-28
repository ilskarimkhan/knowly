"""Tests for Product Launch Video Studio: Intake Gate, Audio/BeatSync, B-Roll fallback, and Routing."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from app import brain_orchestrator, reflex_gate, session_context
from app.video_agent import audio_engine, broll_fetcher, director, intake, sfx_synth
from app.video_agent.schemas import CreativeBrief, IntakeSessionState


class ProductLaunchIntakeAndAudioTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_env = {
            "KNOWLY_DB": os.environ.get("KNOWLY_DB"),
            "KNOWLY_OFFLINE": os.environ.get("KNOWLY_OFFLINE"),
            "PEXELS_API_KEY": os.environ.get("PEXELS_API_KEY"),
            "PIXABAY_API_KEY": os.environ.get("PIXABAY_API_KEY"),
        }
        os.environ["KNOWLY_DB"] = str(Path(self._tmp.name) / "launch_test.db")
        os.environ["KNOWLY_OFFLINE"] = "1"
        os.environ.pop("PEXELS_API_KEY", None)
        os.environ.pop("PIXABAY_API_KEY", None)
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

    async def test_1_intake_analyze_clarify_plan_edit_approve_flow(self) -> None:
        # 1) Vague request -> NEVER renders, returns NEEDS_CLARIFICATION with 2-3 targeted questions
        r_vague = await brain_orchestrator.process_user_request(
            text="сделай крутой product launch видос",
            user_id="launch_u1",
        )
        self.assertEqual(r_vague.action_type, "video_intake")
        self.assertEqual(r_vague.metadata["state"], IntakeSessionState.NEEDS_CLARIFICATION.value)
        self.assertIsNone(r_vague.file_bytes)
        self.assertIn("1.", r_vague.text)
        self.assertIn("2.", r_vague.text)

        # 2) Detailed clarification -> structured Creative Plan -> AWAITING_PLAN_APPROVAL
        r_plan = await brain_orchestrator.process_user_request(
            text=(
                "для AI-сервиса Knowly: парсит домашки и делает учебные конспекты с графиками. "
                "16:9, 30 секунд, тёмный стиль Apple, только музыка и SFX"
            ),
            user_id="launch_u1",
        )
        self.assertEqual(r_plan.action_type, "video_intake")
        self.assertEqual(r_plan.metadata["state"], IntakeSessionState.AWAITING_PLAN_APPROVAL.value)
        self.assertIsNone(r_plan.file_bytes)
        self.assertIn("Knowly", r_plan.text)
        self.assertIn("Apple Obsidian", r_plan.text)
        self.assertIn("Запускать рендер по этому плану или внесём правки?", r_plan.text)

        sess = intake.get_intake_session("launch_u1")
        self.assertIsNotNone(sess)
        self.assertIsNotNone(sess.plan)
        self.assertGreaterEqual(len(sess.plan.scenes), 6)
        self.assertLessEqual(len(sess.plan.scenes), 7)
        for sc in sess.plan.scenes:
            self.assertLessEqual(len(sc.headline.split()), 7)

        # 3) Plan edits -> stays AWAITING_PLAN_APPROVAL with updated brief & scene 1 headline
        r_edit = await intake.process_intake_message(
            "launch_u1",
            "сделай вертикально 9:16 и поменяй слоган в 1-й сцене на «Учёба на автопилоте»",
        )
        self.assertEqual(r_edit.state, IntakeSessionState.AWAITING_PLAN_APPROVAL)
        self.assertFalse(r_edit.should_render)
        self.assertEqual(r_edit.brief.aspect_ratio, "9:16")
        self.assertIn("Учёба на автопилоте", r_edit.plan.scenes[0].headline)

        # 4) Explicit confirmation -> transitions to RENDERING
        r_go = await intake.process_intake_message("launch_u1", "погнали")
        self.assertEqual(r_go.state, IntakeSessionState.RENDERING)
        self.assertTrue(r_go.should_render)

    async def test_sfx_synth_beat_map_and_broll_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_media:
            root = Path(tmp_media)
            sfx_dir = root / "sfx"
            music_dir = root / "music"
            broll_dir = root / "broll"

            catalog = sfx_synth.generate_sfx_catalog(sfx_dir, fps=30)
            for key in ("sub_impact", "air_whoosh", "ui_click", "key_tick", "riser", "glass_chime"):
                self.assertIn(key, catalog)
                self.assertTrue((root / catalog[key]["file"]).is_file())
                self.assertGreaterEqual(catalog[key]["peak_offset_frames"], 0)

            track = audio_engine.discover_music_track(music_dir)
            self.assertTrue(track.is_file())
            beat_map = audio_engine.analyze_beat_map(track, fps=30)
            self.assertGreater(beat_map.bpm, 75.0)
            self.assertGreater(len(beat_map.beatFrames), 20)
            self.assertGreater(beat_map.dropFrame, 60)

            # B-roll gracefully returns None without API keys -> AbstractNoiseCanvas fallback
            broll_res = await broll_fetcher.fetch_broll_clip(
                "dark studio laptop", broll_dir=broll_dir, aspect_ratio="16:9"
            )
            self.assertIsNone(broll_res)

            brief = CreativeBrief(
                product_name="Knowly",
                one_line_pitch="парсит домашки и делает учебные конспекты с графиками",
                key_features=["Парсинг домашних заданий", "Умные конспекты", "Графики и схемы"],
                aspect_ratio="16:9",
                duration_sec=30,
                visual_preset="apple_obsidian",
                audio_mode="music_and_sfx_only",
            )
            plan = intake.build_creative_plan(brief)
            spec = await director.build_timeline_spec(
                brief,
                plan,
                beat_map=beat_map,
                sfx_catalog=catalog,
                broll_map={},
                job_id="unit_demo",
                music_file=f"music/{track.name}",
            )
            self.assertEqual(spec.width, 1920)
            self.assertEqual(spec.height, 1080)
            self.assertEqual(spec.scenes[0].type, "KineticHookScene")
            self.assertEqual(spec.scenes[-1].type, "BrandLockupScene")
            self.assertGreaterEqual(spec.scenes[-1].durationInFrames, 90)
            self.assertGreater(len(spec.sfxEvents), 8)
            for sc in spec.scenes:
                self.assertLessEqual(len(sc.headline.split()), 7)

    def test_reflex_gate_routes_vague_launch_request_to_generate_video(self) -> None:
        intent = reflex_gate.extract_deterministic_intent("сделай крутой product launch видос")
        self.assertEqual(intent.intent, reflex_gate.IntentType.GENERATE_VIDEO)
        self.assertEqual(intent.attributes["style"], "launch_video")


if __name__ == "__main__":
    unittest.main()
