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


if __name__ == "__main__":
    unittest.main()
