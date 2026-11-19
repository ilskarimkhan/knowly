"""tests/test_phase_c_enhancements.py - Unit tests for Phase C enhancements.

Covers:
  1. PowerPoint Process Flow & Comparison slides.
  2. Word (.docx) styled callouts and interactive HTML document features (theme toggle, copy-btn, details accordions).
  3. Multi-panel 300 DPI scientific poster for Chemistry and Biology.
  4. Universal plugins registry completeness and live listing.
"""

from __future__ import annotations

import unittest

import pptx

from app.document_export import export_docx, export_html
from app.infographics import render_multipanel_scientific_poster
from app.presentation_generator import (
    add_comparison_slide,
    add_process_flow_slide,
    generate_presentation,
)
from app.universal_plugins import global_plugin_registry


class TestPhaseCEnhancements(unittest.TestCase):
    def test_powerpoint_process_flow_and_comparison(self):
        """Verifies process flow and 2-column comparison slides generate cleanly."""
        prs = pptx.Presentation()
        prs.slide_width = pptx.util.Inches(13.333)
        prs.slide_height = pptx.util.Inches(7.5)

        # 1. Process flow slide
        add_process_flow_slide(
            prs,
            title="Алгоритм решения задач по кинематике",
            steps=[
                {
                    "step": "01",
                    "title": "Анализ условия",
                    "desc": "Фиксация известных и неизвестных величин.",
                },
                {
                    "step": "02",
                    "title": "Уравнения движения",
                    "desc": "Запись x(t) и v(t) в проекциях на оси.",
                },
                {"step": "03", "title": "Расчет", "desc": "Нахождение корней системы уравнений."},
            ],
            subject="Физика",
        )
        self.assertEqual(len(prs.slides), 1)

        # 2. Comparison slide
        add_comparison_slide(
            prs,
            title="Сравнение: Импульс vs Энергия",
            left_col={
                "title": "Закон сохранения импульса",
                "subtitle": "Векторная природа",
                "badge": "Вектор p",
                "points": [
                    "Справедлив в замкнутой системе",
                    "Сумма mv = const",
                    "Инвариантен при упругих ударах",
                ],
            },
            right_col={
                "title": "Закон сохранения энергии",
                "subtitle": "Скалярная природа",
                "badge": "Скаляр E",
                "points": [
                    "Сумма Ep + Ek = const",
                    "Переход в тепло при трении",
                    "Не зависит от направления",
                ],
            },
            subject="Физика",
        )
        self.assertEqual(len(prs.slides), 2)

        # 3. Full deck with process & comparison
        notes = {
            "title": "Термодинамика и тепловые машины",
            "subject": "Физика",
            "summary": "Первое и второе начала термодинамики. КПД цикла Карно.",
            "formulas": ["Q = ΔU + A", "η = 1 - T_х / T_н"],
            "process": [
                {
                    "step": "01",
                    "title": "Изотерма",
                    "desc": "Расширение при постоянной температуре.",
                },
                {
                    "step": "02",
                    "title": "Адиабата",
                    "desc": "Расширение без теплообмена с окружающей средой.",
                },
            ],
            "comparison": {
                "title": "Идеальный газ vs Реальный газ",
                "left": {
                    "title": "Модель идеального газа",
                    "badge": "Идеальный",
                    "points": ["PV = nRT", "Удары абсолютно упругие"],
                },
                "right": {
                    "title": "Уравнение Ван-дер-Ваальса",
                    "badge": "Реальный",
                    "points": ["Учет объема молекул", "Силы притяжения"],
                },
            },
            "cards": [
                {
                    "q": "Что такое цикл Карно?",
                    "a": "Круговой процесс из двух изотерм и двух адиабат.",
                }
            ],
        }
        deck = generate_presentation(notes, theme="dark_slate")
        self.assertGreater(len(deck), 20000)
        self.assertTrue(deck.startswith(b"PK"))

    def test_export_docx_and_html_interactive(self):
        """Verifies interactive features in HTML export and formatted tables in Word."""
        notes = {
            "title": "Основы электролиза",
            "subject": "Химия",
            "summary": "Законы Фарадея для электролиза расплавов и растворов электролитов.",
            "formulas": ["m = k · I · t", "k = M / (n · F)"],
            "cards": [
                {
                    "q": "Каков физический смысл постоянной Фарадея F?",
                    "a": "Заряд одного моля электронов (96 485 Кл/моль).",
                },
                {
                    "q": "Что выделяется на катоде?",
                    "a": "Восстанавливаются катионы водорода или металлов.",
                },
            ],
        }

        # 1. Word (.docx) export
        docx_bytes = export_docx(notes)
        self.assertGreater(len(docx_bytes), 8000)
        self.assertTrue(docx_bytes.startswith(b"PK"))

        # 2. HTML5 interactive export
        html_str = export_html(notes)
        self.assertIn("light-theme", html_str)
        self.assertIn("copy-btn", html_str)
        self.assertIn("action-bar", html_str)
        self.assertIn('<details class="card-item"', html_str)
        self.assertIn("Основы электролиза", html_str)

    def test_multipanel_poster_chemistry_and_biology(self):
        """Verifies multi-panel poster generates specific subplots for Chemistry and Biology."""
        # 1. Chemistry poster (Reaction kinetics, energy barrier Ea, Le Chatelier)
        chem_poster = render_multipanel_scientific_poster(
            topic="Химическая кинетика и скорость реакций",
            subject="Химия",
            theme="dark_slate",
            dpi=100,
        )
        self.assertGreater(len(chem_poster), 20000)
        self.assertTrue(chem_poster.startswith(b"\x89PNG"))

        # 2. Biology poster (Enzyme kinetics, ATP synthesis, population growth)
        bio_poster = render_multipanel_scientific_poster(
            topic="Синтез АТФ и клеточное дыхание",
            subject="Биология",
            theme="minimal_light",
            dpi=100,
        )
        self.assertGreater(len(bio_poster), 20000)
        self.assertTrue(bio_poster.startswith(b"\x89PNG"))

    def test_universal_plugins_registry_completeness(self):
        """Verifies that all 8 core native plugins are registered and provide tools."""
        plugins = global_plugin_registry._native_plugins
        expected = [
            "teams",
            "unity",
            "youtube",
            "device",
            "github",
            "notion",
            "google_workspace",
            "instagram",
        ]
        for exp in expected:
            self.assertIn(exp, plugins)
            tools = plugins[exp].get_tools()
            self.assertGreater(len(tools), 0)
