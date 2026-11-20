"""tests/test_multi_agent_and_rich_presentation.py - Unit test suite for Multi-Agent Collaboration and Rich Presentations."""

import unittest

import pptx

from app.agentic_engine import (
    MultiAgentCollaborativePipeline,
    get_default_engine,
)
from app.presentation_generator import (
    add_slide_header,
    add_split_web_image_slide,
    export_presentation_pdf,
    get_subject_palette,
)
from app.universal_plugins import (
    GitHubPlugin,
    GoogleWorkspacePlugin,
    NotionPlugin,
)


class TestMultiAgentAndRichPresentation(unittest.IsolatedAsyncioTestCase):
    async def test_multi_agent_collaborative_pipeline_execution(self):
        engine = get_default_engine()
        pipeline = MultiAgentCollaborativePipeline(engine)

        statuses = []

        async def record_status(msg: str):
            statuses.append(msg)

        res = await pipeline.execute(
            query="исследуй тему искусственный интеллект в медицине в pdf",
            user_id="test_user",
            on_status=record_status,
        )

        self.assertIsNotNone(res)
        self.assertIn("Knowly Multi-Agent Collaboration", res.text)
        self.assertIn("Архитектор", res.text)
        self.assertIn("Ресерчер", res.text)
        self.assertIn("Критик", res.text)
        self.assertIn("Синтезатор", res.text)

        # Verify status updates were emitted
        self.assertTrue(any("Архитектор" in s for s in statuses))
        self.assertTrue(any("Ресерчер" in s for s in statuses))
        self.assertTrue(any("Критик" in s for s in statuses))
        self.assertTrue(any("Синтезатор" in s for s in statuses))

    def test_split_image_slide_graceful_fallback_never_empty(self):
        prs = pptx.Presentation()
        prs.slide_width = pptx.util.Inches(13.333)
        prs.slide_height = pptx.util.Inches(7.5)

        palette = get_subject_palette("Биология")

        # Call with empty bytes: must NOT crash and must create a rich vector fallback card!
        add_split_web_image_slide(
            prs=prs,
            title="Строение хлоропласта и тилакоидов",
            image_bytes=b"",  # Empty bytes
            points=["Мембрана тилакоидов", "Строма и рибосомы", "Граны хлоропласта"],
            image_caption="Схема клетки",
            subject="Биология",
            palette=palette,
        )

        slide = prs.slides[0]
        # Shapes must include header and either a generated picture or a fallback vector card
        self.assertGreater(len(slide.shapes), 3)

        texts = [
            shape.text_frame.text
            for shape in slide.shapes
            if hasattr(shape, "text_frame") and shape.text_frame.text
        ]
        has_picture = any(
            shape.shape_type == pptx.enum.shapes.MSO_SHAPE_TYPE.PICTURE for shape in slide.shapes
        )
        has_fallback_text = any("СТРУКТУРА" in t or "Концептуальная схема" in t for t in texts)
        self.assertTrue(has_picture or has_fallback_text)

    def test_slide_header_dynamic_font_scaling(self):
        prs = pptx.Presentation()
        prs.slide_width = pptx.util.Inches(13.333)
        prs.slide_height = pptx.util.Inches(7.5)
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        palette = get_subject_palette("Физика")

        # Extremely long title
        long_title = "Исследование сверхпроводимости при высоких давлениях и квантовых фазовых переходов в кристаллах"
        add_slide_header(
            slide=slide,
            title=long_title,
            subtitle="Теоретический анализ",
            subject="Физика",
            palette=palette,
        )

        # Find title shape
        title_shape = None
        for s in slide.shapes:
            if hasattr(s, "text_frame") and long_title[:20] in s.text_frame.text:
                title_shape = s
                break

        self.assertIsNotNone(title_shape)
        # Font size for title > 60 chars should be scaled down to Pt(17)
        font_size = title_shape.text_frame.paragraphs[0].font.size.pt
        self.assertEqual(font_size, 17)

    def test_export_presentation_pdf_renders_image_slides(self):
        deck = {
            "title": "Фотосинтез и клеточное дыхание",
            "subject": "Биология",
            "slides": [
                {"slide_type": "cover", "title": "Фотосинтез", "subtitle": "Клеточные процессы"},
                {
                    "slide_type": "split_image",
                    "title": "Световая фаза",
                    "points": ["Фотолиз воды", "Синтез АТФ"],
                    "image_bytes": b"fake_png_header",
                },
                {"slide_type": "conclusions", "title": "Итоги", "points": ["Биосферный баланс"]},
            ],
        }

        # export_presentation_pdf must produce valid PDF bytes
        pdf_bytes = export_presentation_pdf(deck)
        self.assertIsNotNone(pdf_bytes)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))

    async def test_github_plugin_new_tools(self):
        plugin = GitHubPlugin()
        tools = {t.name: t for t in plugin.get_tools()}
        self.assertIn("github_analyze_pr", tools)
        self.assertIn("github_get_repo_summary", tools)

        # Test PR analysis
        res_pr = await plugin.execute_tool(
            "github_analyze_pr",
            {"repo": "octocat/Hello-World", "pull_number": 42},
        )
        self.assertIn("Анализ PR #42", res_pr.content[0]["text"])

        # Test Repo Summary
        res_sum = await plugin.execute_tool(
            "github_get_repo_summary",
            {"repo": "octocat/Hello-World"},
        )
        self.assertIn("Сводка по репозиторию", res_sum.content[0]["text"])

    async def test_google_workspace_plugin_tools(self):
        plugin = GoogleWorkspacePlugin()
        tools = {t.name: t for t in plugin.get_tools()}
        self.assertIn("google_docs_create", tools)
        self.assertIn("gmail_create_draft", tools)
        self.assertIn("google_calendar_create_event", tools)

        # Test calendar event creation
        res_cal = await plugin.execute_tool(
            "google_calendar_create_event",
            {
                "title": "Подготовка к экзамену",
                "start_time": "2026-11-21T10:00:00",
                "duration_minutes": 90,
            },
        )
        self.assertIn("Подготовка к экзамену", res_cal.content[0]["text"])

    async def test_notion_plugin_tools(self):
        plugin = NotionPlugin()
        res_notion = await plugin.execute_tool(
            "notion_create_study_page",
            {"title": "Конспект по биологии", "content_markdown": "# Фотосинтез\nТекст..."},
        )
        self.assertIn("Конспект по биологии", res_notion.content[0]["text"])


if __name__ == "__main__":
    unittest.main()
