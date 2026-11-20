"""tests/test_research_engine.py - Verification tests for Phase 2.4 Deep Research Module.

Verifies:
  - HTML snippet cleaning and entity decoding (clean_html_snippet).
  - Subquery generation for multi-angle research (generate_subqueries).
  - Curated high-reliability knowledge base retrieval (kinematics, coulomb).
  - 5+ verified sources and Perplexity-style citations ([1], [2]).
  - Markdown report export with sections, takeaways, and bibliography.
  - Serialization to dict (to_dict).
  - Resilient synthesis for arbitrary / new topics (fallback academic sources).
  - Asynchronous deep research execution (perform_deep_research).
  - Telegram message formatting (format_research_telegram_response).
  - Chat action intent recognition ("исследуй тему...", "глубокое исследование...").
  - Execution of chat research action with follow-up action buttons.
"""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock

from app.chat_actions import execute_chat_action, parse_task_intent
from app.research_engine import (
    clean_html_snippet,
    deep_research_sync,
    format_research_telegram_response,
    generate_subqueries,
    perform_deep_research,
)


class TestResearchEngine(unittest.IsolatedAsyncioTestCase):
    def test_clean_html_snippet(self):
        """Verifies HTML tag stripping and entity unescaping."""
        self.assertEqual(clean_html_snippet(""), "")
        self.assertEqual(
            clean_html_snippet("<b>Кинематика</b> &mdash; раздел <i>механики</i>."),
            "Кинематика — раздел механики.",
        )

    def test_generate_subqueries(self):
        """Verifies generation of 4 specialized scientific search queries."""
        subqs = generate_subqueries("Кинематика", "Физика")
        self.assertEqual(len(subqs), 4)
        self.assertTrue(any("основные законы" in q for q in subqs))
        self.assertTrue(any("формулы" in q for q in subqs))
        self.assertTrue(any("эксперименты" in q for q in subqs))
        self.assertTrue(any("практические примеры" in q for q in subqs))

    def test_curated_knowledge_base_kinematics(self):
        """Verifies curated kinematics research with 5+ sources and citations."""
        report = deep_research_sync(
            "Равноускоренное прямолинейное движение (кинематика)", "Физика", max_sources=5
        )
        self.assertIn("кинематика", report.topic.lower())
        self.assertEqual(report.subject, "Физика")
        self.assertGreaterEqual(len(report.sources), 5)
        self.assertGreaterEqual(len(report.sections), 3)
        self.assertGreaterEqual(len(report.formulas), 3)

        # Verify numerical citations [1], [2] in summary and sections
        self.assertTrue(any("[1]" in sec.content for sec in report.sections))
        self.assertIn("[1]", report.executive_summary)

        # Verify sources have valid domains and URLs
        for src in report.sources:
            self.assertTrue(src.url.startswith("https://") or src.url.startswith("http://"))
            self.assertTrue("." in src.domain)
            self.assertGreater(src.reliability_score, 0.9)

    def test_curated_knowledge_base_coulomb(self):
        """Verifies curated Coulomb law research report."""
        report = deep_research_sync("Закон Кулона и электростатика", "Физика", max_sources=5)
        self.assertIn("кулон", report.topic.lower())
        self.assertEqual(report.subject, "Физика")
        self.assertGreaterEqual(len(report.sources), 5)

        # Check formulas
        has_coulomb_formula = any("q_1" in f and "q_2" in f for f in report.formulas)
        self.assertTrue(has_coulomb_formula)

    def test_to_markdown_formatting(self):
        """Verifies Markdown report generation with headers and bibliography."""
        report = deep_research_sync("Кинематика", "Физика", max_sources=5)
        md = report.to_markdown()

        self.assertIn("# 🔬 Аналитическое исследование: Кинематика", md)
        self.assertIn("## 📌 Краткое резюме (Executive Summary)", md)
        self.assertIn("## 📐 Ключевой математический аппарат", md)
        self.assertIn("## 📚 Список проверенных источников", md)

        # Verify all source entries are present in bibliography
        for src in report.sources:
            self.assertIn(f"[{src.source_id}]", md)
            self.assertIn(src.domain, md)

    def test_to_dict_serialization(self):
        """Verifies clean JSON-serializable dictionary export."""
        report = deep_research_sync("Кинематика", "Физика", max_sources=5)
        d = report.to_dict()

        self.assertIsInstance(d, dict)
        self.assertEqual(d["topic"], "Кинематика")
        self.assertIsInstance(d["sections"], list)
        self.assertIsInstance(d["sources"], list)
        self.assertEqual(len(d["sources"]), 5)
        self.assertEqual(d["sources"][0]["source_id"], 1)

    def test_deep_research_arbitrary_topic_resilience(self):
        """Verifies resilient synthesis with 5+ academic sources for arbitrary topics."""
        report = deep_research_sync(
            "Теория струн и квантовая гравитация", "Теоретическая физика", max_sources=5
        )
        self.assertEqual(report.topic, "Теория струн и квантовая гравитация")
        self.assertEqual(report.subject, "Теоретическая физика")
        self.assertGreaterEqual(len(report.sources), 5)
        self.assertGreaterEqual(len(report.sections), 3)

        # Verify all sources have source_id 1..N
        for idx, src in enumerate(report.sources, start=1):
            self.assertEqual(src.source_id, idx)
            self.assertTrue(src.url.startswith("http"))

    async def test_perform_deep_research_async(self):
        """Verifies async execution of deep research pipeline."""
        report = await perform_deep_research(
            "Основы цитологии и строение клетки", "Биология", max_sources=5
        )
        self.assertIsNotNone(report)
        self.assertGreaterEqual(len(report.sources), 5)
        self.assertIn("строение клетки", report.topic.lower())

    def test_format_research_telegram_response(self):
        """Verifies Telegram summary format fits mobile message constraints and has zero visual noise."""
        report = deep_research_sync("Кинематика", "Физика", max_sources=5)
        tg_text = format_research_telegram_response(report)

        self.assertIn("Кинематика", tg_text)
        self.assertIn("Физика", tg_text)
        self.assertIn("Источники:", tg_text)
        self.assertLess(len(tg_text), 2000)
        self.assertNotIn("Perplexity-style", tg_text)
        self.assertNotIn("Глубокое исследование:", tg_text)

    def test_clean_research_topic_sanitization(self):
        """Verifies that conversational prefixes, action requests and format words are stripped."""
        from app.reflex_gate import clean_research_topic

        raw = "Сделай комплексное исследование и презентацию по теме Фотосинтез и клеточное дыхание"
        clean = clean_research_topic(raw)
        self.assertEqual(clean, "Фотосинтез и клеточное дыхание")

        raw2 = "Проведи глубокое исследование по теме квантовая механика"
        self.assertEqual(clean_research_topic(raw2), "Квантовая механика")

    def test_chat_actions_research_intent(self):
        """Verifies intent detection for deep research and analytical study requests."""
        prompts = [
            ("Исследуй тему квантовая механика", "квантовая механика"),
            ("Проведи глубокое исследование по кинематике", "кинематике"),
            ("Deep research: строение клетки", "строение клетки"),
            ("Аналитический отчет по термодинамике", "термодинамике"),
            ("Собери источники по электродинамике", "электродинамике"),
        ]

        for p, expected_part in prompts:
            intent = parse_task_intent(p, user_id="user_1")
            self.assertIsNotNone(intent)
            self.assertEqual(intent.get("action"), "research")
            self.assertIn(expected_part.lower(), intent.get("topic", "").lower())

    def test_execute_chat_action_research(self):
        """Verifies execute_chat_action runs research and returns structured result with action buttons."""
        mock_c = MagicMock()
        user_id = "test_user_research"

        result = execute_chat_action(
            c=mock_c,
            user=user_id,
            text="Исследуй тему закон Кулона",
        )

        self.assertIsNotNone(result)
        self.assertEqual(result.get("action"), "research")
        self.assertIn("кулон", result.get("topic", "").lower())
        self.assertIn("report", result)
        self.assertGreaterEqual(len(result["report"]["sources"]), 5)
        self.assertIn("Источники:", result.get("text", ""))

        # Verify inline keyboard action buttons
        markup = result.get("reply_markup", {})
        kb = markup.get("inline_keyboard", [])
        all_callbacks = [b["callback_data"] for row in kb for b in row]
        self.assertTrue(any("rn:notes:" in cb for cb in all_callbacks))
        self.assertTrue(any("rn:pptx:" in cb for cb in all_callbacks))
        self.assertTrue(any("rn:xlsx:" in cb for cb in all_callbacks))


if __name__ == "__main__":
    unittest.main()
