"""tests/test_sheets_generator.py - Verification tests for Phase 2.3 Excel Spreadsheet Generator.

Verifies:
  - String sanitization (_clean_str) for spreadsheet cells.
  - Column auto-fitting (auto_fit_columns).
  - Kinematics calculation sheet (formulas, time series, LineChart).
  - Coulomb electrostatic sheet (hyperbolic distance formulas, summary metrics).
  - Study progress gradebook sheet (SUM, AVERAGE, COUNTIF, BarChart).
  - Reference handbook sheet (theory notes, formulas, flashcards).
  - Workbook generation (bytes output, file export, two-sheet structure).
  - Document export alias (export_xlsx in app.document_export).
  - Chat action intent recognition for tables and spreadsheets.
  - Telegram format actions recognition and button presence for XLSX.
"""

from __future__ import annotations

import io
import os
import tempfile
import unittest
from uuid import uuid4

import openpyxl

from app.chat_actions import parse_task_intent
from app.document_export import export_xlsx
from app.sheets_generator import (
    _clean_str,
    auto_fit_columns,
    build_coulomb_sheet,
    build_kinematics_sheet,
    build_reference_sheet,
    build_study_progress_sheet,
    generate_spreadsheet,
)
from app.telegram_format_actions import format_buttons, recognizes


class TestSheetsGenerator(unittest.TestCase):
    def test_clean_str(self):
        """Verifies markdown stripping while preserving text contents."""
        self.assertEqual(_clean_str(None), "")
        self.assertEqual(_clean_str(""), "")
        self.assertEqual(
            _clean_str("📌 **Ускорение:** `a = dv/dt`"),
            "📌 Ускорение: a = dv/dt",
        )
        self.assertEqual(
            _clean_str("## Закон Кулона\n### Формула"),
            "Закон Кулона\nФормула",
        )

    def test_auto_fit_columns(self):
        """Verifies dynamic column width assignment."""
        wb = openpyxl.Workbook()
        ws = wb.active
        ws["A1"] = "Short"
        ws["B1"] = "This is a significantly longer header label for testing"
        auto_fit_columns(ws, min_width=10, max_width=50)

        self.assertGreaterEqual(ws.column_dimensions["A"].width, 10)
        self.assertGreaterEqual(ws.column_dimensions["B"].width, 30)

    def test_build_kinematics_sheet(self):
        """Verifies kinematics simulation sheet with formulas and LineChart."""
        wb = openpyxl.Workbook()
        build_kinematics_sheet(wb, title="Кинематика прямолинейного движения", subject="Физика")

        ws = wb["Модель движения"]
        self.assertIn("КИНЕМАТИКА", str(ws["A1"].value))
        self.assertIn("Начальная скорость", str(ws["A5"].value))
        self.assertEqual(ws["B5"].value, 12.0)

        # Verify formula presence in time series calculation rows
        has_velocity_formula = any(
            "=B$5+B$6*A" in str(cell.value) for row in ws.rows for cell in row
        )
        self.assertTrue(has_velocity_formula)

        has_distance_formula = any("0.5*B$6" in str(cell.value) for row in ws.rows for cell in row)
        self.assertTrue(has_distance_formula)

        # Verify summary formulas
        has_average = any("AVERAGE" in str(cell.value) for row in ws.rows for cell in row)
        self.assertTrue(has_average)
        has_max = any("MAX" in str(cell.value) for row in ws.rows for cell in row)
        self.assertTrue(has_max)

        # Verify embedded LineChart
        self.assertGreaterEqual(len(ws._charts), 1)
        chart = ws._charts[0]
        self.assertIn("скорости", str(chart.title).lower())

    def test_build_coulomb_sheet(self):
        """Verifies Coulomb electrostatic force calculation sheet."""
        wb = openpyxl.Workbook()
        build_coulomb_sheet(wb, title="Закон Кулона", subject="Физика")

        ws = wb["Закон Кулона"]
        self.assertIn("ЗАКОН КУЛОНА", str(ws["A1"].value))
        self.assertIn("Заряд q₁", str(ws["A6"].value))

        # Verify formula in calculation rows: F = k * q1 * q2 / r^2
        has_force_formula = any("B$5*B$6*B$7" in str(cell.value) for row in ws.rows for cell in row)
        self.assertTrue(has_force_formula)

        # Verify summary formulas
        has_average = any("AVERAGE" in str(cell.value) for row in ws.rows for cell in row)
        self.assertTrue(has_average)

        # Verify embedded chart
        self.assertGreaterEqual(len(ws._charts), 1)

    def test_build_study_progress_sheet(self):
        """Verifies study progress and gradebook sheet with SUM, AVERAGE, COUNTIF."""
        wb = openpyxl.Workbook()
        build_study_progress_sheet(wb, title="Учебный план и успеваемость", subject="Биология")

        ws = wb["Учебный прогресс"]
        self.assertIn("УЧЕБНЫЙ ПЛАН", str(ws["A1"].value))

        # Check summary row formulas
        has_sum = any("SUM(" in str(cell.value) for row in ws.rows for cell in row)
        self.assertTrue(has_sum)

        has_avg = any("AVERAGE(" in str(cell.value) for row in ws.rows for cell in row)
        self.assertTrue(has_avg)

        has_countif = any("COUNTIF(" in str(cell.value) for row in ws.rows for cell in row)
        self.assertTrue(has_countif)

        # Verify embedded BarChart
        self.assertGreaterEqual(len(ws._charts), 1)
        self.assertIn("освоения", str(ws._charts[0].title).lower())

    def test_build_reference_sheet(self):
        """Verifies reference handbook sheet (Sheet 2)."""
        wb = openpyxl.Workbook()
        notes = {
            "title": "Равноускоренное движение",
            "summary": "Движение с постоянным вектором ускорения.",
            "formulas": ["v = v_0 + at", "S = v_0 t + at^2 / 2"],
            "cards": [
                {"q": "Что такое ускорение?", "a": "Быстрота изменения скорости."},
            ],
        }
        build_reference_sheet(wb, notes=notes, title="Кинематика", subject="Физика")

        ws = wb["Справочник и теория"]
        self.assertIn("ТЕОРЕТИЧЕСКИЙ СПРАВОЧНИК", str(ws["A1"].value))
        # Formulas section
        found_formula = any("v = v_0 + at" in str(cell.value) for row in ws.rows for cell in row)
        self.assertTrue(found_formula)

        # Question section
        found_q = any("Что такое ускорение?" in str(cell.value) for row in ws.rows for cell in row)
        self.assertTrue(found_q)

    def test_generate_spreadsheet_bytes_and_file(self):
        """Verifies end-to-end workbook generation as bytes and disk file."""
        notes = {
            "title": "Закон Кулона и напряженность поля",
            "subject": "Физика",
            "summary": "Сила электростатического взаимодействия двух точечных зарядов.",
            "formulas": ["F = k * |q1 * q2| / r^2"],
        }
        raw_bytes = generate_spreadsheet(notes=notes)
        self.assertTrue(raw_bytes.startswith(b"PK\x03\x04"))  # Valid ZIP / XLSX signature

        # Inspect generated workbook from bytes
        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes))
        self.assertIn("Закон Кулона", wb.sheetnames)
        self.assertIn("Справочник и теория", wb.sheetnames)

        # Test writing to file path
        with tempfile.TemporaryDirectory() as tmpdir:
            file_path = os.path.join(tmpdir, "test_coulomb.xlsx")
            generate_spreadsheet(notes=notes, output_path=file_path)
            self.assertTrue(os.path.exists(file_path))
            self.assertGreater(os.path.getsize(file_path), 1000)

    def test_export_xlsx_alias(self):
        """Verifies export_xlsx alias in app.document_export."""
        notes = {
            "title": "Успеваемость по модулям",
            "subject": "Общее",
        }
        xlsx_bytes = export_xlsx(notes)
        self.assertTrue(xlsx_bytes.startswith(b"PK\x03\x04"))
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
        self.assertIn("Учебный прогресс", wb.sheetnames)

    def test_chat_actions_sheets_intent(self):
        """Verifies chat intent parsing for table and spreadsheet requests."""
        prompts = [
            "Сделай расчетную таблицу по кинематике",
            "Подготовь excel файл с формулами по физике",
            "Сгенерируй таблицу успеваемости в xlsx",
        ]
        for p in prompts:
            intent = parse_task_intent(p, user_id="user_1")
            self.assertIsNotNone(intent)
            self.assertEqual(intent.get("action"), "notes")
            self.assertEqual(intent.get("format"), "xlsx")

    def test_telegram_format_actions_xlsx(self):
        """Verifies Telegram format buttons and callback recognition for XLSX."""
        doc_uuid = str(uuid4())
        callback_data = f"dl:xlsx:{doc_uuid}"

        self.assertTrue(recognizes(callback_data))

        # Check button keyboard generation
        btns = format_buttons(doc_uuid)
        kb = btns.get("inline_keyboard", [])
        all_callbacks = [b["callback_data"] for row in kb for b in row]
        self.assertTrue(any(f"dl:xlsx:{doc_uuid}" in cb for cb in all_callbacks))


if __name__ == "__main__":
    unittest.main()
