"""Tests for Visual Track Routing, PDF Unicode Typography & Export Polish."""

from __future__ import annotations

import io
import unittest

import openpyxl
import pptx
import pypdf
from PIL import Image
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.util import Inches

from app.db import db
from app.document_export import _md_to_reportlab, export_pdf
from app.infographics import _get_font, classify_visual_track
from app.presentation_generator import generate_presentation
from app.sheets_generator import build_study_progress_sheet, generate_spreadsheet
from app.study_notes import generate_study_notes
from app.textbook_engine import wrap_callout_description
from tests.test_calendar import CalendarFixture


class TestVisualTrackRouting(unittest.TestCase):
    def test_classify_visual_track_educational_vs_flux(self):
        # Photosynthesis should NEVER be classified as flux photography
        self.assertNotEqual(
            classify_visual_track("фотосинтез в листе растения"),
            "flux",
            "Photosynthesis was falsely routed to flux because of substring 'фото'",
        )

        # Photon / Photoeffect should NEVER be classified as flux
        self.assertNotEqual(classify_visual_track("фотонная теория света"), "flux")
        self.assertNotEqual(classify_visual_track("фотоэффект в металлах"), "flux")

        # Explanatory / educational query with 'фото' should route to code or textbook, not flux
        track_kinematics = classify_visual_track(
            "сделай фото с объяснением кинематики на примере поезда"
        )
        self.assertIn(
            track_kinematics,
            ("code", "textbook"),
            f"Explanatory physics request was routed to '{track_kinematics}' instead of code/textbook",
        )

        # Raw real-world photograph query must route to flux
        track_real = classify_visual_track("скинь реальное фото поезда Сапсан в жизни")
        self.assertEqual(track_real, "flux")

    def test_infographics_font_loading(self):
        font = _get_font(20, bold=False)
        self.assertIsNotNone(font)
        font_b = _get_font(20, bold=True)
        self.assertIsNotNone(font_b)


class TestPdfUnicodeAndAspect(unittest.TestCase):
    def setUp(self):
        # Create a square 400x400 test PNG
        img = Image.new("RGB", (400, 400), color=(50, 100, 150))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        self.square_png = buf.getvalue()

    def test_md_to_reportlab_emoji_and_unicode_code(self):
        # Emoji stripping and unicode inline code
        raw = "📌 **Важно**: формула `F_среда = F_вак / ε` и `v₀ = 0` 💡"
        converted = _md_to_reportlab(raw)
        # Should not contain emoji
        self.assertNotIn("📌", converted)
        self.assertNotIn("💡", converted)
        # Should not use Latin-1 Courier font for Cyrillic/Greek code
        self.assertNotIn('face="Courier"', converted)
        # Should contain the formula text escaped
        self.assertIn("F_среда", converted)

    def test_export_pdf_unicode_greek_and_no_type1(self):
        notes = {
            "title": "Закон Кулона и диэлектрики 📌",
            "subject": "Физика",
            "formulas": [
                "F = k · |q₁ · q₂| / r²",
                "`F_среда = F_вакуум / ε`",
                "`v₀ = 0`",
            ],
            "summary": (
                "📌 **Теория**\n\n"
                "Сила взаимодействия в диэлектрике уменьшается в `ε` раз: `F_среда = F_вакуум / ε`.\n\n"
                "💡 **Пример**\n\n"
                "В воде с диэлектрической проницаемостью `ε = 81` взаимодействие сильно ослаблено."
            ),
            "cards": [
                {
                    "q": "Как меняется сила в среде с проницаемостью `ε`?",
                    "a": "Уменьшается в `ε` раз по формуле `F_ср = F_вак / ε`.",
                }
            ],
        }

        pdf_bytes = export_pdf(notes, infographic_png=self.square_png)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))

        # Verify PDF can be read and parsed without Type1 font crash
        reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
        self.assertGreater(len(reader.pages), 0)
        full_text = "".join(page.extract_text() or "" for page in reader.pages)
        self.assertIn("Закон Кулона", full_text)
        self.assertIn("ФИЗИКА", full_text)
        self.assertIn("F_среда = F_вакуум / ε", full_text)
        self.assertIn("v₀ = 0", full_text)

        # Neither Courier nor Helvetica should be used for content text
        self.assertNotIn(b"/BaseFont /Courier\n", pdf_bytes)
        self.assertNotIn(b"/BaseFont /Helvetica\n", pdf_bytes)


class TestPresentationAspectAndNonPhysics(unittest.TestCase):
    def setUp(self):
        img = Image.new("RGB", (400, 400), color=(70, 130, 180))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        self.square_png = buf.getvalue()

    def test_non_physics_presentation_no_kinematics_leakage(self):
        notes = {
            "title": "История Древнего Рима",
            "subject": "История",
            "summary": (
                "Римская республика и империя охватывали всё Средиземноморье.\n\n"
                "Сенат и народ Рима (SPQR) определяли политическое устройство античного государства."
            ),
            "formulas": [],
            "cards": [
                {"q": "Кто основал Рим?", "a": "Ромул и Рем в 753 году до н.э."},
                {"q": "Что означает аббревиатура SPQR?", "a": "Senatus Populusque Romanus."},
            ],
        }

        pptx_bytes = generate_presentation(notes, infographic_png=self.square_png)
        prs = pptx.Presentation(io.BytesIO(pptx_bytes))
        self.assertGreater(len(prs.slides), 3)

        # Ensure no kinematics formulas injected into history presentation
        all_text = ""
        for slide in prs.slides:
            for shape in slide.shapes:
                if shape.has_text_frame:
                    all_text += shape.text_frame.text + "\n"

        self.assertNotIn("v(t) = v_0 + at", all_text)
        self.assertNotIn("равноускоренн", all_text.lower())
        self.assertIn("Рим", all_text)

    def test_presentation_infographic_aspect_ratio_preserved(self):
        notes = {
            "title": "Тестовая презентация с квадратным изображением",
            "subject": "Биология",
            "summary": "Краткое описание клеточных структур.",
        }
        pptx_bytes = generate_presentation(notes, infographic_png=self.square_png)
        prs = pptx.Presentation(io.BytesIO(pptx_bytes))

        # Find picture shape on the infographic slide
        found_pic = None
        for slide in prs.slides:
            for shape in slide.shapes:
                if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                    found_pic = shape
                    break
            if found_pic:
                break

        self.assertIsNotNone(found_pic, "Infographic picture shape was not found in presentation")
        # For a 400x400 image, width and height must be equal (proportional scaling)
        diff = abs(found_pic.width - found_pic.height)
        self.assertLess(
            diff,
            Inches(0.05),
            f"Image was distorted! width={found_pic.width.inches:.2f}, height={found_pic.height.inches:.2f}",
        )
        self.assertLessEqual(found_pic.width, Inches(7.41))
        self.assertLessEqual(found_pic.height, Inches(4.61))


class TestSpreadsheetNonPhysicsAndCards(unittest.TestCase):
    def test_generate_spreadsheet_non_physics_no_kinematics(self):
        xlsx_bytes = generate_spreadsheet(topic="История Древнего Рима")
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=True)

        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            for row in ws.iter_rows(values_only=True):
                for val in row:
                    val_str = str(val or "")
                    self.assertNotIn(
                        "1400", val_str, f"Found 1400 kg car mass in sheet {sheet_name}"
                    )
                    self.assertNotIn(
                        "Кинематика", val_str, f"Found 'Кинематика' in sheet {sheet_name}"
                    )

    def test_build_study_progress_sheet_renders_passed_cards(self):
        wb = openpyxl.Workbook()
        cards = [
            {"q": "Кто основал Рим?", "a": "Ромул и Рем"},
            {"q": "В каком году пал Западный Рим?", "a": "476 год н.э."},
        ]
        build_study_progress_sheet(wb, title="История Рима", subject="История", cards=cards)

        ws = wb.active
        all_vals = []
        for row in ws.iter_rows(values_only=True):
            for val in row:
                if val:
                    all_vals.append(str(val))
        full_sheet_text = " ".join(all_vals)
        self.assertIn("Кто основал Рим?", full_sheet_text)
        self.assertIn("В каком году пал Западный Рим?", full_sheet_text)


class TestStudyNotesEmptyTopic(CalendarFixture):
    def test_generate_study_notes_empty_topic(self):
        with db(write=True) as c:
            # Must not raise IndexError when topic is empty string
            res = generate_study_notes(c, user=self.user, topic="")

        self.assertIsNotNone(res)
        self.assertIn("document_id", res)
        self.assertTrue(res["title"].startswith("Конспект: Учебный материал"))


class TestTextbookEnginePolish(unittest.TestCase):
    def test_wrap_callout_description_plain(self):
        desc = "Целлюлозный каркас: прочность и тургор"
        wrapped = wrap_callout_description(desc, width=38)
        self.assertEqual(wrapped, desc)

        long_desc = (
            "Очень длинное описание клеточной стенки растительного организма, обеспечивающее тургор"
        )
        wrapped_long = wrap_callout_description(long_desc, width=38)
        lines = wrapped_long.split("\n")
        self.assertGreater(len(lines), 1)
        for line in lines:
            self.assertLessEqual(len(line), 45)

    def test_wrap_callout_description_with_mathtext(self):
        desc = "Рабочая камера: $p V = \\nu R T$, расчет давления и температуры газа"
        wrapped = wrap_callout_description(desc, width=38)
        self.assertIn("$p V = \\nu R T$", wrapped)
        for line in wrapped.split("\n"):
            if "$p V" in line:
                self.assertIn("\\nu R T$", line)

    def test_no_gemini_3_8_flash_reference(self):
        with open("app/textbook_engine.py", encoding="utf-8") as f:
            code = f.read()
        self.assertNotIn("gemini-3.8-flash", code)


if __name__ == "__main__":
    unittest.main()
