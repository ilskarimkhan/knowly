"""Phase 2 tests: Video schema, procedural audio, scene renderer, and Video Orchestrator E2E."""

from __future__ import annotations

import io
import os
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from app import (
    artifact_store,
    ffmpeg_engine,
    session_context,
    video_audio_assets,
    video_orchestrator,
    video_scene_renderer,
    video_schema,
)


class VideoSchemaAndIntentTests(unittest.TestCase):
    def test_all_eight_styles_validate_and_scene_ids_normalize(self) -> None:
        self.assertEqual(
            set(video_schema.STYLE_DEFAULTS.keys()),
            {
                "educational",
                "breakdown",
                "informative",
                "story",
                "motion_graphics",
                "ad",
                "launch_video",
                "entertainment",
            },
        )
        for style_name, defaults in video_schema.STYLE_DEFAULTS.items():
            spec = video_schema.VideoProjectSpec(
                title=f"Тест {style_name}",
                style=style_name,  # type: ignore[arg-type]
                aspect_ratio=defaults["aspect_ratio"],
                bgm_mood=defaults["bgm_mood"],
                subtitle_style=defaults["subtitle_style"],
                palette_theme=defaults["palette_theme"],
                scenes=[
                    video_schema.VideoSceneSpec(narration_text="Первая сцена ролика."),
                    video_schema.VideoSceneSpec(narration_text="Вторая сцена ролика."),
                ],
            )
            self.assertEqual([s.scene_id for s in spec.scenes], ["s1", "s2"])
            self.assertEqual(spec.topic, f"Тест {style_name}")

    def test_detect_video_intent_defaults_and_dimensions(self) -> None:
        d_edu = video_schema.detect_video_intent_defaults("Сделай обучающее видео про фотосинтез")
        self.assertEqual(d_edu["style"], "educational")
        self.assertEqual(d_edu["aspect_ratio"], "16:9")
        self.assertEqual(d_edu["language"], "ru")

        d_reels = video_schema.detect_video_intent_defaults(
            "Сделай рекламный ролик для Reels про наш курс"
        )
        self.assertEqual(d_reels["style"], "ad")
        self.assertEqual(d_reels["aspect_ratio"], "9:16")

        d_manim = video_schema.detect_video_intent_defaults(
            "Create a Manim animation motion graphics video about Fourier transforms"
        )
        self.assertEqual(d_manim["style"], "motion_graphics")
        self.assertEqual(d_manim["language"], "en")

        d_launch = video_schema.detect_video_intent_defaults("Launch video for Knowly AI 2.0")
        self.assertEqual(d_launch["style"], "launch_video")

        d_story = video_schema.detect_video_intent_defaults("История открытия пенициллина")
        self.assertEqual(d_story["style"], "story")

        d_bd = video_schema.detect_video_intent_defaults("Разбор решения задачи на закон Ома")
        self.assertEqual(d_bd["style"], "breakdown")

        self.assertEqual(video_schema.resolve_dimensions("16:9", "hd"), (1920, 1080))
        self.assertEqual(video_schema.resolve_dimensions("16:9", "fast"), (1280, 720))
        self.assertEqual(video_schema.resolve_dimensions("9:16", "hd"), (1080, 1920))
        self.assertEqual(video_schema.resolve_dimensions("9:16", "720p"), (720, 1280))


class ProceduralAudioAssetsTests(unittest.TestCase):
    def test_generate_procedural_bgm_and_sfx(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            for mood in ("calm_academic", "upbeat_tech", "energetic_promo"):
                out = root / f"{mood}.wav"
                video_audio_assets.generate_procedural_bgm_wav(out, mood=mood, duration_sec=4.5)
                info = ffmpeg_engine.probe_media(out)
                self.assertTrue(info.has_audio)
                self.assertEqual(info.sample_rate, 44100)
                self.assertEqual(info.channels, 2)
                self.assertGreaterEqual(info.duration_ms, 4300)

            sfx = root / "whoosh.wav"
            video_audio_assets.generate_transition_sfx_wav(sfx, kind="chime", duration_sec=0.35)
            sfx_info = ffmpeg_engine.probe_media(sfx)
            self.assertTrue(sfx_info.has_audio)
            self.assertGreaterEqual(sfx_info.duration_ms, 300)


class VideoSceneRendererTests(unittest.TestCase):
    def test_build_scene_html_all_svg_diagrams_katex_and_xss_escape(self) -> None:
        pal = video_schema.VIDEO_PALETTES["dark_editorial"]
        for dtype in ("flow", "cycle", "compare", "timeline", "metric_cards", "axes"):
            sc = video_schema.VideoSceneSpec(
                scene_id=f"d_{dtype}",
                role="diagram",
                title="Диаграмма <script>alert(1)</script>",
                narration_text="Тестовый текст",
                visual_mode="motion_svg",
                svg_diagram_type=dtype,
                svg_nodes=["Шаг 1: Вход", "Шаг 2: Процесс", "Шаг 3: Выход"],
                formula_latex=r"E = mc^2",
            )
            html_doc = video_scene_renderer.build_scene_html(
                sc,
                pal,
                width=1280,
                height=720,
                scene_index=0,
                total_scenes=3,
                reveal_stage=2,
            )
            self.assertIn("<svg", html_doc)
            self.assertNotIn("<script>alert(1)</script>", html_doc)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html_doc)
            self.assertIn("$$E = mc^2$$", html_doc)

        # Vertical safe-zone check
        vert_sc = video_schema.VideoSceneSpec(
            scene_id="v1",
            title="Вертикальный кадр",
            narration_text="Короткий рилс",
            on_screen_points=["Первый факт", "Второй факт"],
        )
        vert_html = video_scene_renderer.build_scene_html(
            vert_sc,
            video_schema.VIDEO_PALETTES["promo_vibrant"],
            width=1080,
            height=1920,
            scene_index=0,
            total_scenes=2,
        )
        self.assertIn("422px", vert_html)

    def test_pillow_fallback_png_dimensions(self) -> None:
        sc = video_schema.VideoSceneSpec(
            scene_id="p1",
            title="Закон сохранения энергии",
            narration_text="Полная энергия замкнутой системы сохраняется.",
            on_screen_points=["Кинетическая энергия", "Потенциальная энергия"],
            formula_latex=r"E = E_k + E_p = const",
        )
        for w, h in ((1280, 720), (720, 1280)):
            png_bytes = video_scene_renderer.render_scene_pillow_png(
                sc,
                video_schema.VIDEO_PALETTES["academic_light"],
                width=w,
                height=h,
                scene_index=0,
                total_scenes=3,
            )
            with Image.open(io.BytesIO(png_bytes)) as im:
                self.assertEqual(im.size, (w, h))


class VideoOrchestratorE2ETests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_env = {
            "KNOWLY_DB": os.environ.get("KNOWLY_DB"),
            "KNOWLY_ARTIFACTS_DIR": os.environ.get("KNOWLY_ARTIFACTS_DIR"),
            "KNOWLY_OFFLINE": os.environ.get("KNOWLY_OFFLINE"),
            "KNOWLY_DISABLE_PLAYWRIGHT_VIDEO": os.environ.get("KNOWLY_DISABLE_PLAYWRIGHT_VIDEO"),
        }
        os.environ["KNOWLY_DB"] = str(Path(self._tmp.name) / "knowly_video_test.db")
        os.environ["KNOWLY_ARTIFACTS_DIR"] = str(Path(self._tmp.name) / "artifacts")
        os.environ["KNOWLY_OFFLINE"] = "1"
        session_context.clear_session_cache()

    def tearDown(self) -> None:
        session_context.clear_session_cache()
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    async def test_educational_16_9_e2e_and_dirty_node_reuse(self) -> None:
        spec_v1 = video_schema.VideoProjectSpec(
            title="Механическая работа и мощность",
            topic="Физика: работа и мощность",
            style="educational",
            aspect_ratio="16:9",
            language="ru",
            bgm_mood="calm_academic",
            subtitle_style="clean_modern",
            crossfade_sec=0.25,
            fps=20,
            scenes=[
                video_schema.VideoSceneSpec(
                    scene_id="s1",
                    role="intro",
                    title="Что такое механическая работа",
                    narration_text="Механическая работа равна произведению силы на путь.",
                    pause_after_ms=250,
                    visual_mode="motion_slide",
                    on_screen_points=["Сила действует вдоль пути", "Измеряется в джоулях"],
                    formula_latex=r"A = F \cdot s",
                ),
                video_schema.VideoSceneSpec(
                    scene_id="s2",
                    role="diagram",
                    title="Этапы расчёта",
                    narration_text="Сначала определяем силу, затем измеряем перемещение тела.",
                    pause_after_ms=250,
                    visual_mode="motion_svg",
                    svg_diagram_type="flow",
                    svg_nodes=["Определить силу F", "Измерить путь s", "Найти работу A"],
                ),
                video_schema.VideoSceneSpec(
                    scene_id="s3",
                    role="chart",
                    title="Сравнение мощности",
                    narration_text="Сравним мощность разных двигателей наглядно на графике.",
                    pause_after_ms=200,
                    visual_mode="data_chart",
                    chart_data=video_schema.VideoChartData(
                        chart_type="bar",
                        title="Мощность (кВт)",
                        labels=["Электросамокат", "Легковой авто", "Электровоз"],
                        values=[0.5, 90.0, 4200.0],
                        unit="кВт",
                    ),
                ),
            ],
        )

        res1 = await video_orchestrator.generate_video_artifact(
            "Видео по физике: механическая работа",
            user_id="video_tester",
            spec=spec_v1,
            quality="fast",
        )
        self.assertEqual(res1.version_num, 1)
        self.assertTrue(res1.qa_report["passed"], res1.qa_report)
        self.assertEqual(res1.width, 1280)
        self.assertEqual(res1.height, 720)
        self.assertTrue(Path(res1.output_path).is_file())
        self.assertTrue(Path(res1.subtitles_srt_path).is_file())
        self.assertTrue(Path(res1.subtitles_ass_path).is_file())
        self.assertEqual(res1.reused_nodes, [])

        stored_v1 = artifact_store.get_artifact(res1.artifact_id, user_id="video_tester")
        self.assertIsNotNone(stored_v1)
        self.assertEqual(stored_v1.current_version, 1)

        # Edit ONLY scene s2 and re-run through existing_artifact_id
        spec_v2 = spec_v1.model_copy(deep=True)
        spec_v2.scenes[1].title = "Новый алгоритм расчёта работы"
        spec_v2.scenes[1].narration_text = "Умножаем модуль силы на пройденный путь и косинус угла."
        spec_v2.scenes[1].svg_nodes = ["Сила F", "Путь s", "Угол альфа", "Работа A"]

        res2 = await video_orchestrator.generate_video_artifact(
            user_id="video_tester",
            spec=spec_v2,
            quality="fast",
            existing_artifact_id=res1.artifact_id,
            edit_instruction="Переделай вторую сцену",
        )
        self.assertEqual(res2.artifact_id, res1.artifact_id)
        self.assertEqual(res2.version_num, 2)
        self.assertTrue(res2.qa_report["passed"], res2.qa_report)
        self.assertIn("audio:s1", res2.reused_nodes)
        self.assertIn("visual:s1", res2.reused_nodes)
        self.assertIn("audio:s3", res2.reused_nodes)
        self.assertIn("visual:s3", res2.reused_nodes)
        self.assertNotIn("audio:s2", res2.reused_nodes)
        self.assertNotIn("visual:s2", res2.reused_nodes)

    async def test_vertical_9_16_promo_e2e(self) -> None:
        spec_916 = video_schema.VideoProjectSpec(
            title="Knowly Reels Анонс",
            style="ad",
            aspect_ratio="9:16",
            language="ru",
            bgm_mood="energetic_promo",
            subtitle_style="bold_reels",
            palette_theme="promo_vibrant",
            fps=20,
            scenes=[
                video_schema.VideoSceneSpec(
                    scene_id="hook",
                    role="hook",
                    title="Учись в 3 раза быстрее",
                    narration_text="Конспекты, презентации и видео за пару минут!",
                    pause_after_ms=200,
                    visual_mode="motion_slide",
                    on_screen_points=["Чёткие схемы", "Пошаговый разбор"],
                ),
                video_schema.VideoSceneSpec(
                    scene_id="cta",
                    role="cta",
                    title="Попробуй прямо сейчас",
                    narration_text="Запусти Knowly и создай свой первый урок сегодня.",
                    pause_after_ms=200,
                    visual_mode="motion_svg",
                    svg_diagram_type="metric_cards",
                    svg_nodes=["16:9 & 9:16 : Форматы видео", "AI + Fact Check : Точность"],
                ),
            ],
        )

        res = await video_orchestrator.generate_video_artifact(
            "Рекламный ролик 9:16 для Knowly",
            user_id="reels_tester",
            spec=spec_916,
            quality="fast",
        )
        self.assertTrue(res.qa_report["passed"], res.qa_report)
        self.assertEqual(res.width, 720)
        self.assertEqual(res.height, 1280)
        self.assertEqual(res.aspect_ratio, "9:16")


if __name__ == "__main__":
    unittest.main()
