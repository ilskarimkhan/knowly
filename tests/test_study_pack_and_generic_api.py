"""tests/test_study_pack_and_generic_api.py - Unit tests for Study Pack Bundle and Universal API Plugin."""

import io
import unittest
import zipfile

from app.agentic_engine import GenerateStudyArtifactTool
from app.reflex_gate import IntentType, extract_deterministic_intent
from app.study_pack import build_study_pack_bundle
from app.universal_plugins import GenericAPIPlugin, global_plugin_registry


class TestStudyPackAndGenericAPI(unittest.IsolatedAsyncioTestCase):
    async def test_build_study_pack_bundle_creates_valid_zip(self):
        """Verifies that Study Pack builds a full ZIP with all 5 premium formats + README."""
        res = await build_study_pack_bundle("Закон Кулона", subject="Физика")

        self.assertTrue(res.zip_filename.endswith(".zip"))
        self.assertGreater(len(res.zip_bytes), 50_000)
        self.assertIn("Закон Кулона", res.summary_text)

        # Inspect ZIP archive contents
        with zipfile.ZipFile(io.BytesIO(res.zip_bytes), "r") as zf:
            namelist = zf.namelist()
            self.assertTrue(any(n.startswith("00_README") for n in namelist))
            self.assertTrue(
                any(n.startswith("01_Презентация") and n.endswith(".pptx") for n in namelist)
            )
            self.assertTrue(
                any(n.startswith("02_Печатный_конспект") and n.endswith(".pdf") for n in namelist)
            )
            self.assertTrue(
                any(
                    n.startswith("03_Интерактивный_веб_конспект") and n.endswith(".html")
                    for n in namelist
                )
            )
            self.assertTrue(
                any(
                    n.startswith("04_Чеклист_и_план_повторения") and n.endswith(".xlsx")
                    for n in namelist
                )
            )
            self.assertTrue(
                any(n.startswith("05_Научный_постер") and n.endswith(".png") for n in namelist)
            )

            # Check that files have non-zero content
            for name in namelist:
                data = zf.read(name)
                self.assertGreater(len(data), 0, f"File {name} is empty inside ZIP")

    async def test_reflex_gate_study_pack_intent_detection(self):
        """Verifies that phrases asking for full sets or packs route to format='bundle'."""
        queries = [
            "Сделай учебный комплект по теме Термодинамика",
            "Подготовь стади-пак по фотосинтезу",
            "Сделай все материалы по теме Законы Ньютона в zip",
            "Создай полный набор материалов по теме Механика",
        ]
        for q in queries:
            intent = extract_deterministic_intent(q)
            self.assertEqual(intent.intent, IntentType.STUDY_ARTIFACT, f"Failed intent for: {q}")
            self.assertEqual(intent.attributes.get("format"), "bundle", f"Failed format for: {q}")

    async def test_generic_api_plugin_tools_and_validation(self):
        """Verifies GenericAPIPlugin schema, tool definitions, and invalid input handling."""
        plugin = GenericAPIPlugin()
        self.assertEqual(plugin.name, "api")
        tools = plugin.get_tools()
        t_names = {t.name for t in tools}
        self.assertIn("api_request", t_names)
        self.assertIn("api_quick_webhook", t_names)

        # Invalid URL validation
        bad_req = await plugin.execute_tool("api_request", {"url": "invalid-url"})
        self.assertTrue(bad_req.is_error)
        self.assertIn("URL должен начинаться с http", bad_req.content[0]["text"])

        bad_wh = await plugin.execute_tool("api_quick_webhook", {"webhook_url": "ftp://bad"})
        self.assertTrue(bad_wh.is_error)

    async def test_global_plugin_registry_has_api_plugin(self):
        """Verifies that GenericAPIPlugin is registered in the global registry."""
        self.assertIn("api", global_plugin_registry._native_plugins)
        all_tools = await global_plugin_registry.get_all_tools()
        api_tools = [t for t in all_tools if t.server_name == "api"]
        self.assertGreaterEqual(len(api_tools), 2)

    async def test_generate_study_artifact_tool_bundle_format(self):
        """Verifies GenerateStudyArtifactTool executes format='bundle' correctly."""
        tool = GenerateStudyArtifactTool()
        result = await tool.execute({"topic": "Оптика", "format": "bundle", "subject": "Физика"})
        self.assertIsNotNone(result.file_bytes)
        self.assertTrue(result.filename.endswith(".zip"))
        self.assertIn("📦", result.output)

    async def test_stage5_cross_format_media_reuse_in_studypack_docx_html(self):
        import os
        from unittest.mock import AsyncMock, patch

        import docx as python_docx
        from PIL import Image

        from app.document_export import export_docx, export_html
        from app.media_orchestrator import (
            MediaBundle,
            MediaImageAsset,
            MediaVideoAsset,
            MediaWebSource,
        )

        im = Image.new("RGB", (500, 320), (15, 118, 110))
        img_buf = io.BytesIO()
        im.save(img_buf, format="PNG")
        png_bytes = img_buf.getvalue()

        fake_bundle = MediaBundle(
            topic="Фотосинтез",
            language="ru",
            images=[
                MediaImageAsset(
                    url="https://commons.wikimedia.org/wiki/File:Chloroplast.svg",
                    source_url="https://ru.wikipedia.org/wiki/Photosynthesis",
                    title="Chloroplast Diagram",
                    description="Chloroplast",
                    source_name="Wikimedia Commons",
                    attribution="Источник: Wikimedia Commons",
                    png_bytes=png_bytes,
                    width=500,
                    height=320,
                )
            ],
            videos=[
                MediaVideoAsset(
                    video_id="vid12345678",
                    title="Фотосинтез простыми словами",
                    url="https://www.youtube.com/watch?v=vid12345678",
                    channel="Биология ТВ",
                    duration_text="8:10",
                    duration_sec=490,
                )
            ],
            web_sources=[
                MediaWebSource(
                    title="Фотосинтез — Википедия (RU)",
                    url="https://ru.wikipedia.org/wiki/Photosynthesis",
                    domain="ru.wikipedia.org",
                    snippet="Процесс синтеза органических веществ...",
                )
            ],
        )

        # 1. Verify export_docx embeds visuals, markdown headings, videos, and sources
        notes_rich = {
            "title": "Фотосинтез",
            "subject": "Биология",
            "summary": "### Световая фаза\nПроисходит в **тилакоидах** хлоропластов.",
            "formulas": [],
            "cards": [{"q": "Где идёт цикл Кальвина?", "a": "В строме хлоропласта."}],
            "web_image_bytes": png_bytes,
            "web_image_caption": "Chloroplast Diagram",
            "videos": [
                {"title": "Видеоурок", "url": "https://youtube.com/watch?v=1", "channel": "Bio"}
            ],
            "web_sources": [
                {
                    "title": "Википедия",
                    "url": "https://ru.wikipedia.org",
                    "domain": "ru.wikipedia.org",
                }
            ],
        }
        docx_bytes = export_docx(notes_rich)
        word_doc = python_docx.Document(io.BytesIO(docx_bytes))
        word_txt = "\n".join(p.text for p in word_doc.paragraphs)
        self.assertIn("Световая фаза", word_txt)
        self.assertIn("тилакоидах", word_txt)
        self.assertNotIn("**тилакоидах**", word_txt)
        self.assertIn("Рекомендуемые видеоуроки", word_txt)
        self.assertIn("Проверенные источники", word_txt)
        self.assertGreaterEqual(len(word_doc.inline_shapes), 1)

        # 2. Verify export_html omits empty formula section and includes media + links
        html_out = export_html(notes_rich)
        self.assertNotIn("Ключевые формулы и законы", html_out)
        self.assertIn("data:image/png;base64,", html_out)
        self.assertIn("Рекомендуемые видеоуроки", html_out)
        self.assertIn("Проверенные источники", html_out)

        # 3. Verify build_study_pack_bundle fetches MediaBundle ONCE and shares across all 6 formats
        mock_resolve = AsyncMock(return_value=fake_bundle)
        with (
            patch.dict(os.environ, {"KNOWLY_OFFLINE": "0"}),
            patch("app.media_orchestrator.resolve_media_bundle", new=mock_resolve),
            patch("app.study_pack.generate_deep_study_notes", new=AsyncMock(return_value=None)),
        ):
            pack = await build_study_pack_bundle("Фотосинтез", subject="Биология")

        mock_resolve.assert_awaited_once()
        with zipfile.ZipFile(io.BytesIO(pack.zip_bytes), "r") as zf:
            names = zf.namelist()
            self.assertTrue(
                any(n.startswith("06_Документ_Word") and n.endswith(".docx") for n in names)
            )
            readme = zf.read("00_README.md").decode("utf-8")
            self.assertIn("Фотосинтез простыми словами", readme)
            self.assertIn("ru.wikipedia.org", readme)
            html_file = next(n for n in names if n.endswith(".html"))
            html_content = zf.read(html_file).decode("utf-8")
            self.assertIn("Фотосинтез простыми словами", html_content)


if __name__ == "__main__":
    unittest.main()
