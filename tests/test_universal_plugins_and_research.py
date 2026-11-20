"""tests/test_universal_plugins_and_research.py - Verification for Universal Plugins and Deep Research."""

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from app.agentic_engine import ResearchTopicTool
from app.brain_orchestrator import process_user_request
from app.reflex_gate import IntentType, classify_intent_fast
from app.universal_plugins import CustomWebhookPlugin, PluginRegistry, global_plugin_registry


class TestUniversalPluginsAndResearch(unittest.IsolatedAsyncioTestCase):
    def test_custom_webhook_plugin_definition(self):
        plugin = CustomWebhookPlugin(
            name="slack_alert",
            url="https://hooks.slack.com/services/T00/B00/X00",
            method="POST",
            description="Slack Notification Hook",
        )
        self.assertEqual(plugin.name, "webhook_slack_alert")
        tools = plugin.get_tools()
        self.assertEqual(len(tools), 1)
        self.assertEqual(tools[0].name, "webhook_slack_alert_dispatch")

    @patch("httpx.AsyncClient.post")
    async def test_custom_webhook_execution(self, mock_post):
        mock_resp = AsyncMock()
        mock_resp.status_code = 200
        mock_resp.text = '{"ok": true}'
        mock_post.return_value = mock_resp

        plugin = CustomWebhookPlugin(
            name="zapier",
            url="https://hooks.zapier.com/hooks/catch/123/abc",
        )
        res = await plugin.execute_tool(
            "webhook_zapier_dispatch",
            {"message": "Hello from Knowly test!"},
        )
        self.assertFalse(res.is_error)
        self.assertIn("✅", res.content[0]["text"])

    async def test_plugin_registry_add_custom_webhook(self):
        registry = PluginRegistry()
        p = await registry.add_custom_webhook(
            name="discord_alert",
            url="https://discord.com/api/webhooks/test",
            method="POST",
            persist=False,
        )
        self.assertEqual(p.name, "webhook_discord_alert")
        self.assertIn(p.name, registry._native_plugins)

    def test_plugins_dashboard_and_keyboards(self):
        dash = global_plugin_registry.format_plugins_dashboard()
        self.assertIn("TEAMS", dash)
        self.assertIn("UNITY", dash)
        self.assertIn("YOUTUBE", dash)
        self.assertIn("NOTION", dash)
        self.assertIn("GITHUB", dash)
        self.assertIn("GOOGLE", dash)
        self.assertIn("INSTAGRAM", dash)
        self.assertIn("API", dash)

        kb = global_plugin_registry.get_plugins_inline_keyboard()
        buttons = [b["text"] for row in kb["inline_keyboard"] for b in row]
        self.assertTrue(any("Teams" in b for b in buttons))
        self.assertTrue(any("Unity" in b for b in buttons))
        self.assertTrue(any("YouTube" in b for b in buttons))
        self.assertTrue(any("Notion" in b for b in buttons))
        self.assertTrue(any("GitHub" in b for b in buttons))

    def test_get_plugin_card(self):
        text, kb = global_plugin_registry.get_plugin_card("teams")
        self.assertIn("TEAMS", text)
        self.assertIn("teams_send_message", text)
        self.assertTrue(any("Тест" in b["text"] for row in kb["inline_keyboard"] for b in row))

    async def test_reflex_gate_plugin_info_intent(self):
        queries = [
            "какие плагины у тебя есть?",
            "покажи список плагинов",
            "какие есть плагины",
            "список mcp",
            "что ты умеешь подключать",
            "/plugins",
            "/mcp",
        ]
        for q in queries:
            intent = await classify_intent_fast(q)
            self.assertEqual(
                intent.intent, IntentType.PLUGIN_INFO, f"Failed on query: {q} (got {intent.intent})"
            )

    async def test_reflex_gate_checklist_spreadsheet_intent(self):
        queries = [
            "составь чек-лист подготовки к экзамену в excel",
            "сделай список задач на неделю в xlsx",
            "план подготовки к сессии в excel",
        ]
        for q in queries:
            intent = await classify_intent_fast(q)
            self.assertEqual(
                intent.intent,
                IntentType.STUDY_ARTIFACT,
                f"Failed on query: {q} (got {intent.intent})",
            )
            self.assertEqual(intent.attributes.get("format"), "xlsx")
            self.assertEqual(intent.attributes.get("table_type"), "checklist")

    async def test_reflex_gate_research_with_pdf_intent(self):
        intent = await classify_intent_fast(
            "проведи глубокий ресерч по теме квантовые компьютеры в pdf"
        )
        self.assertEqual(intent.intent, IntentType.RESEARCH)
        self.assertEqual(intent.attributes.get("export_format"), "pdf")

    async def test_research_topic_tool_with_pdf_export(self):
        tool = ResearchTopicTool()
        res = await tool.execute(
            {
                "topic": "Квантовые вычисления и алгоритм Шора",
                "subject": "Информатика",
                "export_format": "pdf",
            }
        )
        self.assertIsNotNone(res.file_bytes)
        self.assertTrue(res.file_bytes.startswith(b"%PDF"))
        self.assertTrue(res.filename.endswith(".pdf"))
        self.assertIn("Квантовые", res.output)

    async def test_brain_orchestrator_plugin_info_and_research(self):
        # 1. Plugin info handling
        res_info = await process_user_request("какие плагины у тебя есть?", user_id="test_u_p1")
        self.assertEqual(res_info.action_type, "plugin_info")
        self.assertIn("TEAMS", res_info.text)
        self.assertIsNotNone(res_info.reply_markup)

        # 2. Research handling with PDF export
        res_res = await process_user_request(
            "исследуй тему искусственный интеллект в медицине в pdf",
            user_id="test_u_p2",
        )
        self.assertEqual(res_res.action_type, "research")
        self.assertIsNotNone(res_res.file_bytes)
        self.assertTrue(res_res.file_bytes.startswith(b"%PDF"))
        self.assertTrue(res_res.filename.endswith(".pdf"))


if __name__ == "__main__":
    unittest.main()
