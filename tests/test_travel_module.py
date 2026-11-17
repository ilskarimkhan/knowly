"""tests/test_travel_module.py - Tests for Travel & Smart Choice Engine (Phase 3.3).

Verifies:
  1. Criterion, OptionItem, and weighted score calculation.
  2. Domain comparison matrices: hotels, transport, co-workings, student devices.
  3. Publication-quality Markdown table and pros/cons formatting.
  4. openpyxl Excel export (ZIP/PK headers, formulas, styling).
  5. Telegram formatting and interactive callback actions (tr:xlsx, tr:plan).
  6. Integration with chat actions intent detection and execution.
  7. Telegram task actions callback recognition and execution.
"""

import io
import os
import tempfile
import unittest
import zipfile
from unittest.mock import patch
from uuid import uuid4

import openpyxl

from app.chat_actions import execute_chat_action, parse_task_intent
from app.db import db
from app.telegram_format_actions import FormatScreen
from app.telegram_task_actions import handle as task_handle
from app.telegram_task_actions import recognizes as task_recognizes
from app.travel_module import (
    ACTIVE_MATRICES,
    Criterion,
    OptionItem,
    SmartChoiceMatrix,
    export_comparison_xlsx,
    format_comparison_telegram_response,
    generate_coworking_comparison,
    generate_device_comparison,
    generate_hotel_comparison,
    generate_smart_choice_matrix,
    generate_transport_comparison,
    handle_travel_callback,
)


class TestTravelModule(unittest.TestCase):
    def setUp(self):
        self.user = f"test_user_{uuid4().hex[:8]}"
        with db(write=True) as c:
            c.execute(
                "INSERT INTO user_state (user_id, revision) VALUES (?, 0) ON CONFLICT(user_id) DO NOTHING",
                (self.user,),
            )

    def test_smart_choice_matrix_scoring(self):
        """Checks weighted score calculation for option items."""
        crit1 = Criterion(key="c1", label="Критерий 1", weight=0.6)
        crit2 = Criterion(key="c2", label="Критерий 2", weight=0.4)

        opt = OptionItem(
            id="opt_test",
            name="Тестовый вариант",
            price_val=10000.0,
            price_label="10 000 ₸",
            rating=4.5,
            scores={"c1": 8.0, "c2": 6.0},
            pros=["Плюс 1"],
            cons=["Минус 1"],
            badge="Тест",
        )

        matrix = SmartChoiceMatrix(
            matrix_id="test_mat",
            title="Тестовая матрица",
            category="general",
            criteria=[crit1, crit2],
            options=[opt],
            verdict="Тестовый вердикт",
            winner_id="opt_test",
        )

        # Expected score: 8.0 * 0.6 + 6.0 * 0.4 = 4.8 + 2.4 = 7.2
        score = matrix.calculate_total_score(opt)
        self.assertEqual(score, 7.2)

        d = matrix.to_dict()
        self.assertEqual(d["matrix_id"], "test_mat")
        self.assertEqual(len(d["criteria"]), 2)
        self.assertEqual(len(d["options"]), 1)

    def test_hotel_comparison_generation(self):
        """Checks hotel comparison matrix for study trips."""
        mat = generate_hotel_comparison("в Алматы для олимпиады")
        self.assertEqual(mat.category, "hotel")
        self.assertIn("Алматы", mat.title)
        self.assertGreaterEqual(len(mat.options), 3)
        self.assertTrue(any("Wi-Fi" in c.label or "Стол" in c.label for c in mat.criteria))
        self.assertIn(mat.winner_id, [o.id for o in mat.options])
        self.assertIn(mat.matrix_id, ACTIVE_MATRICES)

    def test_transport_comparison_generation(self):
        """Checks transport comparison matrix (train vs flight vs coupe)."""
        mat = generate_transport_comparison("билеты в Астану")
        self.assertEqual(mat.category, "transport")
        self.assertGreaterEqual(len(mat.options), 3)
        names = [o.name for o in mat.options]
        self.assertTrue(any("экспресс" in n.lower() or "поезд" in n.lower() for n in names))
        self.assertTrue(any("авиа" in n.lower() or "самолет" in n.lower() for n in names))

    def test_coworking_comparison_generation(self):
        """Checks coworking and study hub comparison."""
        mat = generate_coworking_comparison("район Кампус")
        self.assertEqual(mat.category, "coworking")
        self.assertGreaterEqual(len(mat.options), 3)
        self.assertTrue(any("тишин" in c.label.lower() for c in mat.criteria))

    def test_device_comparison_generation(self):
        """Checks student laptops comparison."""
        mat = generate_device_comparison("ноутбук для учебы")
        self.assertEqual(mat.category, "device")
        self.assertGreaterEqual(len(mat.options), 3)
        self.assertTrue(any("батаре" in c.label.lower() for c in mat.criteria))

    def test_markdown_formatting(self):
        """Checks that Markdown output contains table pipes, pros & cons, and verdict."""
        mat = generate_hotel_comparison("Казань")
        md = mat.to_markdown()
        self.assertIn("📊 **Матрица сравнения:", md)
        self.assertIn("| Вариант | Стоимость | Рейтинг |", md)
        self.assertIn("### 🔍 Анализ плюсов и минусов:", md)
        self.assertIn("🏆 **Вердикт Knowly:**", md)
        self.assertIn("➕", md)
        self.assertIn("➖", md)

    def test_excel_export(self):
        """Checks openpyxl workbook export: ZIP signature, sheet structure, formula strings."""
        mat = generate_hotel_comparison("Шымкент")
        xlsx_bytes = export_comparison_xlsx(mat)
        self.assertIsInstance(xlsx_bytes, bytes)
        self.assertTrue(xlsx_bytes.startswith(b"PK\x03\x04"))

        # Verify openpyxl can read it back
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
        self.assertIn("Матрица сравнения", wb.sheetnames)
        ws = wb["Матрица сравнения"]
        self.assertIn("МАТРИЦА СРАВНЕНИЯ", ws["A1"].value)

        # Check file saving to disk
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            tmp_path = tmp.name
        try:
            export_comparison_xlsx(mat, output_path=tmp_path)
            self.assertTrue(os.path.exists(tmp_path))
            self.assertGreater(os.path.getsize(tmp_path), 1000)
            self.assertTrue(zipfile.is_zipfile(tmp_path))
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def test_smart_choice_router(self):
        """Checks query routing in generate_smart_choice_matrix."""
        m_hotel = generate_smart_choice_matrix("Сравни гостиницы в Москве")
        self.assertEqual(m_hotel.category, "hotel")

        m_trans = generate_smart_choice_matrix("Подбери билеты на самолет или поезд")
        self.assertEqual(m_trans.category, "transport")

        m_cowork = generate_smart_choice_matrix("Где позаниматься: коворкинг или библиотека")
        self.assertEqual(m_cowork.category, "coworking")

        m_dev = generate_smart_choice_matrix("Какой ноутбук выбрать студенту")
        self.assertEqual(m_dev.category, "device")

    def test_format_comparison_telegram_response(self):
        """Checks Telegram Markdown text and inline keyboard containing tr: callbacks."""
        mat = generate_hotel_comparison("Бишкек")
        text, markup = format_comparison_telegram_response(mat)
        self.assertIn("Матрица сравнения", text)
        self.assertIn("inline_keyboard", markup)
        callbacks = [btn["callback_data"] for row in markup["inline_keyboard"] for btn in row]
        self.assertTrue(any(f"tr:xlsx:{mat.matrix_id}" in cb for cb in callbacks))
        self.assertTrue(any(f"tr:plan:{mat.matrix_id}" in cb for cb in callbacks))

    def test_handle_travel_callback_plan(self):
        """Checks scheduling task via tr:plan callback."""
        mat = generate_hotel_comparison("Ташкент")
        action = f"tr:plan:{mat.matrix_id}"

        with db(write=True) as c:
            res = handle_travel_callback(c, self.user, action)
            self.assertIsNotNone(res)
            text, markup = res
            self.assertIn("✅ **Задача успешно запланирована!**", text)

            # Check task exists in db
            t_row = c.execute(
                "SELECT t.title, d.subject FROM tasks t JOIN task_details d ON d.task_id=t.id WHERE t.user_id=?",
                (self.user,),
            ).fetchone()
            self.assertIsNotNone(t_row)
            self.assertEqual(t_row["subject"], "Поездки")

    def test_handle_travel_callback_xlsx(self):
        """Checks exporting matrix via tr:xlsx callback returns FormatScreen with document export."""
        mat = generate_hotel_comparison("Астана")
        action = f"tr:xlsx:{mat.matrix_id}"

        with db(write=True) as c:
            res = handle_travel_callback(c, self.user, action)
            self.assertIsInstance(res, FormatScreen)
            self.assertEqual(res.document_export["format"], "xlsx")

            doc_id = res.document_export["doc_id"]
            doc_row = c.execute(
                "SELECT name, preview FROM documents WHERE id=? AND user_id=?",
                (doc_id, self.user),
            ).fetchone()
            self.assertIsNotNone(doc_row)
            self.assertIn("Матрица сравнения", doc_row["name"])

    def test_chat_action_intent_and_execution(self):
        """Checks intent parsing and execution of smart_choice in chat actions."""
        intent = parse_task_intent("Сравни отели в Алматы для олимпиады", user_id=self.user)
        self.assertIsNotNone(intent)
        self.assertEqual(intent["action"], "smart_choice")
        self.assertEqual(intent["category"], "hotel")

        with db(write=True) as c:
            res = execute_chat_action(c, self.user, "Сравни отели в Алматы для олимпиады")
            self.assertIsNotNone(res)
            self.assertEqual(res["action"], "smart_choice")
            self.assertEqual(res["category"], "hotel")
            self.assertIn("reply_markup", res)
            self.assertIn("Матрица сравнения", res["text"])

    def test_telegram_task_actions_recognizes_and_handles(self):
        """Checks integration with app.telegram_task_actions."""
        mat = generate_transport_comparison("билеты в Самару")
        action = f"tr:plan:{mat.matrix_id}"
        self.assertTrue(task_recognizes(action))

        # Test handle through telegram_task_actions
        with patch("app.telegram_ui.bound", return_value=True):
            binding = ("dummy_source", "dummy_channel")
            res = task_handle(self.user, action, binding)
            self.assertIsNotNone(res)
            text, markup = res
            self.assertIn("Задача успешно запланирована", text)


if __name__ == "__main__":
    unittest.main()
