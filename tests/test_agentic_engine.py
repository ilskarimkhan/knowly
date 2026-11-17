"""tests/test_agentic_engine.py - Tests for Level 2 ReAct Agentic Engine and Model Roles."""

import os
import unittest
from unittest.mock import AsyncMock, patch

from app.agentic_engine import (
    AgenticEngine,
    AgenticResult,
    AgentTool,
    ToolResult,
    get_default_engine,
    get_staged_proposal,
)
from app.ai_router import FreeAIRouter


class DummyEchoTool(AgentTool):
    name = "dummy_echo"
    description = "Echoes the message"
    parameters = {
        "type": "object",
        "properties": {"message": {"type": "string"}},
        "required": ["message"],
    }

    async def execute(self, args: dict, user_id: str = "") -> ToolResult:
        return ToolResult(
            name=self.name,
            output=f"Echo: {args.get('message', '')}",
            metadata={"status": "ok"},
        )


class DummyVisualTool(AgentTool):
    name = "dummy_visual"
    description = "Renders dummy visual poster"
    parameters = {
        "type": "object",
        "properties": {"topic": {"type": "string"}},
        "required": ["topic"],
    }

    async def execute(self, args: dict, user_id: str = "") -> ToolResult:
        return ToolResult(
            name=self.name,
            output=f"Rendered visual for {args.get('topic')}",
            media_bytes=b"\x89PNG\r\n\x1a\nFakePNGBytes",
            filename="poster.png",
        )


class TestAgenticEngine(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = AgenticEngine()
        self.engine.register_tool(DummyEchoTool())
        self.engine.register_tool(DummyVisualTool())

    def test_default_engine_registry(self):
        default_engine = get_default_engine()
        tools = default_engine.list_tools()
        tool_names = [t.name for t in tools]
        self.assertIn("research_topic", tool_names)
        self.assertIn("render_textbook_infographic", tool_names)
        self.assertIn("web_watch_target", tool_names)
        self.assertIn("compare_options_mcda", tool_names)
        self.assertIn("stage_task_proposal", tool_names)

    def test_ai_router_role_specialization(self):
        with patch.dict(
            os.environ,
            {"GEMINI_API_KEY": "test_gem", "GROQ_API_KEY": "test_groq"},
            clear=False,
        ):
            router = FreeAIRouter()
            fast_top = router.get_model_for_role("fast_nlu")
            vision_top = router.get_model_for_role("vision")
            self.assertIsNotNone(fast_top)
            self.assertEqual(fast_top["name"], "Groq")
            self.assertIsNotNone(vision_top)
            self.assertEqual(vision_top["name"], "Google AI Studio")

    async def test_single_tool_execution(self):
        tool = self.engine.get_tool("dummy_echo")
        self.assertIsNotNone(tool)
        res = await tool.execute({"message": "Hello World"})
        self.assertEqual(res.output, "Echo: Hello World")

    async def test_tool_with_media_bytes(self):
        tool = self.engine.get_tool("dummy_visual")
        self.assertIsNotNone(tool)
        res = await tool.execute({"topic": "Кинематика"})
        self.assertIsNotNone(res.media_bytes)
        self.assertEqual(res.filename, "poster.png")

    @patch("app.agentic_engine._call_reasoning_llm", new_callable=AsyncMock)
    async def test_react_loop_single_step(self, mock_llm):
        mock_llm.side_effect = [
            'THOUGHT: Need to echo\nACTION: {"tool": "dummy_echo", "args": {"message": "Test Message"}}',
            "FINAL ANSWER: Echo finished successfully: Test Message",
        ]
        result: AgenticResult = await self.engine.run("Please echo this", user_id="test_user")
        self.assertIn("Test Message", result.text)
        self.assertEqual(result.steps_taken, 2)

    @patch("app.agentic_engine._call_reasoning_llm", new_callable=AsyncMock)
    async def test_react_two_step_chain_with_proposal(self, mock_llm):
        default_engine = get_default_engine()
        mock_llm.side_effect = [
            'THOUGHT: Watch exam page\nACTION: {"tool": "web_watch_target", "args": {"url": "https://vuz.edu/exams", "title": "Расписание экзаменов"}}',
            'THOUGHT: Stage study task\nACTION: {"tool": "stage_task_proposal", "args": {"title": "Подготовка к физике", "subject": "Физика", "duration_minutes": 45}}',
            "FINAL ANSWER: Подготовил мониторинг расписания и черновик задачи. Подтвердите кнопкой ниже.",
        ]
        result = await default_engine.run(
            "Следи за https://vuz.edu/exams и запланируй подготовку к физике",
            user_id="test_user",
        )
        self.assertEqual(result.steps_taken, 3)
        self.assertIn("Подготовил мониторинг", result.text)
        self.assertIsNotNone(result.reply_markup)
        self.assertTrue(result.metadata.get("staged"))
        self.assertEqual(len(result.metadata.get("proposal_ids", [])), 2)
        all_cbs = [
            btn.get("callback_data", "")
            for row in result.reply_markup.get("inline_keyboard", [])
            for btn in row
        ]
        self.assertTrue(any(cb.startswith("k:prop:apply:") for cb in all_cbs))
        self.assertTrue(any(cb.startswith("k:task:create:") for cb in all_cbs))

    @patch("app.agentic_engine._call_reasoning_llm", new_callable=AsyncMock)
    async def test_react_loop_accumulates_media_artifacts(self, mock_llm):
        mock_llm.side_effect = [
            'THOUGHT: Need visual\nACTION: {"tool": "dummy_visual", "args": {"topic": "Клетка"}}',
            "FINAL ANSWER: Вот иллюстрация растительной клетки!",
        ]
        result: AgenticResult = await self.engine.run("Нарисуй клетку", user_id="test_user")
        self.assertIn("иллюстрация", result.text)
        self.assertIsNotNone(result.photo_bytes)
        self.assertEqual(result.filename, "poster.png")

    @patch("app.agentic_engine._call_reasoning_llm", new_callable=AsyncMock)
    async def test_react_max_steps_limit(self, mock_llm):
        mock_llm.return_value = (
            'THOUGHT: Still looping\nACTION: {"tool": "dummy_echo", "args": {"message": "loop"}}'
        )
        result = await self.engine.run("Infinite loop test", user_id="test_user", max_steps=5)
        # Hard cap enforced at 3 steps even if caller passes 5
        self.assertEqual(result.steps_taken, 3)
        self.assertTrue(len(result.text) > 0)

    async def test_stage_task_proposal_tool_and_lookup(self):
        default_engine = get_default_engine()
        stage_tool = default_engine.get_tool("stage_task_proposal")
        self.assertIsNotNone(stage_tool)
        res = await stage_tool.execute(
            {
                "title": "Подготовка к экзамену по физике",
                "subject": "Физика",
                "duration_minutes": 45,
                "deadline": "завтра в 18:00",
            },
            user_id="test_user",
        )
        self.assertIn("Предложение запланировать", res.output)
        self.assertIsNotNone(res.reply_markup)
        rows = res.reply_markup.get("inline_keyboard", [])
        self.assertTrue(
            any(any("task:create:" in btn.get("callback_data", "") for btn in row) for row in rows)
        )
        prop_id = res.metadata.get("proposal_id")
        self.assertIsNotNone(get_staged_proposal(prop_id))

    async def test_compare_options_mcda_macro_tool(self):
        default_engine = get_default_engine()
        mcda_tool = default_engine.get_tool("compare_options_mcda")
        res = await mcda_tool.execute(
            {"query": "Сравни отели для поездки на олимпиаду", "category": "hotel"},
            user_id="test_user",
        )
        self.assertIsNotNone(res.file_bytes)
        self.assertTrue(res.filename.endswith(".xlsx"))
        self.assertIsNotNone(res.reply_markup)


if __name__ == "__main__":
    unittest.main()
