"""tests/test_block_agent_architecture.py — Unit & Playwright tests for the Universal 17-Block Agent."""

from __future__ import annotations

import io
import unittest

import pypdf
from pydantic import ValidationError

from app.block_schema import ALL_BLOCK_TYPES, ChapterDocument
from app.handbook_pipeline import build_dynamic_how_to_use
from app.html_pdf_renderer import render_handbook_pdf_playwright
from app.math_verifier import verify_block_chapter_math
from app.strategist import DesignThemeSpec, StrategySpec, wcag_contrast_ratio
from app.visual_orchestrator import _passes_stage1_and_stage2


class TestBlockAgentArchitecture(unittest.IsolatedAsyncioTestCase):
    def test_all_17_block_types_registered_and_validated(self):
        self.assertEqual(len(ALL_BLOCK_TYPES), 17)
        sample_blocks = [
            {
                "type": "prose",
                "subheading": "Введение",
                "paragraphs": ["Первый абзац.", "Второй абзац."],
            },
            {
                "type": "definition_list",
                "items": [{"term": "Биполярность", "definition": "Система двух полюсов силы."}],
            },
            {
                "type": "formula_card",
                "name": "Основное тождество",
                "latex": r"\sin^2\alpha + \cos^2\alpha = 1",
                "variables": ["alpha — угол"],
                "domain_note": "R",
            },
            {
                "type": "theorem_proof",
                "title": "Теорема",
                "statement": "Утверждение",
                "proof_steps": ["Шаг 1", "Шаг 2"],
            },
            {
                "type": "worked_example",
                "title": "Кейс",
                "example_kind": "source_analysis",
                "points": 2,
                "problem": "Условие",
                "steps": [{"action": "Анализ", "math": "", "point_award": 2}],
                "final_answer": "Вывод",
            },
            {
                "type": "timeline",
                "title": "Хронология",
                "events": [
                    {
                        "date": "1946",
                        "title": "Фултонская речь",
                        "significance": "Начало конфронтации",
                    }
                ],
            },
            {
                "type": "event_card",
                "title": "Карибский кризис",
                "date": "1962",
                "actors": ["СССР", "США"],
                "summary": "Пик напряжённости",
                "outcome": "Договор 1963 г.",
            },
            {
                "type": "cause_effect_chain",
                "links": [
                    {"cause": "Гонка вооружений", "mechanism": "Паритет", "effect": "Разрядка"}
                ],
            },
            {
                "type": "primary_source",
                "source_title": "Доктрина Трумэна",
                "author_or_origin": "Г. Трумэн",
                "year": "1947",
                "excerpt": "Политика сдерживания.",
                "analysis_questions": ["Какова цель?"],
            },
            {
                "type": "comparison_table",
                "title": "Блоки",
                "headers": ["Критерий", "НАТО", "ОВД"],
                "rows": [["Год создания", "1949", "1955"]],
            },
            {
                "type": "infographic_layers",
                "title": "Слои атмосферы",
                "layers": [
                    {
                        "name": "Тропосфера",
                        "range_label": "0–12 км",
                        "key_metric": "-6 °C/км",
                        "description": "Вся погода",
                    },
                    {
                        "name": "Стратосфера",
                        "range_label": "12–50 км",
                        "key_metric": "Озоновый слой",
                        "description": "Поглощение УФ",
                    },
                ],
            },
            {
                "type": "infographic_bars",
                "title": "Состав воздуха",
                "unit": "%",
                "bars": [
                    {"label": "Азот", "value": 78.08, "note": "Основной газ"},
                    {"label": "Кислород", "value": 20.95, "note": "Дыхание"},
                ],
            },
            {
                "type": "infographic_cycle",
                "title": "Круговорот",
                "stages": [
                    {"stage": "Испарение", "detail": "Подъём пара"},
                    {"stage": "Конденсация", "detail": "Облака"},
                ],
            },
            {"type": "key_takeaways", "bullets": ["Вывод 1"]},
            {"type": "common_traps", "traps": [{"mistake": "Ошибка", "correction": "Верно"}]},
            {"type": "visual_slot", "visual_id": "vis_1_1", "layout": "wide"},
            {
                "type": "self_check",
                "questions": [{"question": "Вопрос?", "hint": "Подсказка", "answer": "Ответ"}],
            },
        ]
        doc = ChapterDocument(chapter_num=1, title="Комплексная проверка", blocks=sample_blocks)
        self.assertEqual(len(doc.blocks), 17)

    def test_strategist_rejects_general_subject_and_enforces_wcag(self):
        with self.assertRaises(ValidationError):
            StrategySpec(
                reasoning="Тестовый разбор запроса пользователя",
                subject_name="Общее",
                topic_title="Атмосфера Казахстана",
            )

        spec = StrategySpec(
            reasoning="Историческая тема требует хронологии и источников без формул.",
            subject_name="Всемирная история",
            topic_title="Сделай конспект по холодной войне 1946–1991",
            allowed_block_types=["prose", "formula_card", "theorem_proof", "timeline"],
            design_theme=DesignThemeSpec(
                archetype="historical_chronicle",
                primary_hex="#FACC15",  # Deliberately too light yellow -> must auto-darken for WCAG >= 4.5
                accent_hex="#38BDF8",
            ),
        )
        self.assertNotIn("formula_card", spec.allowed_block_types)
        self.assertNotIn("theorem_proof", spec.allowed_block_types)
        self.assertIn("timeline", spec.allowed_block_types)
        self.assertGreaterEqual(wcag_contrast_ratio(spec.design_theme.primary_hex, "#FFFFFF"), 4.5)
        self.assertGreaterEqual(wcag_contrast_ratio(spec.design_theme.accent_hex, "#FFFFFF"), 4.5)

        how_to = build_dynamic_how_to_use(
            spec,
            chapters=[{"blocks": [{"type": "timeline"}, {"type": "primary_source"}]}],
            has_exam=True,
            has_synthesis=True,
            has_glossary=True,
        )
        joined = " ".join(how_to).lower()
        self.assertNotIn("выводом формул", joined)
        self.assertNotIn("карточками формул", joined)

    def test_visual_orchestrator_stage1_stage2_filters(self):
        # Reject Arabic suffix map
        self.assertFalse(
            _passes_stage1_and_stage2("File:World_climate_map-ar.svg", "Climate map", "ru", "map")
        )
        # Reject lightning landscape when looking for map
        self.assertFalse(
            _passes_stage1_and_stage2(
                "File:Night_lightning_thunderstorm_steppe.jpg", "Storm", "ru", "map"
            )
        )
        # Reject flag/icon
        self.assertFalse(
            _passes_stage1_and_stage2("File:Flag_of_Kazakhstan.svg", "Flag", "ru", "diagram")
        )
        # Accept clean English/Russian climate map
        self.assertTrue(
            _passes_stage1_and_stage2(
                "File:Kazakhstan_Koppen_climate_map.png", "Koppen climate zones", "ru", "map"
            )
        )

    def test_conditional_sympy_catches_broken_identity(self):
        bad_chap = {
            "chapter_num": 1,
            "title": "Тождества",
            "blocks": [
                {
                    "type": "formula_card",
                    "name": "Неверное тождество",
                    "latex": r"\sin^2\alpha + \cos^2\alpha = 5",
                },
            ],
        }
        _, failures = verify_block_chapter_math(bad_chap, lang="ru")
        self.assertEqual(len(failures), 1)

    async def test_playwright_renders_block_mode_with_zero_dom_leaks(self):
        data = {
            "is_block_mode": True,
            "title": "Холодная война (1946–1991)",
            "subject": "Всемирная история",
            "audience_level": "10 класс",
            "grade": 10,
            "language": "ru",
            "document_mode": "exam_prep",
            "include_exam": False,
            "design_theme": {
                "archetype": "historical_chronicle",
                "primary_hex": "#7C2D12",
                "accent_hex": "#92400E",
                "soft_bg_hex": "#FAF8F5",
                "tint_bg_hex": "#FEF3C7",
            },
            "how_to_use_items": [
                "Сопоставляйте хронологию с историческими источниками.",
            ],
            "chapters": [
                {
                    "chapter_num": 1,
                    "title": "Истоки биполярного мира",
                    "learning_goal": "Проанализировать предпосылки биполярной конфронтации",
                    "subtopics": ["Ялтинско-Потсдамская система", "Фултонская речь"],
                    "blocks": [
                        {
                            "type": "definition_list",
                            "items": [
                                {
                                    "term": "Биполярный мир",
                                    "definition": "Геополитическое устройство с двумя сверхдержавами.",
                                }
                            ],
                        },
                        {
                            "type": "prose",
                            "subheading": "Кризис союзничества",
                            "paragraphs": [
                                "После 1945 года противоречия между СССР и США обострились."
                            ],
                        },
                        {
                            "type": "timeline",
                            "title": "Ключевые вехи 1945–1949 гг.",
                            "events": [
                                {
                                    "date": "Март 1946",
                                    "title": "Речь У. Черчилля в Фултоне",
                                    "significance": "Метафора «железного занавеса».",
                                }
                            ],
                        },
                        {
                            "type": "primary_source",
                            "source_title": "Доктрина Трумэна",
                            "author_or_origin": "Вашингтон",
                            "year": "1947",
                            "excerpt": "Поддержка свободных народов.",
                            "analysis_questions": ["Как документ изменил внешнюю политику США?"],
                        },
                        {
                            "type": "self_check",
                            "questions": [
                                {
                                    "q_id": "1.1",
                                    "question": "В каком году прозвучала Фултонская речь?",
                                    "hint": "Вскоре после Потсдама",
                                    "answer": "5 марта 1946 года",
                                }
                            ],
                        },
                    ],
                }
            ],
            "self_check_appendix": [
                {
                    "chapter_num": 1,
                    "q_id": "1.1",
                    "question": "В каком году прозвучала Фултонская речь?",
                    "answer": "5 марта 1946 года",
                }
            ],
            "synthesis_sheet": {
                "title": "Рубежные даты и понятия",
                "summary_kind": "chronology_and_personalities",
                "primary_items": [
                    {
                        "label": "1949 г.",
                        "value": "Создание НАТО",
                        "note": "Военно-политический блок Запада",
                    }
                ],
                "critical_distinctions": [
                    {
                        "concept_a": "Доктрина Трумэна",
                        "concept_b": "План Маршалла",
                        "key_difference": "Военно-политическое сдерживание против экономической помощи",
                    }
                ],
                "cause_effect_chains": [
                    {
                        "trigger": "Атомная монополия",
                        "mechanism": "Гонка вооружений",
                        "outcome": "Ядерный паритет",
                    }
                ],
            },
            "glossary": [{"kz": "Қырғи-қабақ соғыс", "ru": "Холодная война", "en": "Cold War"}],
        }
        pdf_bytes = await render_handbook_pdf_playwright(data, language="ru")
        self.assertGreater(len(pdf_bytes), 15_000)
        audit = data.get("_last_dom_audit", {})
        self.assertEqual(audit.get("katexErrorCount", 0), 0)
        self.assertEqual(audit.get("leaks", []), [])

        reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
        text = "\n".join(p.extract_text() or "" for p in reader.pages)
        self.assertIn("Всемирная история", text)
        self.assertNotIn("@@TOC:", text)
        self.assertNotIn("выводом формул", text.lower())


if __name__ == "__main__":
    unittest.main()
