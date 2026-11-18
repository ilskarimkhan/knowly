"""tests/test_premium_artifacts.py - Unit tests for Phase A premium artifacts generation."""

from __future__ import annotations

import unittest

from app.document_export import export_pdf
from app.presentation_generator import generate_presentation, get_subject_palette
from app.research_engine import ResearchReport, ResearchSection, SourceReference
from app.sheets_generator import generate_checklist_workbook, generate_spreadsheet


class TestPremiumArtifacts(unittest.TestCase):
    def test_presentation_themes_and_kpi(self):
        palette_dark = get_subject_palette("Физика", theme="dark_slate")
        self.assertTrue(palette_dark.get("is_dark"))
        self.assertIn("slide_bg", palette_dark)

        palette_light = get_subject_palette("Биология", theme="minimal_light")
        self.assertFalse(palette_light.get("is_dark"))

        notes = {
            "title": "Теория относительности",
            "subject": "Физика",
            "summary": "Специальная теория относительности Эйнштейна.\n\nПространство и время образуют единый континуум.",
            "formulas": [r"E = mc^2", r"\Delta t = \Delta t_0 / \sqrt{1 - v^2/c^2}"],
            "metrics": [
                {
                    "val": "c ≈ 3·10⁸ м/с",
                    "label": "Скорость света",
                    "desc": "Инвариантная скорость в вакууме",
                },
                {
                    "val": "100%",
                    "label": "Релятивистская точность",
                    "desc": "Подтверждено экспериментами GPS",
                },
            ],
            "cards": [
                {
                    "q": "В чем суть СТО?",
                    "a": "Законы физики одинаковы во всех ИСО, скорость света постоянна.",
                }
            ],
        }

        # Generate Dark Slate presentation
        dark_pptx = generate_presentation(notes, theme="dark_slate")
        self.assertGreater(len(dark_pptx), 10000)
        self.assertTrue(dark_pptx.startswith(b"PK"))

        # Generate Minimal Light presentation
        light_pptx = generate_presentation(notes, theme="minimal_light")
        self.assertGreater(len(light_pptx), 10000)
        self.assertTrue(light_pptx.startswith(b"PK"))

    def test_pdf_numbered_canvas_and_cyrillic(self):
        notes = {
            "title": "Закон Всемирного Тяготения",
            "subject": "Астрофизика",
            "summary": "Гравитационное взаимодействие материальных точек.\n\nСила направлена вдоль линии, соединяющей центры масс.",
            "formulas": [r"F = G \cdot m_1 m_2 / r^2"],
            "cards": [
                {"q": "Чему равна гравитационная постоянная G?", "a": "G ≈ 6,674·10⁻¹¹ Н·м²/кг²."}
            ],
        }
        pdf_bytes = export_pdf(notes)
        self.assertGreater(len(pdf_bytes), 5000)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))

    def test_checklist_spreadsheet_generation(self):
        items = [
            {
                "title": "Повторить постулаты Бора",
                "priority": "Высокий",
                "status": "Выполнено",
                "due": "Сегодня",
            },
            {
                "title": "Решить тест по фотоэффекту",
                "priority": "Средний",
                "status": "В процессе",
                "due": "Завтра",
            },
            {
                "title": "Подготовить конспект по ядерной физике",
                "priority": "Низкий",
                "status": "Не начато",
                "due": "Пятница",
            },
        ]
        b1 = generate_checklist_workbook(title="План недели", items=items, subject="Физика")
        self.assertGreater(len(b1), 4000)
        self.assertTrue(b1.startswith(b"PK"))

        b2 = generate_spreadsheet({"title": "Список задач", "items": items, "subject": "Физика"})
        self.assertGreater(len(b2), 4000)
        self.assertTrue(b2.startswith(b"PK"))

    def test_research_report_tradeoffs_and_exports(self):
        rep = ResearchReport(
            topic="Квантовые компьютеры",
            subject="Информатика",
            executive_summary="Квантовые компьютеры используют кубиты и суперпозицию для решения NP-трудных задач.",
            sections=[
                ResearchSection(
                    heading="Алгоритм Шора",
                    content="Факторизация больших чисел за полиномиальное время.",
                    key_takeaways=["Экспоненциальное ускорение", "Угроза криптосистеме RSA"],
                )
            ],
            sources=[
                SourceReference(
                    source_id=1,
                    title="IBM Quantum Documentation",
                    url="https://quantum-computing.ibm.com",
                    domain="ibm.com",
                    snippet="Superconducting qubits and quantum circuits",
                )
            ],
            formulas=[r"|\psi\rangle = \alpha |0\rangle + \beta |1\rangle"],
            tradeoffs=[
                {
                    "option": "Сверхпроводящие кубиты (IBM, Google)",
                    "pros": ["Высокая скорость квантовых гейтов"],
                    "cons": ["Требуется охлаждение до 15 мК (криостаты)"],
                }
            ],
        )

        md = rep.to_markdown()
        self.assertIn("Сверхпроводящие кубиты", md)
        self.assertIn("Преимущества:", md)
        self.assertIn("Ограничения:", md)

        pdf_bytes = rep.export_pdf()
        self.assertGreater(len(pdf_bytes), 5000)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))

        xlsx_bytes = rep.export_xlsx()
        self.assertGreater(len(xlsx_bytes), 4000)
        self.assertTrue(xlsx_bytes.startswith(b"PK"))


if __name__ == "__main__":
    unittest.main()
