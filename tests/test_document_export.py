"""Unit tests for multi-format document exporters (PDF, DOCX, HTML)."""

import io
import unittest

import docx
import pypdf

from app.document_export import export_docx, export_html, export_pdf
from app.infographics import generate_infographic_png, generate_infographic_svg


class TestDocumentExport(unittest.TestCase):
    def setUp(self):
        self.sample_notes = {
            "title": "Закон Кулона и электростатика",
            "subject": "Физика",
            "formulas": [
                "F = k · |q₁ · q₂| / r²",
                "k ≈ 9 · 10⁹ Н·м²/Кл²",
            ],
            "summary": (
                "📌 **Закон Кулона**\n"
                "Сила взаимодействия двух точечных неподвижных зарядов в вакууме.\n\n"
                "📐 **Формула:**\n"
                "F = k · (|q₁| · |q₂|) / r²\n"
                "• F — сила Кулона (Н)\n"
                "• q₁, q₂ — величины зарядов (Кл)\n\n"
                "✍️ **Пример задачи:**\n"
                "Два заряда q₁ = 2 мкКл и q₂ = 4 мкКл на расстоянии 0.2 м.\n"
                "Решение: F = 1.8 Н."
            ),
            "cards": [
                {
                    "q": "Как изменится сила Кулона при увеличении расстояния в 2 раза?",
                    "a": "Уменьшится в 4 раза.",
                },
                {
                    "q": "В чем измеряется электрический заряд?",
                    "a": "В Кулонах (Кл).",
                },
            ],
        }
        self.png_bytes = generate_infographic_png("Закон Кулона", "Физика")
        self.svg_str = generate_infographic_svg("Закон Кулона", "Физика")

    def test_export_pdf_with_infographic(self):
        pdf_bytes = export_pdf(self.sample_notes, infographic_png=self.png_bytes)
        self.assertIsInstance(pdf_bytes, bytes)
        self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
        self.assertGreater(len(pdf_bytes), 3000)

        reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
        self.assertGreaterEqual(len(reader.pages), 1)
        full_text = " ".join([page.extract_text() or "" for page in reader.pages])
        self.assertTrue("Кулон" in full_text or "Физика" in full_text)

    def test_export_pdf_without_infographic(self):
        pdf_bytes = export_pdf(self.sample_notes, infographic_png=None)
        self.assertIsInstance(pdf_bytes, bytes)
        self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
        self.assertGreater(len(pdf_bytes), 1000)

    def test_export_docx_with_infographic(self):
        docx_bytes = export_docx(self.sample_notes, infographic_png=self.png_bytes)
        self.assertIsInstance(docx_bytes, bytes)
        self.assertTrue(docx_bytes.startswith(b"PK\x03\x04"))
        self.assertGreater(len(docx_bytes), 5000)

        doc = docx.Document(io.BytesIO(docx_bytes))
        text = "\n".join([p.text for p in doc.paragraphs])
        self.assertIn("Закон Кулона", text)
        self.assertIn("физика", text.lower())
        self.assertIn("Карточки для самопроверки", text)

    def test_export_docx_without_infographic(self):
        docx_bytes = export_docx(self.sample_notes, infographic_png=None)
        self.assertIsInstance(docx_bytes, bytes)
        self.assertTrue(docx_bytes.startswith(b"PK\x03\x04"))

        doc = docx.Document(io.BytesIO(docx_bytes))
        text = "\n".join([p.text for p in doc.paragraphs])
        self.assertIn("Закон Кулона", text)

    def test_export_html_with_svg(self):
        html_str = export_html(self.sample_notes, infographic_svg=self.svg_str)
        self.assertIsInstance(html_str, str)
        self.assertIn("<!DOCTYPE html>", html_str)
        self.assertIn("<html", html_str)
        self.assertIn("Закон Кулона", html_str)
        self.assertIn("<svg", html_str)
        self.assertIn("Карточки для самопроверки", html_str)

    def test_export_html_without_svg(self):
        html_str = export_html(self.sample_notes, infographic_svg=None)
        self.assertIsInstance(html_str, str)
        self.assertIn("<!DOCTYPE html>", html_str)
        self.assertIn("Закон Кулона", html_str)
        self.assertNotIn("<svg", html_str)
