"""Tests for Product Launch Video Studio v2: Intake, Copywriter Anti-Slop, Low-Hiss Audio, Fonts, Contrast Arc."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from app import brain_orchestrator, reflex_gate, session_context
from app.video_agent import (
    audio_engine,
    broll_fetcher,
    director,
    font_manager,
    intake,
    sfx_synth,
)
from app.video_agent.schemas import CreativeBrief, IntakeSessionState, audit_spec_anti_slop


class ProductLaunchIntakeAndAudioTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_env = {
            "KNOWLY_DB": os.environ.get("KNOWLY_DB"),
            "KNOWLY_OFFLINE": os.environ.get("KNOWLY_OFFLINE"),
            "FREESOUND_API_KEY": os.environ.get("FREESOUND_API_KEY"),
            "PIXABAY_API_KEY": os.environ.get("PIXABAY_API_KEY"),
        }
        os.environ["KNOWLY_DB"] = str(Path(self._tmp.name) / "launch_test.db")
        os.environ["KNOWLY_OFFLINE"] = "1"
        os.environ.pop("FREESOUND_API_KEY", None)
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
                "для AI-сервиса Human: понимает контекст работы и учёбы, собирает знания, автоматизирует рутину. "
                "16:9, 28 секунд, тёмный стиль Apple, только музыка и SFX"
            ),
            user_id="launch_u1",
        )
        self.assertEqual(r_plan.action_type, "video_intake")
        self.assertEqual(r_plan.metadata["state"], IntakeSessionState.AWAITING_PLAN_APPROVAL.value)
        self.assertIsNone(r_plan.file_bytes)
        self.assertIn("Human", r_plan.text)
        self.assertIn("Apple Obsidian", r_plan.text)
        self.assertIn("Запускать рендер по этому плану или внесём правки?", r_plan.text)

        sess = intake.get_intake_session("launch_u1")
        self.assertIsNotNone(sess)
        self.assertIsNotNone(sess.plan)
        self.assertGreaterEqual(len(sess.plan.scenes), 7)
        for sc in sess.plan.scenes:
            self.assertLessEqual(len(sc.headline.split()), 7)

        # 3) Plan edits -> stays AWAITING_PLAN_APPROVAL
        r_edit = await intake.process_intake_message(
            "launch_u1",
            "сделай вертикально 9:16 и поменяй слоган в 1-й сцене на «Ясность в каждом деле»",
        )
        self.assertEqual(r_edit.state, IntakeSessionState.AWAITING_PLAN_APPROVAL)
        self.assertFalse(r_edit.should_render)
        self.assertEqual(r_edit.brief.aspect_ratio, "9:16")
        self.assertIn("Ясность в каждом деле", r_edit.plan.scenes[0].headline)

        # 4) Explicit confirmation -> transitions to RENDERING
        r_go = await intake.process_intake_message("launch_u1", "погнали")
        self.assertEqual(r_go.state, IntakeSessionState.RENDERING)
        self.assertTrue(r_go.should_render)

    async def test_anti_slop_copywriter_and_contrast_arc(self) -> None:
        messy_brief = CreativeBrief(
            product_name="Human",
            one_line_pitch="1. В общем типа понимает контекст работы, как бы убирает рутину",
            key_features=[
                "1. В общем типа даёт воз организовать задачи",
                "Собирает знания в единое место",
                "Короче автоматизирует рутину",
            ],
            aspect_ratio="16:9",
            duration_sec=28,
            visual_preset="apple_obsidian",
            language="ru",
        )
        with tempfile.TemporaryDirectory() as tmp_media:
            root = Path(tmp_media)
            catalog = sfx_synth.generate_sfx_catalog(root / "sfx", fps=30)
            track = audio_engine.discover_music_track(root / "music")
            beat_map = audio_engine.analyze_beat_map(track, fps=30)

            spec = await director.build_timeline_spec(
                messy_brief,
                beat_map=beat_map,
                sfx_catalog=catalog,
                broll_map={},
                font_pair_id=font_manager.select_font_pair(messy_brief),
                job_id="human_unit",
                music_file=f"music/{track.name}",
            )
            self.assertEqual(audit_spec_anti_slop(spec), [])
            modes = {s.surfaceMode for s in spec.scenes}
            self.assertIn("light", modes)
            self.assertIn("dark", modes)
            self.assertIn("accent", modes)
            self.assertGreaterEqual(len(spec.scenes), 5)
            self.assertEqual(spec.scenes[-1].type, "BrandLockupScene")
            self.assertIsNone(spec.scenes[-1].logoFile)

    async def test_low_hiss_sfx_spectral_ceiling_and_font_pairs(self) -> None:
        self.assertGreaterEqual(len(font_manager.FONT_PAIRS), 6)
        with tempfile.TemporaryDirectory() as tmp_media:
            root = Path(tmp_media)
            catalog = sfx_synth.generate_sfx_catalog(root / "sfx", fps=30)
            for key in ("sub_impact", "air_whoosh", "ui_click", "key_tick", "riser", "glass_chime"):
                self.assertIn(key, catalog)
                self.assertTrue((root / catalog[key]["file"]).is_file())

            # Verify air_whoosh has minimal high-frequency hiss (>3 kHz energy < 2% of total)
            sr, data = wavfile.read(str(root / catalog["air_whoosh"]["file"]))
            mono = np.mean(data.astype(np.float64), axis=1)
            fft_mag = np.abs(np.fft.rfft(mono)) ** 2
            freqs = np.fft.rfftfreq(len(mono), 1.0 / sr)
            high_ratio = float(np.sum(fft_mag[freqs > 3000.0]) / (np.sum(fft_mag) + 1e-9))
            self.assertLess(high_ratio, 0.02)

            track = audio_engine.discover_music_track(root / "music")
            self.assertEqual(track.name, "modern_launch_score.wav")
            beat_map = audio_engine.analyze_beat_map(track, fps=30)
            self.assertGreater(beat_map.bpm, 75.0)
            self.assertGreater(len(beat_map.beatFrames), 20)

            broll_res = await broll_fetcher.fetch_broll_clip(
                "dark studio laptop", broll_dir=root / "broll", aspect_ratio="16:9"
            )
            self.assertIsNone(broll_res)

    def test_reflex_gate_routes_vague_launch_request_to_generate_video(self) -> None:
        intent = reflex_gate.extract_deterministic_intent("сделай крутой product launch видос")
        self.assertEqual(intent.intent, reflex_gate.IntentType.GENERATE_VIDEO)
        self.assertEqual(intent.attributes["style"], "launch_video")

    def test_spec_lock_and_pacing_enforcer_hard_guard(self) -> None:
        from app.video_agent.spec_lock import (
            assert_props_match_locked_spec,
            locked_spec_for_aspect,
            parse_locked_video_spec,
        )

        lock_vert = parse_locked_video_spec("сделай launch-ролик 9:16 для Reels")
        self.assertEqual(lock_vert.aspect_ratio, "9:16")
        self.assertEqual((lock_vert.width, lock_vert.height), (1080, 1920))
        self.assertEqual(lock_vert.composition_id, "ProductLaunchVertical")

        lock_sq = parse_locked_video_spec("сделай квадратный ролик 1:1 для инсты")
        self.assertEqual(lock_sq.aspect_ratio, "1:1")
        self.assertEqual((lock_sq.width, lock_sq.height), (1080, 1080))
        self.assertEqual(lock_sq.composition_id, "ProductLaunchSquare")

        good_props = {
            "width": 1080,
            "height": 1920,
            "aspectRatio": "9:16",
        }
        assert_props_match_locked_spec(good_props, lock_vert)
        with self.assertRaises(AssertionError):
            assert_props_match_locked_spec(
                {"width": 1920, "height": 1080, "aspectRatio": "16:9"},
                locked_spec_for_aspect("9:16"),
            )

    async def test_rhythmic_track_filter_and_coding_anti_slop_domain(self) -> None:
        from app.video_agent import audio_vault, copywriter

        # 1. Drone (flat sine) fails is_rhythmic_launch_track; rhythmic launch score passes
        with tempfile.TemporaryDirectory() as tmp_d:
            d = Path(tmp_d)
            sr = 44100
            t = np.linspace(0.0, 12.0, sr * 12, endpoint=False)
            drone = (0.3 * np.sin(2 * np.pi * 110.0 * t) * 32767.0).astype(np.int16)
            drone_wav = d / "drone.wav"
            wavfile.write(str(drone_wav), sr, np.stack([drone, drone], axis=1))
            ok_drone, _, _ = audio_vault.is_rhythmic_launch_track(drone_wav)
            self.assertFalse(ok_drone)

            good_wav = sfx_synth.ensure_default_music_track(d, filename="good.wav")
            ok_good, bpm_good, bps_good = audio_vault.is_rhythmic_launch_track(good_wav)
            self.assertTrue(ok_good)
            self.assertGreaterEqual(bpm_good, 95.0)
            self.assertLessEqual(bpm_good, 138.0)
            self.assertGreaterEqual(bps_good, 1.2)

        # 2. Coding assistant brief strips 'То как', Claude, Anthropic, Опишите задачу -> code_preview
        coding_brief = CreativeBrief(
            product_name="DevFlow",
            one_line_pitch="То как AI claude генерит Claude-подобный код с простотой Anthropic",
            key_features=[
                "То как ИИ пишет FastAPI роуты",
                "Опишите задачу для агента",
                "Автоматические тесты кода",
            ],
            aspect_ratio="16:9",
            duration_sec=26,
            visual_preset="apple_obsidian",
            language="ru",
        )
        deck = await copywriter.generate_launch_copy_deck(coding_brief)
        self.assertEqual(deck.ui_output_mode, "code_preview")
        self.assertGreaterEqual(len(deck.ui_code_lines), 4)
        self.assertIn("Тесты", deck.ui_status_badge)
        blob = deck.model_dump_json().lower()
        for banned in (
            "то как",
            "claude",
            "anthropic",
            "опишите задачу",
            "room",
            "bedroom",
            "секрет раскрыт",
            "новый уровень",
            "клавиши в действии",
            "мозг в облаке",
        ):
            self.assertNotIn(banned, blob)

    async def test_creative_matrix_anti_repeat_and_laplacian_sharpness(self) -> None:
        from PIL import Image, ImageDraw, ImageFilter

        from app.video_agent import broll_harvester, creative_matrix

        brief = CreativeBrief(
            product_name="Human",
            one_line_pitch="Инструмент для быстрой разработки с чистым кодом и автотестами",
            key_features=["Чистый код", "Автотесты сразу", "Контроль архитектуры"],
            aspect_ratio="16:9",
            duration_sec=25,
            language="ru",
        )
        with tempfile.TemporaryDirectory() as tmp_d:
            mem_path = Path(tmp_d) / "mem.json"
            d1 = creative_matrix.choose_creative_direction(brief, memory_path=mem_path)
            creative_matrix.record_generation_memory(
                {
                    "visual_world": d1.visual_world,
                    "story_arc": d1.story_arc,
                    "music_file": d1.music_file,
                },
                memory_path=mem_path,
            )
            d2 = creative_matrix.choose_creative_direction(brief, memory_path=mem_path)
            self.assertNotEqual(d1.visual_world, d2.visual_world)
            self.assertNotEqual(d1.story_arc, d2.story_arc)
            self.assertNotEqual(d1.music_file, d2.music_file)

            # Laplacian sharpness check distinguishes crisp text/edges from gaussian-blurred frame
            im = Image.new("RGB", (640, 360), (20, 24, 30))
            draw = ImageDraw.Draw(im)
            for k in range(0, 640, 24):
                draw.line([(k, 0), (k, 360)], fill=(230, 240, 255), width=2)
            import io

            buf_sharp = io.BytesIO()
            im.save(buf_sharp, format="PNG")
            buf_blur = io.BytesIO()
            im.filter(ImageFilter.GaussianBlur(radius=8)).save(buf_blur, format="PNG")
            self.assertGreater(
                broll_harvester.compute_sharpness_laplacian(buf_sharp.getvalue()), 100.0
            )
            self.assertLess(broll_harvester.compute_sharpness_laplacian(buf_blur.getvalue()), 30.0)

    def test_audit_flags_dangling_numeral_and_long_masked_word(self) -> None:
        from app.video_agent.schemas import (
            TimelineSceneSpec,
            VideoTimelineSpec,
            audit_spec_anti_slop,
        )

        spec = VideoTimelineSpec(
            jobId="audit_bad",
            productName="Human",
            scenes=[
                TimelineSceneSpec(
                    id="s1",
                    type="KineticHookScene",
                    durationInFrames=60,
                    headline="Безопасный код в один",
                ),
                TimelineSceneSpec(
                    id="s2",
                    type="MaskedTypeScene",
                    durationInFrames=60,
                    headline="ИНТЕЛЛЕКТУАЛЬНЫЙ КОД",
                ),
            ],
        )
        issues = audit_spec_anti_slop(spec)
        joined = " | ".join(issues).lower()
        self.assertIn("incomplete trailing word", joined)
        self.assertIn("maskedtypescene", joined)

    async def test_reference_blueprint_selection_anti_repeat_and_breath_gap_timeline(self) -> None:
        from app.video_agent import creative_matrix, director, reference_analyzer
        from app.video_agent.schemas import BeatMapSpec

        brief = CreativeBrief(
            product_name="Human",
            one_line_pitch="Инструмент для быстрой разработки с чистым кодом и автотестами",
            key_features=["Чистый код", "Автотесты сразу", "Быстрый деплой"],
            aspect_ratio="16:9",
            duration_sec=24,
            language="ru",
        )
        with tempfile.TemporaryDirectory() as tmp_d:
            bp_dir = Path(tmp_d) / "blueprints"
            bp_dir.mkdir(parents=True)
            mem_path = Path(tmp_d) / "mem.json"

            shots_1 = [
                reference_analyzer.ReferenceShotSpec(
                    index=0,
                    start_sec=0.0,
                    end_sec=2.0,
                    duration_sec=2.0,
                    surface_polarity="dark",
                    layout_variant="centered",
                ),
                reference_analyzer.ReferenceShotSpec(
                    index=1,
                    start_sec=2.0,
                    end_sec=3.2,
                    duration_sec=1.2,
                    surface_polarity="broll",
                    layout_variant="framed_cinema",
                ),
                reference_analyzer.ReferenceShotSpec(
                    index=2,
                    start_sec=3.2,
                    end_sec=4.4,
                    duration_sec=1.2,
                    surface_polarity="broll",
                    layout_variant="framed_cinema",
                ),
                reference_analyzer.ReferenceShotSpec(
                    index=3,
                    start_sec=4.4,
                    end_sec=6.2,
                    duration_sec=1.8,
                    surface_polarity="light",
                    layout_variant="giant_word_mask",
                ),
                reference_analyzer.ReferenceShotSpec(
                    index=4,
                    start_sec=6.2,
                    end_sec=11.0,
                    duration_sec=4.8,
                    surface_polarity="dark",
                    layout_variant="ui_zoom",
                    sfx_cue="silence_drop",
                    has_breath_gap_before=True,
                ),
                reference_analyzer.ReferenceShotSpec(
                    index=5,
                    start_sec=11.0,
                    end_sec=14.0,
                    duration_sec=3.0,
                    surface_polarity="light",
                    layout_variant="split_50_50",
                ),
                reference_analyzer.ReferenceShotSpec(
                    index=6,
                    start_sec=14.0,
                    end_sec=17.5,
                    duration_sec=3.5,
                    surface_polarity="dark",
                    layout_variant="swiss_asymmetric",
                ),
                reference_analyzer.ReferenceShotSpec(
                    index=7,
                    start_sec=17.5,
                    end_sec=22.0,
                    duration_sec=4.5,
                    surface_polarity="dark",
                    layout_variant="centered",
                ),
            ]
            bp1 = reference_analyzer.ReferenceBlueprint(
                slug="linear_agents",
                duration_sec=22.0,
                style_archetype="dark_ui_hero",
                breath_gaps=[
                    reference_analyzer.BreathGapEvent(
                        start_sec=5.9, end_sec=6.2, duration_sec=0.3, pre_peak_ratio=1.6
                    )
                ],
                shot_map=shots_1,
            )
            bp2 = bp1.model_copy(
                update={"slug": "apple_dont_blink", "style_archetype": "ultra_fast_kinetic"}
            )
            (bp_dir / "linear_agents.json").write_text(
                bp1.model_dump_json(indent=2), encoding="utf-8"
            )
            (bp_dir / "apple_dont_blink.json").write_text(
                bp2.model_dump_json(indent=2), encoding="utf-8"
            )

            d1 = creative_matrix.choose_creative_direction(brief, memory_path=mem_path)
            sel1 = creative_matrix.choose_reference_blueprint(
                brief, d1, blueprints_dir=bp_dir, memory_path=mem_path
            )
            self.assertIsNotNone(sel1)
            creative_matrix.record_generation_memory(
                {"reference_blueprint_id": sel1.slug}, memory_path=mem_path
            )
            sel2 = creative_matrix.choose_reference_blueprint(
                brief, d1, blueprints_dir=bp_dir, memory_path=mem_path
            )
            self.assertIsNotNone(sel2)
            self.assertNotEqual(sel1.slug, sel2.slug)

            spec = await director.build_timeline_spec(
                brief,
                beat_map=BeatMapSpec(bpm=120.0, beatFrames=list(range(0, 900, 15)), dropFrame=180),
                sfx_catalog={},
                reference_blueprint=sel1,
                job_id="test_bp_breath",
            )
            self.assertEqual(spec.referenceBlueprintId, sel1.slug)
            self.assertGreaterEqual(len(spec.breathGaps), 1)
            self.assertEqual(spec.breathGaps[0].duckDb, -28.0)

    def test_shot_subdivision_guard_splits_long_ui_shots(self) -> None:
        from app.video_agent import creative_matrix

        bps = {bp.slug: bp for bp in creative_matrix.load_reference_blueprints()}
        for slug in ("linear_agents", "stripe_checkout"):
            self.assertIn(slug, bps)
            bp = bps[slug]
            self.assertGreaterEqual(len(bp.shot_map), 6)
            for shot in bp.shot_map:
                self.assertLessEqual(shot.duration_sec, 4.5, f"{slug} shot too long: {shot}")

    async def test_archetype_mapping_dark_ui_hero_and_ultra_fast_kinetic(self) -> None:
        from app.video_agent import creative_matrix, director
        from app.video_agent.schemas import BeatMapSpec

        brief = CreativeBrief(
            product_name="Human",
            one_line_pitch="Инструмент для быстрой разработки с чистым кодом и автотестами",
            key_features=["Чистый код", "Автотесты сразу", "Контроль архитектуры"],
            aspect_ratio="16:9",
            duration_sec=24,
            language="ru",
        )
        bps = {bp.slug: bp for bp in creative_matrix.load_reference_blueprints()}

        d_ui = creative_matrix.choose_creative_direction(brief)
        spec_ui = await director.build_timeline_spec(
            brief,
            beat_map=BeatMapSpec(bpm=120.0, beatFrames=list(range(0, 900, 15)), dropFrame=180),
            sfx_catalog={},
            direction=d_ui,
            reference_blueprint=bps["raycast_launch"],
            job_id="test_dark_ui_hero",
        )
        cont_ui = [s for s in spec_ui.scenes if s.type == "Continuous3DUiWorld"]
        scene_types_ui = {s.type for s in spec_ui.scenes}
        self.assertEqual(len(cont_ui), 1)
        self.assertGreaterEqual(cont_ui[0].durationInFrames, 210)
        self.assertLessEqual(cont_ui[0].typingEndFrameOffset, cont_ui[0].clickFrameOffset - 6)
        self.assertNotIn("SwissAsymmetricScene", scene_types_ui)
        self.assertNotIn("FramedCinemaScene", scene_types_ui)
        self.assertEqual(spec_ui.brollMode, "pure_3d_motion")
        self.assertEqual(cont_ui[0].backdropStyle, "silky_cloth")
        self.assertNotEqual(cont_ui[0].shortcutHud, "")
        self.assertEqual(spec_ui.letterboxMode, "none")
        self.assertGreaterEqual(len(spec_ui.breathGaps), 1)
        self.assertEqual(spec_ui.breathGaps[0].duckDb, -28.0)
        self.assertGreaterEqual(len(spec_ui.breathGapFrames), 1)

        spec_kin = await director.build_timeline_spec(
            brief,
            beat_map=BeatMapSpec(bpm=125.0, beatFrames=list(range(0, 900, 14)), dropFrame=168),
            sfx_catalog={},
            direction=d_ui,
            reference_blueprint=bps["apple_dont_blink"],
            job_id="test_ultra_fast_kinetic",
        )
        scene_types = {s.type for s in spec_kin.scenes}
        self.assertIn("staccato_stutter", scene_types)
        self.assertIn("Continuous3DUiWorld", scene_types)
        self.assertEqual(spec_kin.letterboxMode, "cinema_punch")
        self.assertGreaterEqual(len(spec_kin.transientFlashFrames), 3)
        self.assertGreaterEqual(len(spec_kin.breathGaps), 1)

    def test_preproduction_validators_wcag_reading_budget_and_photo_ban(self) -> None:
        from app.video_agent.preproduction import (
            contrast_ratio,
            ensure_wcag_text_hex,
            reading_time_min_frames,
            validate_and_enforce_preproduction,
        )
        from app.video_agent.schemas import TimelineSceneSpec, VideoTimelineSpec

        # Dark blue accent on dark surface must lift to WCAG >= 4.5:1
        lifted = ensure_wcag_text_hex("#1D4ED8", "#050507", min_ratio=4.5)
        self.assertGreaterEqual(contrast_ratio(lifted, "#050507"), 4.5)

        dirty_spec = VideoTimelineSpec(
            jobId="test_preprod",
            fps=30,
            productName="Human",
            language="ru",
            visualWorld="obsidian_cinema",
            scenes=[
                TimelineSceneSpec(
                    id="s1_bad",
                    type="AppleKineticTypeScene",
                    durationInFrames=30,  # Too short for 7 words -> Reading Budget expands
                    eyebrow="04 / АРХИТЕКТУРА",
                    markerLabel="Только проверенный код",
                    headline="Быстрый запуск проекта перед",
                    subline="PULSE и SYNC ускоряют процесс",
                ),
                TimelineSceneSpec(
                    id="s2_photo",
                    type="FullBleedMotionBrollScene",
                    durationInFrames=60,
                    surfaceMode="media",
                    headline="Код живёт в темноте",
                    mediaType="image",
                    mediaFile="broll/fake_stairs.jpg",
                ),
                TimelineSceneSpec(
                    id="s3_ui",
                    type="Continuous3DUiWorld",
                    durationInFrames=180,
                    headline="Генерация кода сразу",
                    uiPrompt="Собери роут авторизации",
                    uiCodeLines=["app = FastAPI()\\nrouter = APIRouter()"],
                ),
                TimelineSceneSpec(
                    id="s4_lockup",
                    type="BrandLockupScene",
                    durationInFrames=80,
                    headline="Human",
                ),
            ],
        )

        cleaned, warnings = validate_and_enforce_preproduction(dirty_spec, video_only_broll=True)
        self.assertTrue(any("fake_stairs.jpg" in w for w in warnings))
        self.assertEqual(cleaned.scenes[0].eyebrow, "")
        self.assertEqual(cleaned.scenes[0].markerLabel, "")
        self.assertNotIn("перед", cleaned.scenes[0].headline.lower().split()[-1])
        self.assertNotIn("PULSE", cleaned.scenes[0].subline)
        self.assertNotIn("SYNC", cleaned.scenes[0].subline)
        min_exp = reading_time_min_frames(
            len(cleaned.scenes[0].headline.split()) + len(cleaned.scenes[0].subline.split()), fps=30
        )
        self.assertGreaterEqual(cleaned.scenes[0].durationInFrames, min_exp)
        self.assertIsNone(cleaned.scenes[1].mediaFile)
        self.assertEqual(cleaned.scenes[1].mediaType, "none")
        self.assertNotIn("код живёт в темноте", cleaned.scenes[1].headline.lower())
        self.assertEqual(len(cleaned.scenes[2].uiCodeLines), 2)
        self.assertTrue(all("\\n" not in ln for ln in cleaned.scenes[2].uiCodeLines))
        self.assertLessEqual(
            cleaned.scenes[2].typingEndFrameOffset,
            cleaned.scenes[2].clickFrameOffset - 6,
        )

    def test_audio_vault_ingestor_classification_and_music_indexing(self) -> None:
        from app.video_agent import ingest_audio_vault

        cat, score = ingest_audio_vault.classify_sfx_candidate(
            Path("99Sounds/Impact - Deep Sub.wav"),
            {
                "duration_sec": 1.35,
                "spectral_centroid_hz": 280.0,
                "low_freq_ratio": 0.62,
                "high_freq_ratio": 0.01,
                "crest_factor": 5.2,
                "tail_to_head": 0.4,
            },
        )
        self.assertEqual(cat, "sub_impact")
        self.assertGreater(score, 70.0)

        cat_w, _ = ingest_audio_vault.classify_sfx_candidate(
            Path("99Sounds/Transition - Flyby 03.wav"),
            {
                "duration_sec": 1.4,
                "spectral_centroid_hz": 1800.0,
                "low_freq_ratio": 0.12,
                "high_freq_ratio": 0.03,
                "crest_factor": 4.1,
                "tail_to_head": 0.9,
            },
        )
        self.assertEqual(cat_w, "whoosh_soft")

        cat_r, _ = ingest_audio_vault.classify_sfx_candidate(
            Path("99Sounds/Riser_Short_02.wav"),
            {
                "duration_sec": 2.2,
                "spectral_centroid_hz": 1200.0,
                "low_freq_ratio": 0.15,
                "high_freq_ratio": 0.02,
                "crest_factor": 3.5,
                "tail_to_head": 2.1,
            },
        )
        self.assertEqual(cat_r, "riser")

        idx = ingest_audio_vault.load_vault_index()
        if idx.get("sfx_pools"):
            for req_cat in ("sub_impact", "whoosh_soft", "riser", "ui_click", "shimmer_outro"):
                self.assertIn(req_cat, idx["sfx_pools"])
                self.assertGreaterEqual(len(idx["sfx_pools"][req_cat]), 2)
                self.assertIn("peak_offset_frames", idx["sfx_pools"][req_cat][0])

    def test_audio_vault_builder_user_local_music_and_sfx_pools(self) -> None:
        from app.video_agent import audio_vault_builder
        from app.video_agent.sfx_synth import ensure_default_music_track

        with tempfile.TemporaryDirectory() as tmp_d:
            v_dir = Path(tmp_d) / "assets_vault"
            m_dir = v_dir / "music"
            m_dir.mkdir(parents=True)
            user_wav = ensure_default_music_track(
                m_dir, filename="my_custom_brand_track.wav", bpm=118.0
            )
            self.assertTrue(user_wav.is_file())

            indexed = audio_vault_builder.index_user_local_music(vault_dir=v_dir, fps=30)
            self.assertIn("my_custom_brand_track.wav", indexed)
            entry = indexed["my_custom_brand_track.wav"]
            self.assertEqual(entry["source"], "user_local")
            self.assertEqual(entry["audio_qa_score"], 10)
            self.assertGreater(len(entry["beatFrames"]), 8)

    async def test_freeform_director_distinct_dramaturgy_and_integrity_gates(self) -> None:
        from app.video_agent import director
        from app.video_agent.schemas import (
            BeatMapSpec,
            FreeformScenePlan,
            FreeformStoryboard,
        )

        beat_frames = list(range(0, 960, 15))  # 120 BPM @ 30fps
        bm = BeatMapSpec(bpm=120.0, beatFrames=beat_frames, dropFrame=240)
        bars = [beat_frames[i] for i in range(0, len(beat_frames), 4)]

        b_vibe = CreativeBrief(
            subject_type="concept_or_trend",
            product_name="Vibe-coding",
            topic_title="Vibe-coding",
            one_line_pitch="Vibe-coding — новая эра создания софта по всему миру",
            visual_preset="anthropic_editorial",
            explicit_visual_world="swiss_editorial",
            aspect_ratio="16:9",
            language="ru",
        )
        b_coffee = CreativeBrief(
            subject_type="product",
            product_name="Aether Brew",
            one_line_pitch="Умная кофеварка точного пролива с профилями обжарки",
            key_features=["Стабильная температура до градуса", "Профили под любое зерно"],
            visual_preset="apple_obsidian",
            explicit_visual_world="obsidian_cinema",
            aspect_ratio="16:9",
            language="ru",
        )

        sb1 = await director.plan_freeform_storyboard(
            b_vibe, beat_map=bm, bar_frames=bars, job_id="t_vibe"
        )
        sb2 = await director.plan_freeform_storyboard(
            b_coffee, beat_map=bm, bar_frames=bars, job_id="t_coffee"
        )

        self.assertGreaterEqual(len(sb1.scenes), 7)
        self.assertGreaterEqual(len(sb2.scenes), 7)
        self.assertNotEqual(
            [s.kinetic_primitive for s in sb1.scenes],
            [s.kinetic_primitive for s in sb2.scenes],
        )
        for sb in (sb1, sb2):
            total_s = sb.total_frames / 30.0
            self.assertGreaterEqual(total_s, 21.5)
            self.assertLessEqual(total_s, 27.0)
            self.assertGreaterEqual(sb.total_text_beats, 14)
            self.assertGreaterEqual(len(sb.distinct_primitives), 6)
            broll_slots = [s for s in sb.scenes if s.broll_query and s.broll_mode != "none"]
            self.assertGreaterEqual(len(broll_slots), 2)
            self.assertLessEqual(len(broll_slots), 4)
            for sc in sb.scenes:
                self.assertGreaterEqual(sc.duration_sec, 1.4)
                self.assertLessEqual(sc.duration_sec, 4.6)

        # Anti-repeat: second run with memory of first must flip kinetic profile & opener
        sb_repeat = await director.plan_freeform_storyboard(
            b_coffee,
            beat_map=bm,
            bar_frames=bars,
            memory_history=[
                {
                    "kinetic_profile": sb2.story_arc,
                    "opening_primitive": sb2.scenes[0].kinetic_primitive,
                }
            ],
            job_id="t_coffee_2",
        )
        self.assertNotEqual(sb_repeat.story_arc, sb2.story_arc)
        self.assertNotEqual(
            sb_repeat.scenes[0].kinetic_primitive,
            sb2.scenes[0].kinetic_primitive,
        )

        dirty_sb = FreeformStoryboard(
            job_id="t_dirty",
            topic_summary="Test topic",
            dramaturgy_thesis="Test",
            scenes=[
                FreeformScenePlan(
                    id="s1",
                    title="Чистый старт",
                    headline="От идеи до рабочего",
                    subline="FastAPI и # pytest placeholder здесь",
                    bullets=[
                        "from fastapi import FastAPI",
                        "Чистая архитектура продукта",
                    ],
                )
            ],
        )
        fixed_sb, gate_issues = director.validate_freeform_copy(dirty_sb, b_coffee)
        self.assertTrue(any("рабочего" in i or "truncated" in i.lower() for i in gate_issues))
        self.assertFalse(fixed_sb.scenes[0].headline.lower().endswith("рабочего"))
        self.assertNotIn("fastapi", fixed_sb.scenes[0].subline.lower())
        self.assertEqual(fixed_sb.scenes[0].bullets, ["Чистая архитектура продукта"])

    def test_bespoke_audio_mix_peak_align_and_sparsity(self) -> None:
        from app.video_agent.audio_engine import plan_bespoke_audio_mix

        starts = [0, 90, 180, 270, 360, 450]
        durs = [90, 90, 90, 90, 90, 90]
        prefs = ["clean_sub", "soft_whoosh", "clean_sub", "ui_click", "soft_whoosh", "clean_sub"]
        catalog = {
            "soft_whoosh": {
                "file": "sfx/launch_clean/soft_whoosh/soft_whoosh_01.wav",
                "peak_offset_frames": 7,
                "duration_sec": 0.6,
            },
            "clean_sub": {
                "file": "sfx/launch_clean/clean_sub/clean_sub_01.wav",
                "peak_offset_frames": 3,
                "duration_sec": 0.4,
            },
            "ui_click": {
                "file": "sfx/launch_clean/ui_click/ui_click_01.wav",
                "peak_offset_frames": 1,
                "duration_sec": 0.1,
            },
            "gentle_rise": {
                "file": "sfx/launch_clean/gentle_rise/gentle_rise_01.wav",
                "peak_offset_frames": 24,
                "duration_sec": 1.1,
            },
        }
        cues = plan_bespoke_audio_mix(
            starts,
            durs,
            prefs,
            catalog,
            fps=30,
            hero_scene_index=2,
            breath_gap_start_frame=172,
            breath_gap_end_frame=180,
        )
        cut_cues = [c for c in cues if c.id != "sfx_hero_gentle_rise"]
        self.assertGreaterEqual(len(cut_cues), 3)
        self.assertLessEqual(len(cut_cues), 4)  # 50-60% of 6 scenes
        for c in cues:
            self.assertEqual(
                c.from_frame,
                max(0, c.event_frame - c.peak_offset_frames)
                if c.cue_type != "gentle_rise"
                else c.from_frame,
            )
            if c.cue_type == "soft_whoosh":
                self.assertAlmostEqual(c.volume, 0.28, places=2)
            elif c.cue_type == "clean_sub":
                self.assertAlmostEqual(c.volume, 0.42, places=2)
            elif c.cue_type == "ui_click":
                self.assertAlmostEqual(c.volume, 0.35, places=2)
            elif c.cue_type == "gentle_rise":
                self.assertAlmostEqual(c.volume, 0.30, places=2)

    async def test_bespoke_scene_coder_lint_and_generation(self) -> None:
        import shutil

        from app.video_agent import director, scene_coder
        from app.video_agent.schemas import BeatMapSpec, FontFaceSpec

        with tempfile.TemporaryDirectory() as tmp_d:
            bad_dir = Path(tmp_d)
            (bad_dir / "Scene01.tsx").write_text(
                "import { ThreeAbstractWorld } from '../../x';\n"
                "export const Scene01 = () => { const r = Math.random(); return <img src='a' />; };",
                encoding="utf-8",
            )
            bad_issues = scene_coder.lint_generated_tsx(bad_dir)
            self.assertTrue(any("Math.random" in i for i in bad_issues))
            self.assertTrue(any("<img>" in i for i in bad_issues))
            self.assertTrue(any("Three.js" in i for i in bad_issues))

        brief = CreativeBrief(
            product_name="Knowly Studio",
            one_line_pitch="Точный визуальный контроль для релизов",
            aspect_ratio="16:9",
            language="ru",
        )
        bm = BeatMapSpec(bpm=120.0, beatFrames=list(range(0, 960, 15)), dropFrame=240)
        sb = await director.plan_freeform_storyboard(
            brief,
            beat_map=bm,
            bar_frames=list(range(0, 960, 60)),
            job_id="unit_test_bespoke_01",
        )
        job_dir = scene_coder.GENERATED_ROOT_DIR / sb.job_id
        try:
            manifest = await scene_coder.generate_bespoke_job_code(
                sb,
                [],
                "music/obsidian_minimal_tech.wav",
                [
                    FontFaceSpec(
                        family="Inter", weight=400, style="normal", file="fonts/Inter.woff2"
                    )
                ],
                {
                    "display_family": "Inter",
                    "body_family": "Inter",
                    "accent_family": "Georgia",
                    "mono_family": "monospace",
                },
            )
            self.assertTrue((job_dir / "Scene01.tsx").is_file())
            self.assertTrue((job_dir / "Composition.tsx").is_file())
            self.assertTrue((job_dir / "index.ts").is_file())
            self.assertEqual(manifest.lint_warnings, [])
            self.assertGreaterEqual(manifest.tsc_attempts, 1)
        finally:
            if job_dir.exists():
                shutil.rmtree(job_dir, ignore_errors=True)

    async def test_broll_wikimedia_video_query_variants(self) -> None:
        from unittest.mock import AsyncMock, MagicMock

        from app.video_agent.broll_harvester import (
            _expand_video_query_variants,
            _search_wikimedia_commons_videos,
        )

        variants = _expand_video_query_variants("espresso coffee pour dark moody")
        self.assertEqual(variants[0], "espresso coffee pour dark moody")
        self.assertIn("espresso coffee pour", variants)
        self.assertIn("espresso coffee", variants)

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "query": {
                "pages": {
                    "1": {
                        "title": "File:Espresso_pour.webm",
                        "imageinfo": [
                            {
                                "url": "https://upload.wikimedia.org/wikipedia/commons/e/e1/Espresso.webm",
                                "mime": "video/webm",
                                "width": 1920,
                                "size": 5_000_000,
                            }
                        ],
                    },
                    "2": {
                        "title": "File:Static_image.jpg",
                        "imageinfo": [
                            {
                                "url": "https://upload.wikimedia.org/wikipedia/commons/a/a1/Static.jpg",
                                "mime": "image/jpeg",
                                "width": 1920,
                                "size": 200_000,
                            }
                        ],
                    },
                }
            }
        }
        mock_client = MagicMock()
        mock_client.get = AsyncMock(return_value=mock_resp)
        res = await _search_wikimedia_commons_videos("espresso pour", client=mock_client)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["source"], "wikimedia_video")
        self.assertTrue(res[0]["url"].endswith(".webm"))

    async def test_kinetic_audio_events_and_broll_hash_deduplication(self) -> None:
        from app.video_agent import director
        from app.video_agent.audio_engine import plan_kinetic_audio_events
        from app.video_agent.audio_vault import save_vault_index
        from app.video_agent.broll_harvester import hunt_broll_for_query
        from app.video_agent.schemas import BeatMapSpec

        bm = BeatMapSpec(bpm=120.0, beatFrames=list(range(0, 960, 15)), dropFrame=240)
        b_coffee = CreativeBrief(
            subject_type="product",
            product_name="Aether Brew",
            one_line_pitch="Умная кофеварка точного пролива",
            aspect_ratio="16:9",
            language="ru",
        )
        sb = await director.plan_freeform_storyboard(
            b_coffee, beat_map=bm, bar_frames=list(range(0, 960, 60)), job_id="t_kin_sfx"
        )
        catalog = {
            "soft_whoosh": {
                "file": "sfx/launch_clean/soft_whoosh/soft_whoosh_01.wav",
                "peak_offset_frames": 6,
                "duration_sec": 0.5,
            },
            "clean_sub": {
                "file": "sfx/launch_clean/clean_sub/clean_sub_01.wav",
                "peak_offset_frames": 3,
                "duration_sec": 0.4,
            },
            "ui_click": {
                "file": "sfx/launch_clean/ui_click/ui_click_01.wav",
                "peak_offset_frames": 1,
                "duration_sec": 0.1,
            },
            "gentle_rise": {
                "file": "sfx/launch_clean/gentle_rise/gentle_rise_01.wav",
                "peak_offset_frames": 20,
                "duration_sec": 1.0,
            },
        }
        cues = plan_kinetic_audio_events(sb, catalog, fps=30)
        self.assertGreaterEqual(len(cues), 12)
        for c in cues:
            self.assertEqual(c.from_frame, max(0, c.event_frame - c.peak_offset_frames))
            self.assertLessEqual(c.volume, 0.45)

        # Verify SHA-256 + URL deduplication rejects identical cached bytes under two different queries
        with tempfile.TemporaryDirectory() as tmp_d:
            root = Path(tmp_d)
            v_dir = root / "vault"
            p_dir = root / "public"
            (v_dir / "broll").mkdir(parents=True)
            p_dir.mkdir(parents=True)
            dup_clip = v_dir / "broll" / "same_clip.mp4"
            dup_clip.write_bytes(b"FAKE_MP4_BYTES_" * 1500)

            from app.video_agent.broll_harvester import _file_sha256, _query_key

            q1 = "coffee beans roast"
            q2 = "espresso crema pour"
            clip_hash = _file_sha256(dup_clip)
            save_vault_index(
                {
                    "broll": {
                        _query_key(q1, "16:9"): {
                            "query": q1,
                            "mediaType": "video",
                            "path": str(dup_clip),
                            "source_url": "https://cdn.example.com/same.mp4",
                            "content_hash": clip_hash,
                            "source": "pixabay_video",
                        },
                        _query_key(q2, "16:9"): {
                            "query": q2,
                            "mediaType": "video",
                            "path": str(dup_clip),
                            "source_url": "https://cdn.example.com/same.mp4",
                            "content_hash": clip_hash,
                            "source": "pixabay_video",
                        },
                    }
                },
                v_dir,
            )
            ex_files: set[str] = set()
            ex_urls: set[str] = set()
            ex_hashes: set[str] = set()
            h1 = await hunt_broll_for_query(
                q1,
                public_dir=p_dir,
                vault_dir=v_dir,
                exclude_files=ex_files,
                exclude_urls=ex_urls,
                exclude_hashes=ex_hashes,
            )
            self.assertIsNotNone(h1)
            h2 = await hunt_broll_for_query(
                q2,
                public_dir=p_dir,
                vault_dir=v_dir,
                exclude_files=ex_files,
                exclude_urls=ex_urls,
                exclude_hashes=ex_hashes,
            )
            self.assertIsNone(h2)

    async def test_four_kinetic_profiles_verified_metrics_and_user_media(self) -> None:
        from app.video_agent import director
        from app.video_agent.intake import build_creative_plan
        from app.video_agent.schemas import BeatMapSpec

        bm = BeatMapSpec(bpm=120.0, beatFrames=list(range(0, 960, 15)), dropFrame=240)
        bars = list(range(0, 960, 60))

        brief_metrics = CreativeBrief(
            subject_type="product",
            product_name="Knowly Engine",
            one_line_pitch="Платформа автоматического обучения",
            verified_metrics=[
                {"value": "99.8", "suffix": "%", "label": "точности"},
                {"value": "14", "suffix": " мс", "label": "отклик"},
            ],
            key_features=["Адаптивные планы", "Живая проверка"],
            aspect_ratio="9:16",
            language="ru",
        )
        sb_metrics = await director.plan_freeform_storyboard(
            brief_metrics,
            beat_map=bm,
            bar_frames=bars,
            approved_plan=build_creative_plan(brief_metrics),
            memory_history=[
                {"kinetic_profile": "apple_kinetic_burp"},
                {"kinetic_profile": "openai_editorial_kinetic"},
            ],
            job_id="t_v6_metrics",
        )
        self.assertEqual(sb_metrics.story_arc, "metric_impact_launch")
        self.assertIn("MetricCounterPunch", [s.kinetic_primitive for s in sb_metrics.scenes])

        brief_ui = CreativeBrief(
            subject_type="product",
            product_name="Knowly Studio",
            one_line_pitch="Интерфейс генерации уроков",
            aspect_ratio="16:9",
            language="ru",
        )
        sb_ui = await director.plan_freeform_storyboard(
            brief_ui,
            beat_map=bm,
            bar_frames=bars,
            user_logo_file="user_media/test/logo.png",
            user_ui_media_file="user_media/test/ui_demo.png",
            user_ui_media_kind="image",
            memory_history=[
                {"kinetic_profile": "apple_kinetic_burp"},
                {"kinetic_profile": "metric_impact_launch"},
            ],
            job_id="t_v6_ui",
        )
        self.assertEqual(sb_ui.story_arc, "showcase_velocity_cut")
        self.assertIn("ProductFrameTilt", [s.kinetic_primitive for s in sb_ui.scenes])
        self.assertEqual(sb_ui.scenes[-1].kinetic_primitive, "LogoLockupFinale")

    async def test_deterministic_kinetic_qa_fixer_repairs_clipping_and_contrast(self) -> None:
        from app.video_agent import director, scene_coder
        from app.video_agent.schemas import BeatMapSpec

        bm = BeatMapSpec(bpm=120.0, beatFrames=list(range(0, 960, 15)), dropFrame=240)
        brief = CreativeBrief(
            subject_type="product",
            product_name="Veloce",
            one_line_pitch="Редактор презентаций нового поколения",
            aspect_ratio="16:9",
            language="ru",
        )
        job_id = "t_v6_qa_fix"
        sb = await director.plan_freeform_storyboard(
            brief, beat_map=bm, bar_frames=list(range(0, 960, 60)), job_id=job_id
        )
        # Ensure we have an accent scene and a long-headline scene to test fixes on
        sb.scenes[0].headline = "Очень длинный заголовок который может обрезаться"
        sb.scenes[1].surface_mode = "accent"

        manifest = await scene_coder.generate_bespoke_job_code(
            sb,
            [],
            "music/obsidian_minimal_tech.wav",
            [],
            {"display": "Manrope", "body": "Inter", "accent": "Manrope"},
            width=1920,
            height=1080,
            fps=30,
            aspect_ratio="16:9",
        )
        job_dir = Path(manifest.generated_dir)
        try:
            ok1 = await scene_coder.apply_deterministic_kinetic_qa_fix(
                job_dir,
                1,
                "Headline text clipped near frame boundary",
                sb,
                music_file="music/obsidian_minimal_tech.wav",
                shorter_headline="Точный ритм монтажа",
            )
            self.assertTrue(ok1)
            self.assertLessEqual(len(sb.scenes[0].headline.split()), 4)

            ok2 = await scene_coder.apply_deterministic_kinetic_qa_fix(
                job_dir,
                2,
                "Low contrast unreadable dark ink on accent surface",
                sb,
                music_file="music/obsidian_minimal_tech.wav",
            )
            self.assertTrue(ok2)
            self.assertEqual(sb.scenes[1].surface_mode, "dark")
            self.assertEqual(scene_coder.lint_generated_tsx(job_dir), [])
        finally:
            import shutil

            shutil.rmtree(job_dir, ignore_errors=True)

    async def test_portrait_9x16_and_voiceover_ducking_codegen_tsc(self) -> None:
        from app.video_agent import director, scene_coder
        from app.video_agent.schemas import BeatMapSpec

        bm = BeatMapSpec(bpm=120.0, beatFrames=list(range(0, 960, 15)), dropFrame=240)
        brief = CreativeBrief(
            subject_type="product",
            product_name="Pulse AI",
            one_line_pitch="Голосовой тренажёр для учёбы",
            verified_metrics=[{"value": "3", "suffix": "x", "label": "быстрее"}],
            aspect_ratio="9:16",
            language="ru",
        )
        job_id = "t_v6_portrait_vo"
        sb = await director.plan_freeform_storyboard(
            brief,
            beat_map=bm,
            bar_frames=list(range(0, 960, 60)),
            user_logo_file="user_media/test/logo.png",
            user_ui_media_file="user_media/test/ui.png",
            user_ui_media_kind="image",
            job_id=job_id,
        )
        manifest = await scene_coder.generate_bespoke_job_code(
            sb,
            [],
            "music/obsidian_minimal_tech.wav",
            [],
            {"display": "Manrope", "body": "Inter", "accent": "Manrope"},
            width=1080,
            height=1920,
            fps=30,
            aspect_ratio="9:16",
            voiceover_file="voiceover/test_vo.wav",
            voiceover_duration_sec=14.2,
            user_logo_file="user_media/test/logo.png",
            user_ui_media_file="user_media/test/ui.png",
            user_ui_media_kind="image",
        )
        job_dir = Path(manifest.generated_dir)
        try:
            self.assertEqual(manifest.width, 1080)
            self.assertEqual(manifest.height, 1920)
            self.assertEqual(manifest.voiceover_file, "voiceover/test_vo.wav")
            self.assertEqual(scene_coder.lint_generated_tsx(job_dir), [])
            comp_src = (job_dir / "Composition.tsx").read_text(encoding="utf-8")
            self.assertIn("HAS_VOICEOVER = true", comp_src)
            self.assertIn("voDuck", comp_src)
            self.assertIn("0.28", comp_src)
            self.assertIn("voiceover/test_vo.wav", comp_src)
        finally:
            import shutil

            shutil.rmtree(job_dir, ignore_errors=True)

    async def test_patch_rendered_video_scene_single_scene_update(self) -> None:
        from unittest.mock import AsyncMock, patch

        from app.video_agent import director, pipeline, scene_coder
        from app.video_agent.schemas import BeatMapSpec, VisionQaReport

        bm = BeatMapSpec(bpm=120.0, beatFrames=list(range(0, 960, 15)), dropFrame=240)
        brief = CreativeBrief(
            subject_type="product",
            product_name="Nova",
            one_line_pitch="Ассистент для студентов",
            aspect_ratio="16:9",
            language="ru",
        )
        job_id = "t_v6_patch_scene"
        sb = await director.plan_freeform_storyboard(
            brief, beat_map=bm, bar_frames=list(range(0, 960, 60)), job_id=job_id
        )
        manifest = await scene_coder.generate_bespoke_job_code(
            sb,
            [],
            "music/obsidian_minimal_tech.wav",
            [],
            {"display": "Manrope", "body": "Inter", "accent": "Manrope"},
            width=1920,
            height=1080,
            fps=30,
            aspect_ratio="16:9",
        )
        job_dir = Path(manifest.generated_dir)
        with tempfile.TemporaryDirectory() as tmp_d:
            tmp_path = Path(tmp_d)
            m_path = tmp_path / f"{job_id}.manifest.json"
            m_path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
            out_mp4 = tmp_path / "patched.mp4"

            def _fake_render(_manifest, target_mp4: Path, **_kw):
                target_mp4.write_bytes(b"FAKE_PATCHED_MP4")
                return {
                    "duration_sec": 22.5,
                    "width": 1920,
                    "height": 1080,
                    "fps": 30.0,
                    "vcodec": "h264",
                    "pix_fmt": "yuv420p",
                    "has_audio": True,
                    "acodec": "aac",
                }

            fake_qa = AsyncMock(
                return_value=(
                    tmp_path / "sheet.png",
                    VisionQaReport(passed=True, summary="ok"),
                    {"passed": True},
                    1,
                    tmp_path / "entry.js",
                )
            )
            fake_sync = AsyncMock(return_value={"sfx": {}, "music_file": manifest.music_file})

            try:
                with (
                    patch.object(pipeline, "sync_audio_to_remotion_public", fake_sync),
                    patch.object(
                        pipeline, "bundle_bespoke_entry", return_value=tmp_path / "entry.js"
                    ),
                    patch.object(pipeline, "run_bespoke_vision_qa_loop", fake_qa),
                    patch.object(pipeline, "render_bespoke_final_mp4", side_effect=_fake_render),
                ):
                    rep, mp4_bytes = await pipeline.patch_rendered_video_scene(
                        m_path,
                        2,
                        new_headline="Новый точный ритм",
                        new_subline="Проверено в деле",
                        output_mp4=out_mp4,
                    )
                self.assertEqual(mp4_bytes, b"FAKE_PATCHED_MP4")
                self.assertEqual(rep.width, 1920)
                updated = pipeline.BespokeRenderManifest.model_validate_json(
                    m_path.read_text(encoding="utf-8")
                )
                self.assertEqual(updated.storyboard.scenes[1].headline, "Новый точный ритм")
                self.assertEqual(updated.storyboard.scenes[1].subline, "Проверено в деле")
            finally:
                import shutil

                shutil.rmtree(job_dir, ignore_errors=True)
                shutil.rmtree(
                    pipeline.REMOTION_STUDIO_DIR / "out" / f"{job_id}_patch",
                    ignore_errors=True,
                )

    async def test_pixabay_prefers_medium_over_oversized_large(self) -> None:
        from unittest.mock import AsyncMock, MagicMock

        from app.video_agent.broll_harvester import _search_pixabay_videos

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "hits": [
                {
                    "tags": "audio studio recording",
                    "videos": {
                        "large": {
                            "url": "https://cdn.pixabay.com/huge_4k.mp4",
                            "width": 3840,
                            "height": 2160,
                            "size": 32_000_000,
                        },
                        "medium": {
                            "url": "https://cdn.pixabay.com/clean_hd.mp4",
                            "width": 1280,
                            "height": 720,
                            "size": 4_000_000,
                        },
                    },
                },
                {
                    "tags": "podcast mixer",
                    "videos": {
                        "large": {
                            "url": "https://cdn.pixabay.com/oversized_only.mp4",
                            "width": 3840,
                            "height": 2160,
                            "size": 28_000_000,
                        },
                        "medium": {
                            "url": "https://cdn.pixabay.com/too_small.mp4",
                            "width": 640,
                            "height": 360,
                            "size": 800_000,
                        },
                        "small": {
                            "url": "https://cdn.pixabay.com/vertical_small.mp4",
                            "width": 720,
                            "height": 1280,
                            "size": 1_800_000,
                        },
                    },
                },
            ]
        }
        mock_client = MagicMock()
        mock_client.get = AsyncMock(return_value=mock_resp)
        cands = await _search_pixabay_videos(
            "podcast studio", api_key="k", aspect_ratio="9:16", client=mock_client
        )
        urls = [c["url"] for c in cands]
        self.assertIn("https://cdn.pixabay.com/clean_hd.mp4", urls)
        self.assertIn("https://cdn.pixabay.com/vertical_small.mp4", urls)
        self.assertNotIn("https://cdn.pixabay.com/oversized_only.mp4", urls)

    async def test_scene_patch_parser_last_render_db_and_orchestrator_post_edit_gate(self) -> None:
        from unittest.mock import AsyncMock, patch

        from app.video_agent import pipeline
        from app.video_agent.schemas import RenderOutputReport

        p_hl = intake.parse_video_scene_patch_request(
            'замени текст в 4-й сцене на "Точный звук"', max_scenes=8
        )
        self.assertIsNotNone(p_hl)
        self.assertEqual(p_hl.scene_index, 4)
        self.assertEqual(p_hl.new_headline, "Точный звук")

        p_bg = intake.parse_video_scene_patch_request(
            "поменяй фон в 3 сцене на studio microphone close up", max_scenes=8
        )
        self.assertIsNotNone(p_bg)
        self.assertEqual(p_bg.scene_index, 3)
        self.assertEqual(p_bg.new_broll_query, "studio microphone close up")

        p_sub = intake.parse_video_scene_patch_request(
            "измени подзаголовок в 2-й сцене на Проверено в студии", max_scenes=8
        )
        self.assertIsNotNone(p_sub)
        self.assertEqual(p_sub.scene_index, 2)
        self.assertEqual(p_sub.new_subline, "Проверено в студии")

        self.assertIsNone(intake.parse_video_scene_patch_request("сцена 99: тест", max_scenes=8))
        self.assertIsNone(intake.parse_video_scene_patch_request("привет как дела", max_scenes=8))

        with tempfile.TemporaryDirectory() as tmp_d:
            m_path = Path(tmp_d) / "test.manifest.json"
            m_path.write_text("{}", encoding="utf-8")
            uid = "u_post_edit_test"
            intake.save_last_rendered_video(
                uid,
                manifest_path=str(m_path),
                product_name="Lumen Audio",
                aspect_ratio="9:16",
                scenes=[
                    {"index": 1, "headline": "Старт", "subline": "", "primitive": "ZDepthSlamIn"},
                    {
                        "index": 2,
                        "headline": "99.8%",
                        "subline": "Чистота",
                        "primitive": "MetricCounterPunch",
                    },
                ],
            )
            loaded = intake.get_last_rendered_video(uid)
            self.assertIsNotNone(loaded)
            menu_html = intake.format_rendered_scenes_menu(loaded)
            self.assertIn("Lumen Audio", menu_html)
            self.assertIn("<b>2.</b> 99.8%", menu_html)

            fake_rep = RenderOutputReport(
                job_id="patched_1",
                mp4_path=str(Path(tmp_d) / "out.mp4"),
                props_path=str(m_path),
                duration_sec=24.0,
                width=1080,
                height=1920,
                fps=30.0,
                vcodec="h264",
                pix_fmt="yuv420p",
                has_audio=True,
                acodec="aac",
                file_size_bytes=12,
                qa_iterations=1,
            )
            fake_patch = AsyncMock(return_value=(fake_rep, b"PATCHED_MP4_BYTES"))
            with patch.object(pipeline, "patch_rendered_video_scene", fake_patch):
                res = await brain_orchestrator.process_user_request(
                    text='замени текст во 2-й сцене на "Чистый студийный звук"',
                    user_id=uid,
                )
            fake_patch.assert_awaited_once()
            self.assertEqual(res.file_bytes, b"PATCHED_MP4_BYTES")
            self.assertIn("Сцена #2", res.text)
            self.assertIn("video_edit_scenes", str(res.reply_markup))


if __name__ == "__main__":
    unittest.main()
