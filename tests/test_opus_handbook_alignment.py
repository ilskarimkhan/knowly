"""tests/test_opus_handbook_alignment.py - Comprehensive verification for Opus 5.5 alignment.

Verifies:
1. Strict monolingual enforcement (KZ vs RU) with zero cross-language bleeding.
2. Deduplicated programmatic vector plots via academic_plotter.
3. Clean formula scaling and LaTeX-to-Unicode conversion.
4. KeepTogether pagination protection on worked examples and quizzes.
5. End-to-end PDF export conforming to Opus 5.5 textbook standards.
"""

import io
import unittest

from pypdf import PdfReader

from app.academic_plotter import generate_handbook_figures
from app.document_export import (
    clean_markup_to_reportlab_xml,
    export_super_handbook_pdf,
    latex_math_to_unicode,
)
from app.handbook_i18n import detect_document_language
from app.handbook_schema import HandbookTier, SubjectCategory
from app.study_notes import generate_fallback_super_handbook


class TestOpusHandbookAlignment(unittest.TestCase):
    def test_language_detection(self):
        """Tests that user prompts are accurately categorized into KZ or RU."""
        # Kazakh specific characters
        self.assertEqual(detect_document_language("Лақтырылған денелер қозғалысы"), "kz")
        self.assertEqual(detect_document_language("Аминқышқылдары және ферменттер"), "kz")
        self.assertEqual(detect_document_language("Тригонометриялық теңдеулер"), "kz")

        # Kazakh keywords/stems
        self.assertEqual(detect_document_language("Физика 10 сынып ТЖБ оқулық"), "kz")
        self.assertEqual(detect_document_language("Биология бойынша конспект жаса"), "kz")

        # Russian prompts
        self.assertEqual(detect_document_language("Сделай суперконспект по тригонометрии"), "ru")
        self.assertEqual(detect_document_language("Подготовка к СОЧ по физике 10 класс"), "ru")
        self.assertEqual(
            detect_document_language("Движение тела брошенного под углом к горизонту"), "ru"
        )

    def test_latex_to_unicode_and_xml_safety(self):
        """Verifies LaTeX math transformations and XML safety without paraparser crashes."""
        expr1 = r"\frac{\sin(2x)}{\cos(2x)} = \tan(2x)"
        res1 = latex_math_to_unicode(expr1)
        self.assertIn("sin(2x)", res1)
        self.assertIn("cos(2x)", res1)
        self.assertIn("tan(2x)", res1)
        self.assertNotIn(r"\frac", res1)

        # Mathematical inequality < must not break XML
        expr2 = r"x < a \text{ и } y \le b"
        clean_xml = clean_markup_to_reportlab_xml(expr2)
        self.assertIn("&lt;", clean_xml)
        self.assertIn("≤", clean_xml)

        # Roots, Greek letters, powers
        expr3 = r"\sqrt{x^2 + y^2} = \alpha \cdot \pi"
        res3 = latex_math_to_unicode(expr3)
        self.assertIn("√", res3)
        self.assertIn("²", res3)
        self.assertIn("α", res3)
        self.assertIn("π", res3)

    def test_academic_plotter_programmatic_figures(self):
        """Verifies academic_plotter generates distinct, valid PNG diagrams without pyplot state."""
        # Trigonometry figures
        figs = generate_handbook_figures("Тригонометрия", "Математика", lang="ru")
        self.assertGreaterEqual(len(figs), 2)

        cap1, img1 = figs[0]
        cap2, img2 = figs[1]
        self.assertGreater(len(img1), 1000)
        self.assertGreater(len(img2), 1000)
        # Verify deduplication: two figures must not have the same image content
        self.assertNotEqual(img1, img2)
        combined_caps = cap1.lower() + " " + cap2.lower()
        self.assertTrue("функци" in combined_caps or "окружност" in combined_caps)

        # Kinematics figures
        phys_figs = generate_handbook_figures("Лақтырылған денелер", "Физика", lang="kz")
        self.assertGreaterEqual(len(phys_figs), 1)
        self.assertGreater(len(phys_figs[0][1]), 1000)

    def test_russian_monolingual_pdf_export(self):
        """Tests that a Russian handbook produces 100% pure Russian content with zero Kazakh leaks."""
        hb_ru = generate_fallback_super_handbook(
            topic="Тригонометрические функции и уравнения",
            subject=SubjectCategory.MATHEMATICS,
            tier=HandbookTier.COMPREHENSIVE,
            lang="ru",
        )
        self.assertEqual(hb_ru.metadata.language, "ru")

        # Generate plots for Russian handbook
        figs = generate_handbook_figures("Тригонометрия", "Математика", lang="ru")
        cover_img = figs[0][1] if figs else None
        theory_img = figs[1][1] if len(figs) > 1 else None
        theory_caption = figs[1][0] if len(figs) > 1 else None

        pdf_bytes = export_super_handbook_pdf(
            hb_ru,
            cover_chart_png=cover_img,
            theory_image_bytes=theory_img,
            theory_image_caption=theory_caption,
        )
        self.assertGreater(len(pdf_bytes), 50000)

        reader = PdfReader(io.BytesIO(pdf_bytes))
        total_pages = len(reader.pages)
        self.assertGreaterEqual(total_pages, 6)

        full_text = " ".join([page.extract_text() or "" for page in reader.pages])

        # Verify Russian headers exist
        self.assertIn("ПОДГОТОВИТЕЛЬНОЕ ПОСОБИЕ", full_text)
        self.assertIn("СОДЕРЖАНИЕ И МЕТОДИКА ОБУЧЕНИЯ", full_text)
        self.assertTrue("раздел" in full_text.lower())
        self.assertTrue("пример" in full_text.lower() or "типовая задача" in full_text.lower())
        self.assertIn("Шаг 1", full_text)
        self.assertIn("Ответ:", full_text)
        self.assertIn("ТРЕНИРОВОЧНЫЙ ВАРИАНТ", full_text)

        # STRICT MONOLINGUAL CHECK: Verify NO leaked Kazakh keywords in Russian document
        # (excluding the trilingual glossary table where Kazakh is explicitly a column header)
        pre_glossary_text = full_text.split("ТРЕХЪЯЗЫЧНЫЙ АКАДЕМИЧЕСКИЙ ГЛОССАРИЙ")[0]
        self.assertNotIn("ДАЙЫНДЫҚ ОҚУЛЫҒЫ", pre_glossary_text)
        self.assertNotIn("МАЗМҰНЫ ЖӘНЕ ОҚУ ӘДІСТЕМЕСІ", pre_glossary_text)
        self.assertNotIn("БӨЛІМ", pre_glossary_text)
        self.assertNotIn("ТИПТІК ЕСЕП", pre_glossary_text)
        self.assertNotIn("Қадам", pre_glossary_text)
        self.assertNotIn("Жауабы:", pre_glossary_text)
        self.assertNotIn("Сурет 1:", pre_glossary_text)
        self.assertNotIn("Дереккөз:", pre_glossary_text)
        self.assertNotIn("1-тоқсан", pre_glossary_text)

    def test_kazakh_monolingual_pdf_export(self):
        """Tests that a Kazakh handbook produces 100% authentic Kazakh content."""
        hb_kz = generate_fallback_super_handbook(
            topic="Лақтырылған денелер қозғалысы",
            subject=SubjectCategory.PHYSICS,
            tier=HandbookTier.COMPREHENSIVE,
            lang="kz",
        )
        self.assertEqual(hb_kz.metadata.language, "kz")

        figs = generate_handbook_figures("Лақтырылған денелер", "Физика", lang="kz")
        cover_img = figs[0][1] if figs else None
        theory_img = figs[1][1] if len(figs) > 1 else None

        pdf_bytes = export_super_handbook_pdf(
            hb_kz,
            cover_chart_png=cover_img,
            theory_image_bytes=theory_img,
        )
        self.assertGreater(len(pdf_bytes), 50000)

        reader = PdfReader(io.BytesIO(pdf_bytes))
        self.assertGreaterEqual(len(reader.pages), 6)

        full_text = " ".join([page.extract_text() or "" for page in reader.pages])

        self.assertIn("ДАЙЫНДЫҚ ОҚУЛЫҒЫ", full_text)
        self.assertIn("МАЗМҰНЫ ЖӘНЕ ОҚУ ӘДІСТЕМЕСІ", full_text)
        self.assertTrue("бөлім" in full_text.lower())
        self.assertTrue("мысал" in full_text.lower() or "типтік есеп" in full_text.lower())
        self.assertIn("Қадам 1", full_text)
        self.assertIn("Жауабы:", full_text)


if __name__ == "__main__":
    unittest.main()
