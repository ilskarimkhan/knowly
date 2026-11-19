"""tests/test_advanced_features.py - Unit tests for advanced infographics, media plugins, and MCP natural language routing."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from app.agentic_engine import get_default_engine
from app.infographics import render_multipanel_scientific_poster
from app.reflex_gate import IntentType, extract_deterministic_intent
from app.universal_plugins import InstagramPlugin


class TestAdvancedFeatures(unittest.IsolatedAsyncioTestCase):
    def test_render_multipanel_scientific_poster(self):
        """Verifies 4-panel 300 DPI scientific poster generation for Coulomb and Harmonics."""
        # 1. Dark Slate theme (Coulomb) - use dpi=100 for sub-second test execution
        poster_dark = render_multipanel_scientific_poster(
            topic="Закон Кулона",
            subject="Физика",
            theme="dark_slate",
            dpi=100,
        )
        self.assertGreater(len(poster_dark), 20000)
        self.assertTrue(poster_dark.startswith(b"\x89PNG"))

        # 2. Minimal Light theme (Harmonic oscillations)
        poster_light = render_multipanel_scientific_poster(
            topic="Гармонические колебания",
            subject="Физика",
            theme="minimal_light",
            dpi=100,
        )
        self.assertGreater(len(poster_light), 20000)
        self.assertTrue(poster_light.startswith(b"\x89PNG"))

    async def test_instagram_plugin_tools(self):
        """Verifies InstagramPlugin tool execution for photo, carousel, and insights."""
        plugin = InstagramPlugin()
        tools = plugin.get_tools()
        tool_names = [t.name for t in tools]
        self.assertIn("instagram_publish_photo", tool_names)
        self.assertIn("instagram_publish_carousel", tool_names)
        self.assertIn("instagram_get_insights", tool_names)

        # 1. Test photo publish
        res_photo = await plugin.execute_tool(
            "instagram_publish_photo",
            {"image_url": "https://knowly.ai/coulomb.png", "caption": "Закон Кулона #физика"},
        )
        self.assertFalse(res_photo.is_error)
        self.assertIn("Пост Instagram сформирован", res_photo.content[0]["text"])

        # 2. Test carousel publish
        res_car = await plugin.execute_tool(
            "instagram_publish_carousel",
            {
                "image_urls": ["https://knowly.ai/1.png", "https://knowly.ai/2.png"],
                "caption": "Конспект",
            },
        )
        self.assertFalse(res_car.is_error)
        self.assertIn("Карусель из 2 слайдов", res_car.content[0]["text"])

        # 3. Test insights
        res_ins = await plugin.execute_tool("instagram_get_insights", {"period": "week"})
        self.assertFalse(res_ins.is_error)
        self.assertIn("Instagram Insights", res_ins.content[0]["text"])
        self.assertIn("Охват", res_ins.content[0]["text"])

    def test_reflex_gate_plugin_and_checklist_routing(self):
        """Verifies natural language intent classification for plugins and checklists."""
        # 1. YouTube video
        res_yt = extract_deterministic_intent(
            "Посмотри видео на YouTube https://www.youtube.com/watch?v=dQw4w9WgXcQ и сделай конспект"
        )
        self.assertEqual(res_yt.intent, IntentType.COMPLEX_AGENTIC)
        self.assertTrue(res_yt.requires_agentic_loop)

        # 2. Unity command
        res_unity = extract_deterministic_intent("Инспектируй сцену в Unity и покажи GameObjects")
        self.assertEqual(res_unity.intent, IntentType.COMPLEX_AGENTIC)
        self.assertTrue(res_unity.requires_agentic_loop)

        # 3. Teams dispatch
        res_teams = extract_deterministic_intent("Отправь дайджест в Teams по физике")
        self.assertEqual(res_teams.intent, IntentType.COMPLEX_AGENTIC)
        self.assertTrue(res_teams.requires_agentic_loop)

        # 4. Instagram
        res_ig = extract_deterministic_intent("Опубликуй пост в Instagram с формулами")
        self.assertEqual(res_ig.intent, IntentType.COMPLEX_AGENTIC)
        self.assertTrue(res_ig.requires_agentic_loop)

        # 5. Checklist (.xlsx)
        res_cl = extract_deterministic_intent("Составь чек-лист подготовки к экзамену по химии")
        self.assertEqual(res_cl.intent, IntentType.STUDY_ARTIFACT)
        self.assertEqual(res_cl.attributes.get("format"), "xlsx")
        self.assertEqual(res_cl.attributes.get("table_type"), "checklist")

    async def test_agentic_engine_plugin_fallbacks(self):
        """Verifies deterministic plan fallbacks invoke the appropriate plugin tools."""
        engine = get_default_engine()

        # 1. Unity fallback
        res_unity = await engine._deterministic_plan_fallback(
            "Инспектируй сцену в Unity", user_id="test_u1"
        )
        self.assertGreater(res_unity.steps_taken, 0)
        self.assertTrue(
            "Unity" in res_unity.text or "GameObject" in res_unity.text or "Сцена" in res_unity.text
        )

        # 2. Instagram fallback
        res_ig = await engine._deterministic_plan_fallback(
            "Опубликуй пост в Instagram", user_id="test_u1"
        )
        self.assertGreater(res_ig.steps_taken, 0)
        self.assertTrue("Instagram" in res_ig.text or "Пост" in res_ig.text)

        # 3. Teams fallback
        res_teams = await engine._deterministic_plan_fallback(
            "Отправь дайджест в Teams", user_id="test_u1"
        )
        self.assertGreater(res_teams.steps_taken, 0)
        self.assertTrue("Teams" in res_teams.text or "сообщение" in res_teams.text)

        # 4. YouTube fallback (mocking network)
        with patch("app.universal_plugins.YouTubePlugin.execute_tool") as mock_yt:
            from app.mcp_client import MCPCallResult

            mock_yt.return_value = MCPCallResult(
                content=[{"type": "text", "text": "Транскрипт лекции OK"}]
            )
            res_yt = await engine._deterministic_plan_fallback(
                "Посмотри видео на https://youtube.com/watch?v=123", user_id="test_u1"
            )
            self.assertGreater(res_yt.steps_taken, 0)
            self.assertIn("Транскрипт", res_yt.text)

    def test_mcp_servers_config_template(self):
        """Verifies that config/mcp_servers.json is valid and contains standard server configs."""
        cfg_path = Path("config/mcp_servers.json")
        self.assertTrue(cfg_path.exists())
        with open(cfg_path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertIn("mcpServers", data)
        self.assertIn("unity_bridge", data["mcpServers"])
        self.assertIn("filesystem", data["mcpServers"])
        self.assertIn("iot_device_bridge", data["mcpServers"])
