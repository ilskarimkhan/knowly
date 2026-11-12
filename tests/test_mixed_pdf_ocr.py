"""Bounded mixed-PDF OCR keeps native text and preserves partial coverage."""

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from pypdf import PdfWriter

from app.documents import merge_pdf_ocr, parse_async, validate_parsed
from app.local_media import recognize


def native_pdf():
    pages, warnings = [], []
    for number in range(1, 7):
        code = (
            "pdf_image_content"
            if number in (2, 5, 6)
            else "pdf_page_no_text"
            if number == 3
            else None
        )
        title = f"Page {number}"
        if code:
            warnings.append({"code": code, "location": title, "detail": "Not fully read."})
        pages.append(
            {
                "title": title,
                "blocks": [{"type": "paragraph", "text": "Native text" if number == 1 else ""}],
                "coverage": {
                    "status": "partial" if code else "complete",
                    "warnings": [code] if code else [],
                },
            }
        )
    return validate_parsed(
        {
            "kind": "document",
            "pages": pages,
            "text": "Native text\n\n\n\n\n",
            "needs_ocr": False,
            "fidelity": "semantic_text",
            "supports_fullscreen": True,
            "partial": True,
            "warnings": warnings,
            "omitted_ranges": [item.copy() for item in warnings],
        }
    )


def recognized():
    texts = ["Распознанная задача", "", "Другой скан"]
    return {
        "kind": "document",
        "pages": [
            {"title": f"Page {number}", "blocks": [{"type": "paragraph", "text": text}]}
            for number, text in zip((2, 3, 5), texts, strict=True)
        ],
        "text": "\n".join(texts),
        "needs_ocr": False,
        "fidelity": "ocr_text",
        "supports_fullscreen": True,
    }


class MixedPdfOCR(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(
        shutil.which("tesseract")
        and shutil.which("pdftoppm")
        and importlib.util.find_spec("reportlab")
        and importlib.util.find_spec("PIL"),
        "Local OCR tools and synthetic PDF dependencies are required",
    )
    async def test_real_local_ocr_keeps_native_text_on_mixed_pdf(self):
        from PIL import Image, ImageDraw, ImageFont
        from reportlab.lib.utils import ImageReader
        from reportlab.pdfgen.canvas import Canvas

        installed = subprocess.run(
            [shutil.which("tesseract"), "--list-langs"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if installed.returncode or "eng" not in installed.stdout.splitlines():
            self.skipTest("The English OCR language pack is unavailable")
        image = Image.new("RGB", (1000, 180), "white")
        try:
            font = ImageFont.truetype("DejaVuSans.ttf", 48)
        except OSError:
            self.skipTest("Synthetic test font is unavailable")
        ImageDraw.Draw(image).text((25, 40), "DEADLINE MARCH 15", fill="black", font=font)
        output = io.BytesIO()
        canvas = Canvas(output, pagesize=(600, 300))
        canvas.drawString(40, 250, "NATIVE PAGE ONE")
        canvas.showPage()
        canvas.drawImage(ImageReader(image), 30, 100, width=520, height=100)
        canvas.showPage()
        canvas.save()
        with patch.dict(
            os.environ,
            {
                "KNOWLY_OCR_MIXED_PDF": "1",
                "KNOWLY_OCR_LANGUAGES": "eng",
                "KNOWLY_PARSER_SANDBOX": "limits",
                "KNOWLY_PARSER_URL": "",
            },
        ):
            value = await parse_async("synthetic.pdf", output.getvalue())
        self.assertIn("NATIVE PAGE ONE", value["pages"][0]["blocks"][0]["text"])
        self.assertIn("DEADLINE", value["pages"][1]["blocks"][0]["text"].upper())
        self.assertIn("pdf_ocr_unverified", value["pages"][1]["coverage"]["warnings"])
        self.assertTrue(value["partial"])

    async def test_enabled_selects_three_pages_and_preserves_warnings(self):
        parsed, ocr = native_pdf(), recognized()
        with (
            patch.dict(os.environ, {"KNOWLY_OCR_MIXED_PDF": "1", "KNOWLY_PARSER_URL": ""}),
            patch("app.local_process.run", AsyncMock(return_value=json.dumps(parsed).encode())),
            patch("app.local_media.recognize", AsyncMock(return_value=ocr)) as recognize_mock,
        ):
            value = await parse_async("mixed.pdf", b"%PDF-synthetic")
        recognize_mock.assert_awaited_once_with("mixed.pdf", b"%PDF-synthetic", pages=[2, 3, 5])
        self.assertEqual(value["pages"][0]["blocks"][0]["text"], "Native text")
        self.assertEqual(value["pages"][1]["blocks"][0]["text"], "Распознанная задача")
        self.assertEqual(value["pages"][2]["blocks"][0]["text"], "")
        self.assertEqual(value["pages"][5]["blocks"][0]["text"], "")
        self.assertTrue(value["partial"])
        self.assertIn("pdf_ocr_unverified", value["pages"][1]["coverage"]["warnings"])
        self.assertNotIn("pdf_ocr_unverified", value["pages"][2]["coverage"]["warnings"])
        self.assertEqual(parsed["pages"][1]["blocks"][0]["text"], "")
        self.assertEqual(validate_parsed(value), value)

    async def test_disabled_and_unavailable_keep_original(self):
        parsed = native_pdf()
        for enabled, failure in (
            ("0", None),
            ("1", HTTPException(503, "not configured")),
            ("1", HTTPException(422, "ocr failed")),
        ):
            with self.subTest(enabled=enabled, failure=failure):
                with (
                    patch.dict(
                        os.environ, {"KNOWLY_OCR_MIXED_PDF": enabled, "KNOWLY_PARSER_URL": ""}
                    ),
                    patch(
                        "app.local_process.run", AsyncMock(return_value=json.dumps(parsed).encode())
                    ),
                    patch("app.local_media.recognize", AsyncMock(side_effect=failure)) as model,
                ):
                    result = await parse_async("mixed.pdf", b"%PDF-synthetic")
                self.assertEqual(result, parsed)
                if enabled == "0":
                    model.assert_not_awaited()

    def test_wrong_page_mapping_cannot_replace_source(self):
        parsed, ocr = native_pdf(), recognized()
        ocr["pages"][0]["title"] = "Page 1"
        self.assertEqual(merge_pdf_ocr(parsed, ocr, [2, 3, 5]), parsed)
        self.assertEqual(parsed["pages"][0]["blocks"][0]["text"], "Native text")

    async def test_selection_is_bounded_before_starting_process(self):
        for pages in ([1, 1], [2, 1], [0], [1, 2, 3, 4], [True], [101]):
            with self.subTest(pages=pages):
                with (
                    patch("app.local_media.shutil.which", return_value="/synthetic/bin"),
                    patch("app.local_media.run", AsyncMock()) as runner,
                    self.assertRaises(HTTPException),
                ):
                    await recognize("x.pdf", b"%PDF-synthetic", pages=pages)
                runner.assert_not_awaited()


@unittest.skipIf(os.name == "nt", "Synthetic executable scripts require POSIX")
class SelectedOCRProcess(unittest.TestCase):
    def test_child_rasterizes_only_requested_original_page_numbers(self):
        writer = PdfWriter()
        for _ in range(4):
            writer.add_blank_page(width=100, height=100)
        data = io.BytesIO()
        writer.write(data)
        entry = Path(__file__).resolve().parents[1] / "app" / "media_process.py"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            raster, ocr = root / "raster", root / "ocr"
            raster.write_text(
                f"#!{sys.executable}\nimport pathlib,sys\n"
                "p=pathlib.Path(sys.argv[-1]+'.png'); p.write_bytes(b'image')\n",
                encoding="utf-8",
            )
            ocr.write_text(
                f"#!{sys.executable}\nimport sys\n"
                "print('' if sys.argv[1].endswith('page-4.png') else 'text '+sys.argv[1])\n",
                encoding="utf-8",
            )
            raster.chmod(0o700)
            ocr.chmod(0o700)
            result = subprocess.run(
                [
                    sys.executable,
                    str(entry),
                    "ocr_pages",
                    "pdf",
                    str(ocr),
                    str(raster),
                    "eng",
                    "2,4",
                ],
                input=data.getvalue(),
                cwd=directory,
                capture_output=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            parsed = validate_parsed(json.loads(result.stdout))
            self.assertEqual([page["title"] for page in parsed["pages"]], ["Page 2", "Page 4"])
            self.assertTrue(parsed["partial"])
            self.assertEqual(parsed["pages"][1]["coverage"]["warnings"], ["ocr_page_empty"])
            self.assertEqual(
                sorted(p.name for p in root.glob("page-*.png")), ["page-2.png", "page-4.png"]
            )
            rejected = subprocess.run(
                [
                    sys.executable,
                    str(entry),
                    "ocr_pages",
                    "pdf",
                    str(ocr),
                    str(raster),
                    "eng",
                    "2,2",
                ],
                input=data.getvalue(),
                cwd=directory,
                capture_output=True,
                timeout=10,
                check=False,
            )
            self.assertNotEqual(rejected.returncode, 0)
            incomplete = subprocess.run(
                [sys.executable, str(entry), "ocr", "pdf", str(ocr), str(raster), "eng"],
                input=data.getvalue(),
                cwd=directory,
                capture_output=True,
                timeout=10,
                check=False,
            )
            self.assertNotEqual(incomplete.returncode, 0)
