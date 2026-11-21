"""Unit tests verifying Publishing-Grade PDF Handbook reform:
Zero-Tofu, Zero-Leaked-Tags, LaTeX formula scaling, continuous book flow,
running header collision prevention, and adaptive depth tiers.
"""

import io
import re
import unittest

import pypdf
from PIL import Image

from app.document_export import (
    _FONT_BOLD,
    build_scientific_figure_block,
    clean_markup_to_reportlab_xml,
    export_super_handbook_pdf,
    formula_bytes_to_flowable,
    truncate_str_to_width,
)
from app.handbook_schema import HandbookTier
from app.presentation_generator import render_latex_formula
from app.study_notes import (
    detect_handbook_tier,
    generate_fallback_super_handbook,
)


class TestSuperHandbookReform(unittest.TestCase):
    """Rigorous verification of the 6 fixed defects in PDF study guides."""

    def test_clean_markup_to_reportlab_xml_prevents_leaks_and_strips_emojis(self):
        """AC 1 & AC 2: Zero leaked HTML tags, zero emojis, emerald points badge."""
        raw_text = (
            "• <b>Физикалық мағынасы:</b> v < 10 м/с & t > 0<br/>"
            "Ескерту: **Маңызды қағида** 💡 🎯 📐\n"
            "Тапсырманы орындап [2 балл] алды."
        )
        cleaned = clean_markup_to_reportlab_xml(raw_text)

        # Must not contain emoji characters
        self.assertNotIn("💡", cleaned)
        self.assertNotIn("🎯", cleaned)
        self.assertNotIn("📐", cleaned)

        # Must contain valid ReportLab tags without double escaping
        self.assertIn("<b>Физикалық мағынасы:</b>", cleaned)
        self.assertIn("<b>Маңызды қағида</b>", cleaned)
        self.assertIn("&lt; 10", cleaned)
        self.assertIn("&gt; 0", cleaned)
        self.assertIn("&amp;", cleaned)
        self.assertIn('<font color="#16a34a"><b>[2 балл]</b></font>', cleaned)

        # Must NOT leak literal escaped tags
        self.assertNotIn("&lt;b&gt;", cleaned)
        self.assertNotIn("&lt;br/&gt;", cleaned)
        self.assertNotIn("&lt;font", cleaned)

    def test_truncate_str_to_width_prevents_header_collision(self):
        """AC 6: Running header width calculation and ellipsis truncation."""
        long_title = "Физика 10 · " + ("Өте ұзақ тақырып атауы мен зерттеу материалы " * 4)
        truncated = truncate_str_to_width(long_title, _FONT_BOLD, 8.5, max_w=200.0)

        self.assertTrue(truncated.endswith("..."))
        self.assertLess(len(truncated), len(long_title))

    def test_formula_tight_pil_cropping_and_scaling(self):
        """AC 5: LaTeX formula is tightly cropped and scaled to bold, readable dimensions."""
        code = r"y = v_0 t \sin\alpha - \frac{g t^2}{2}"
        raw_png = render_latex_formula(code, color="#1e3a8a", fontsize=24, dpi=300)
        self.assertTrue(len(raw_png) > 100)

        flowable = formula_bytes_to_flowable(raw_png, max_width=480.0, max_height=75.0)
        self.assertIsNotNone(flowable)
        # Verify rendered flowable dimensions are bold and readable (height >= 25 pt)
        self.assertGreater(flowable.drawHeight, 25.0)
        self.assertLessEqual(flowable.drawWidth, 480.0)

    def test_full_pdf_generation_zero_tofu_and_zero_leaks(self):
        """AC 1, AC 2, AC 3: End-to-end PDF contains zero tofu and zero leaked markup."""
        hb = generate_fallback_super_handbook("Лақтырылған денелер", "Физика")
        pdf_bytes = export_super_handbook_pdf(hb)
        self.assertTrue(len(pdf_bytes) > 5000)

        reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
        num_pages = len(reader.pages)
        self.assertGreater(num_pages, 2)
        # Continuous flow ensures it doesn't inflate into 10+ mostly empty pages
        self.assertLessEqual(num_pages, 7)

        emoji_re = re.compile(
            r"[\U0001F300-\U0001FAFF\U0001F600-\U0001F64F\U0001F680-\U0001F6FF\u2600-\u27BF]"
        )

        for p_idx, page in enumerate(reader.pages):
            text = page.extract_text()
            # 1. Zero null-byte tofu
            self.assertNotIn("\x00", text, f"Null-byte tofu on page {p_idx + 1}")
            # 2. Zero emoji characters
            found_emojis = emoji_re.findall(text)
            self.assertEqual(found_emojis, [], f"Emojis found on page {p_idx + 1}: {found_emojis}")
            # 3. Zero leaked raw HTML tags
            self.assertNotIn("<b", text, f"Leaked <b tag on page {p_idx + 1}")
            self.assertNotIn("<br", text, f"Leaked <br tag on page {p_idx + 1}")
            self.assertNotIn("<font", text, f"Leaked <font tag on page {p_idx + 1}")
            # 4. Page density (except cover page 0)
            if p_idx > 0:
                self.assertGreater(
                    len(text.strip()), 120, f"Page {p_idx + 1} is almost empty (< 120 chars)"
                )

    def test_adaptive_depth_classifier_and_tiers(self):
        """AC 7: Adaptive tier detection and multi-section generation."""
        # Classification
        self.assertEqual(detect_handbook_tier("Сделай краткий экспресс конспект"), "express")
        self.assertEqual(detect_handbook_tier("Сделай полный мастер бук по физике"), "master_book")
        self.assertEqual(detect_handbook_tier("Оқулық ТЖБ бойынша конспект"), "comprehensive")

        # Fallback generation respects tier
        hb_express = generate_fallback_super_handbook("Күш", "Физика", tier="express")
        self.assertEqual(hb_express.metadata.tier, HandbookTier.EXPRESS)
        self.assertEqual(hb_express.metadata.estimated_pages, 8)

        hb_master = generate_fallback_super_handbook("Динамика", "Физика", tier="master_book")
        self.assertEqual(hb_master.metadata.tier, HandbookTier.MASTER_BOOK)
        self.assertEqual(hb_master.metadata.estimated_pages, 36)
        self.assertGreaterEqual(len(hb_master.sections), 2)

    def test_scientific_figure_block_integration(self):
        """AC 5: Embedding verified scientific diagrams with academic captions."""
        # Create a 200x100 dummy test image in memory
        img = Image.new("RGB", (200, 100), color=(30, 64, 175))
        img_buf = io.BytesIO()
        img.save(img_buf, format="PNG")
        img_bytes = img_buf.getvalue()

        fig_table = build_scientific_figure_block(
            img_bytes, caption="Лақтырылған дененің параболалық траекториясы"
        )
        self.assertIsNotNone(fig_table)

        # Generate PDF with embedded theory figure
        hb = generate_fallback_super_handbook("Траектория", "Физика")
        caption_text = "Лақтырылған дененің параболалық траекториясы"
        pdf_bytes = export_super_handbook_pdf(
            hb, theory_image_bytes=img_bytes, theory_image_caption=caption_text
        )
        self.assertTrue(len(pdf_bytes) > 5000)

        reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
        full_text = "\n".join([p.extract_text() for p in reader.pages])
        self.assertTrue("Сурет 1:" in full_text or "Рис. 1:" in full_text)
        self.assertIn(caption_text, full_text)


if __name__ == "__main__":
    unittest.main()
