"""Exercise real files and parser coverage, without cloud services."""

import io
import unittest
import zipfile

from docx import Document
from fastapi import HTTPException
from openpyxl import Workbook
from pptx import Presentation
from pptx.util import Inches
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject

from app.documents import parse_bytes, parse_isolated, validate_parsed


def saved(document):
    stream = io.BytesIO()
    document.save(stream)
    return stream.getvalue()


class ParserCoverage(unittest.TestCase):
    def test_pdf_textless_graphics_page_is_partial_but_blank_page_is_not(self):
        writer = PdfWriter()
        graphics = writer.add_blank_page(width=200, height=200)
        stream = DecodedStreamObject()
        stream.set_data(b"q 10 10 80 80 re f Q")
        graphics[NameObject("/Contents")] = writer._add_object(stream)
        writer.add_blank_page(width=200, height=200)
        output = io.BytesIO()
        writer.write(output)
        parsed = validate_parsed(parse_bytes("pdf", output.getvalue()))
        self.assertTrue(parsed["needs_ocr"])
        self.assertTrue(parsed["partial"])
        self.assertEqual(parsed["pages"][0]["coverage"]["warnings"], ["pdf_page_no_text"])
        self.assertEqual(parsed["pages"][1]["coverage"]["status"], "complete")

    def test_docx_keeps_paragraph_table_correction_order(self):
        doc = Document()
        doc.add_paragraph("Исходное задание")
        table = doc.add_table(rows=1, cols=1)
        table.cell(0, 0).text = "Срок вторник"
        doc.add_paragraph("Исправление: срок среда")
        data = saved(doc)
        parsed = validate_parsed(parse_bytes("docx", data))
        self.assertLess(parsed["text"].index("Исходное"), parsed["text"].index("вторник"))
        self.assertLess(parsed["text"].index("вторник"), parsed["text"].index("Исправление"))
        self.assertFalse(parsed["partial"])
        isolated = parse_isolated("review.docx", data)
        self.assertEqual(isolated["text"], parsed["text"])

    def test_docx_header_is_disclosed(self):
        doc = Document()
        doc.add_paragraph("Текст")
        doc.sections[0].header.paragraphs[0].text = "Дедлайн в заголовке"
        parsed = validate_parsed(parse_bytes("docx", saved(doc)))
        self.assertTrue(parsed["partial"])
        self.assertIn("docx_header_footer", {w["code"] for w in parsed["warnings"]})

    def test_pptx_table_is_extracted_in_slide_order(self):
        presentation = Presentation()
        slide = presentation.slides.add_slide(presentation.slide_layouts[6])
        head = slide.shapes.add_textbox(Inches(1), Inches(0), Inches(4), Inches(1))
        head.text = "Тема"
        table = slide.shapes.add_table(1, 2, Inches(1), Inches(2), Inches(4), Inches(1)).table
        table.cell(0, 0).text = "Алгебра"
        table.cell(0, 1).text = "срок пятница"
        note = slide.shapes.add_textbox(Inches(1), Inches(4), Inches(4), Inches(1))
        note.text = "Исправление"
        parsed = validate_parsed(parse_bytes("pptx", saved(presentation)))
        self.assertLess(parsed["text"].index("Тема"), parsed["text"].index("Алгебра"))
        self.assertLess(parsed["text"].index("пятница"), parsed["text"].index("Исправление"))
        self.assertEqual(parsed["pages"][0]["blocks"][1]["type"], "table")
        self.assertFalse(parsed["partial"])

    def test_xlsx_reports_limits_formulas_and_forged_dimension(self):
        book = Workbook()
        sheet = book.active
        sheet["A1"] = "Задание"
        sheet["B2"] = "=1+2"
        sheet["A501"] = "скрытая строка"
        sheet["AE1"] = "скрытый столбец"
        for i in range(20):
            book.create_sheet("Лист" + str(i))
        original = saved(book)
        output = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(original)) as src,
            zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as dst,
        ):
            for item in src.infolist():
                data = src.read(item.filename)
                if item.filename == "xl/worksheets/sheet1.xml":
                    data = data.replace(b'ref="A1:AE501"', b'ref="A1:A1"')
                dst.writestr(item, data)
        parsed = validate_parsed(parse_bytes("xlsx", output.getvalue()))
        codes = {w["code"] for w in parsed["warnings"]}
        self.assertTrue(parsed["partial"])
        self.assertTrue(
            {
                "xlsx_rows_omitted",
                "xlsx_columns_omitted",
                "xlsx_sheets_omitted",
                "xlsx_formula_value",
            }.issubset(codes)
        )
        self.assertIn("=1+2", parsed["text"])
        self.assertNotIn("скрытая строка", parsed["text"])
        self.assertNotIn("скрытый столбец", parsed["text"])
        self.assertEqual(parsed["pages"][0]["coverage"]["status"], "partial")

    def test_mixed_pdf_flags_image_page(self):
        writer = PdfWriter()
        first = writer.add_blank_page(width=200, height=200)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        first[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})}
        )
        text = DecodedStreamObject()
        text.set_data(b"BT /F1 12 Tf 10 100 Td (Assignment) Tj ET")
        first[NameObject("/Contents")] = writer._add_object(text)
        second = writer.add_blank_page(width=200, height=200)
        image = DecodedStreamObject()
        image.set_data(bytes([0, 0, 0]))
        image.update(
            {
                NameObject("/Type"): NameObject("/XObject"),
                NameObject("/Subtype"): NameObject("/Image"),
                NameObject("/Width"): NumberObject(1),
                NameObject("/Height"): NumberObject(1),
                NameObject("/ColorSpace"): NameObject("/DeviceRGB"),
                NameObject("/BitsPerComponent"): NumberObject(8),
            }
        )
        second[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/XObject"): DictionaryObject(
                    {NameObject("/Im0"): writer._add_object(image)}
                )
            }
        )
        painting = DecodedStreamObject()
        painting.set_data(b"q 100 0 0 100 10 10 cm /Im0 Do Q")
        second[NameObject("/Contents")] = writer._add_object(painting)
        stream = io.BytesIO()
        writer.write(stream)
        parsed = validate_parsed(parse_bytes("pdf", stream.getvalue()))
        self.assertIn("Assignment", parsed["text"])
        self.assertTrue(parsed["partial"])
        self.assertFalse(parsed["needs_ocr"])
        self.assertEqual(parsed["pages"][1]["coverage"]["status"], "partial")
        self.assertEqual(parsed["warnings"][0]["code"], "pdf_image_content")

    def test_invalid_or_inconsistent_coverage_is_rejected_and_legacy_is_accepted(self):
        parsed = parse_bytes("txt", b"text")
        for bad in (
            {**parsed, "partial": True},
            {**parsed, "warnings": ["oops"]},
            {**parsed, "omitted_ranges": [{}]},
            {**parsed, "partial": "false"},
            {k: v for k, v in parsed.items() if k != "warnings"},
        ):
            with self.subTest(bad=bad), self.assertRaises(HTTPException):
                validate_parsed(bad)
        legacy = {
            k: v for k, v in parsed.items() if k not in ("partial", "warnings", "omitted_ranges")
        }
        self.assertEqual(validate_parsed(legacy), legacy)

    def test_docx_footnotes_and_endnotes_are_disclosed(self):
        doc = Document()
        doc.add_paragraph("Текст задания")
        raw = saved(doc)
        buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(buf, "w") as dst:
            for item in src.infolist():
                dst.writestr(item, src.read(item.filename))
            dst.writestr("word/footnotes.xml", b"<footnotes/>")
        parsed = validate_parsed(parse_bytes("docx", buf.getvalue()))
        self.assertTrue(parsed["partial"])
        self.assertIn("docx_notes", {w["code"] for w in parsed["warnings"]})
        self.assertIn("Текст задания", parsed["text"])

    def test_pptx_notes_disclosed_with_per_slide_coverage(self):
        pres = Presentation()
        s1 = pres.slides.add_slide(pres.slide_layouts[6])
        tb1 = s1.shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(1))
        tb1.text = "Слайд 1"
        s2 = pres.slides.add_slide(pres.slide_layouts[6])
        tb2 = s2.shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(1))
        tb2.text = "Слайд 2"
        s2.notes_slide.notes_text_frame.text = "Скрытая заметка к слайду 2"
        parsed = validate_parsed(parse_bytes("pptx", saved(pres)))
        self.assertEqual(parsed["pages"][0]["coverage"]["status"], "complete")
        self.assertEqual(parsed["pages"][1]["coverage"]["status"], "partial")
        self.assertIn("pptx_notes", {w["code"] for w in parsed["warnings"]})
        self.assertTrue(parsed["partial"])

    def test_whitespace_and_empty_table_sets_needs_ocr(self):
        doc = Document()
        tbl = doc.add_table(rows=2, cols=2)
        for row in tbl.rows:
            for cell in row.cells:
                cell.text = "   "
        parsed = validate_parsed(parse_bytes("docx", saved(doc)))
        self.assertTrue(parsed["needs_ocr"])
