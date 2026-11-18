"""tests/test_universal_mcp.py - Unit tests for Universal MCP client and plugin architecture."""

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from app.agentic_engine import get_default_engine
from app.mcp_client import (
    BaseMCPTransport,
    MCPClient,
)
from app.universal_plugins import (
    DeviceBridgePlugin,
    GitHubPlugin,
    GoogleWorkspacePlugin,
    NotionPlugin,
    PluginRegistry,
    TeamsPlugin,
    UnityPlugin,
    YouTubePlugin,
)


class MockCustomTransport(BaseMCPTransport):
    """In-memory mock MCP server transport."""

    def __init__(self):
        self.connected = False
        self.requests: list[dict] = []

    async def connect(self) -> None:
        self.connected = True

    async def send_request(self, method: str, params: dict | None = None) -> dict:
        self.requests.append({"method": method, "params": params})
        if method == "initialize":
            return {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}, "resources": {}},
                "serverInfo": {"name": "MockServer", "version": "1.0.0"},
            }
        elif method == "tools/list":
            return {
                "tools": [
                    {
                        "name": "mock_compute_energy",
                        "description": "Computes E = mc^2",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"mass": {"type": "number"}},
                            "required": ["mass"],
                        },
                    }
                ]
            }
        elif method == "tools/call":
            m = params.get("arguments", {}).get("mass", 1.0)
            return {
                "content": [{"type": "text", "text": f"Energy: {m * 9e16} Joules"}],
                "isError": False,
            }
        elif method == "resources/list":
            return {
                "resources": [
                    {
                        "uri": "study://physics/kinematics.txt",
                        "name": "Kinematics Handbook",
                        "mimeType": "text/plain",
                    }
                ]
            }
        elif method == "resources/read":
            return {"contents": [{"uri": params.get("uri"), "text": "Kinematics rules"}]}
        return {}

    async def send_notification(self, method: str, params: dict | None = None) -> None:
        self.requests.append({"notification": method, "params": params})

    async def close(self) -> None:
        self.connected = False


class TestUniversalMCPAndPlugins(unittest.IsolatedAsyncioTestCase):
    async def test_mcp_client_handshake_and_tool_call(self):
        transport = MockCustomTransport()
        client = MCPClient(name="test_physics", transport=transport)

        init_res = await client.initialize()
        self.assertTrue(client.is_connected)
        self.assertEqual(init_res.get("serverInfo", {}).get("name"), "MockServer")

        tools = await client.list_tools()
        self.assertEqual(len(tools), 1)
        self.assertEqual(tools[0].name, "mock_compute_energy")

        call_res = await client.call_tool("mock_compute_energy", {"mass": 2.0})
        self.assertFalse(call_res.is_error)
        self.assertIn("Energy: 1.8e+17 Joules", call_res.text)

        resources = await client.list_resources()
        self.assertEqual(len(resources), 1)
        self.assertEqual(resources[0].uri, "study://physics/kinematics.txt")

        res_content = await client.read_resource("study://physics/kinematics.txt")
        self.assertIn("contents", res_content)

        await client.close()
        self.assertFalse(client.is_connected)

    async def test_teams_plugin(self):
        plugin = TeamsPlugin()
        tools = plugin.get_tools()
        self.assertGreaterEqual(len(tools), 2)

        # Test message send
        res1 = await plugin.execute_tool(
            "teams_send_message",
            {"message": "Экзамен по физике завтра в 10:00", "title": "Уведомление"},
        )
        self.assertIn("Teams Card", res1.text)
        self.assertFalse(res1.is_error)

        # Test study digest
        res2 = await plugin.execute_tool(
            "teams_post_study_digest",
            {"topic": "Квантовая механика", "summary": "Конспект подготовлен"},
        )
        self.assertIn("Дайджест Teams", res2.text)
        self.assertFalse(res2.is_error)

    async def test_unity_plugin(self):
        plugin = UnityPlugin()
        tools = plugin.get_tools()
        self.assertEqual(len(tools), 3)

        # Inspect scene
        res_scene = await plugin.execute_tool("unity_inspect_scene", {})
        self.assertIn("Unity Scene", res_scene.text)

        # Execute command
        res_cmd = await plugin.execute_tool("unity_execute_command", {"command": "Play"})
        self.assertIn("Play", res_cmd.text)

        # Console logs
        res_logs = await plugin.execute_tool("unity_get_console_logs", {})
        self.assertIn("Unity Console Logs", res_logs.text)

    async def test_youtube_plugin(self):
        plugin = YouTubePlugin()
        tools = plugin.get_tools()
        self.assertEqual(len(tools), 2)

        # Video ID extraction
        v_id = plugin._extract_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertEqual(v_id, "dQw4w9WgXcQ")

        # Mock network call for instant execution
        mock_resp = AsyncMock()
        mock_resp.text = "<title>Rick Astley - Never Gonna Give You Up - YouTube</title>"
        with patch("httpx.AsyncClient.get", return_value=mock_resp):
            res = await plugin.execute_tool(
                "youtube_get_transcript", {"video_url_or_id": "dQw4w9WgXcQ"}
            )
            self.assertIn("Never Gonna Give You Up", res.text)

    async def test_device_bridge_plugin(self):
        plugin = DeviceBridgePlugin()
        tools = plugin.get_tools()
        self.assertEqual(len(tools), 2)

        # Send command
        res_cmd = await plugin.execute_tool(
            "device_send_command", {"action": "toggle_laser", "payload": {"state": "on"}}
        )
        self.assertIn("toggle_laser", res_cmd.text)

        # Read sensor
        res_sensor = await plugin.execute_tool("device_read_sensor", {})
        self.assertIn("Температура", res_sensor.text)

    async def test_github_and_notion_and_google_plugins(self):
        gh = GitHubPlugin()
        res_gh = await gh.execute_tool(
            "github_create_issue",
            {"repo": "knowly/agent", "title": "Add Unity Bridge", "body": "Details"},
        )
        self.assertIn("Issue сформирован", res_gh.text)

        notion = NotionPlugin()
        res_notion = await notion.execute_tool(
            "notion_create_study_page", {"title": "Закон Кулона", "content_markdown": "# Конспект"}
        )
        self.assertIn("Закон Кулона", res_notion.text)

        gw = GoogleWorkspacePlugin()
        res_doc = await gw.execute_tool(
            "google_docs_create", {"title": "Доклад по СТО", "content": "Текст доклада"}
        )
        self.assertIn("Документ Google Docs", res_doc.text)

    async def test_plugin_registry_and_mcp_registration(self):
        reg = PluginRegistry()
        tools = await reg.get_all_tools()
        self.assertGreaterEqual(len(tools), 10)

        # Register external MCP server
        mock_t = MockCustomTransport()
        await reg.register_mcp_server("physics_lab", mock_t)

        all_tools = await reg.get_all_tools()
        tool_names = [t.name for t in all_tools]
        self.assertIn("mock_compute_energy", tool_names)
        self.assertIn("teams_send_message", tool_names)
        self.assertIn("unity_inspect_scene", tool_names)

        # Execute through registry
        call_res = await reg.execute_tool("mock_compute_energy", {"mass": 3.0})
        self.assertIn("Energy: 2.7e+17 Joules", call_res.text)

        await reg.close_all()

    async def test_agentic_engine_mcp_tool_integration(self):
        engine = get_default_engine()
        registered_tools = engine.list_tools()
        tool_names = [t.name for t in registered_tools]

        # Verify standard + universal MCP tools are present
        self.assertIn("universal_mcp", tool_names)
        self.assertIn("teams_send_message", tool_names)
        self.assertIn("unity_inspect_scene", tool_names)
        self.assertIn("youtube_get_transcript", tool_names)
        self.assertIn("device_send_command", tool_names)

        # Execute universal_mcp directly
        mcp_tool = engine.get_tool("universal_mcp")
        self.assertIsNotNone(mcp_tool)
        res = await mcp_tool.execute(
            {"tool_name": "unity_inspect_scene", "arguments": {}},
            user_id="test_user",
        )
        self.assertIn("Unity Scene", res.output)


if __name__ == "__main__":
    unittest.main()
