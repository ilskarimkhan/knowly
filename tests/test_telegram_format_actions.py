"""Unit tests for Telegram format download callbacks (PDF, DOCX, HTML, Infographics)."""

import json
from uuid import uuid4

from fastapi import HTTPException

from app.db import db
from tests.test_calendar import CalendarFixture


class TestTelegramFormatActions(CalendarFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.source_id = str(uuid4())
        self.channel_id = "test-format-channel"
        self.binding = (self.source_id, self.channel_id)
        self.doc_id = str(uuid4())

        self.notes_meta = {
            "title": "Закон Кулона и электростатика",
            "subject": "Физика",
            "formulas": ["F = k · |q₁ · q₂| / r²"],
            "summary": "📌 Закон Кулона...",
            "cards": [{"q": "Вопрос 1", "a": "Ответ 1"}],
        }

        with db(write=True) as c:
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (self.source_id, self.user, "telegram", json.dumps([self.channel_id])),
            )
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,?)",
                (self.source_id, self.user, json.dumps([self.channel_id]), 1),
            )
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (
                    self.doc_id,
                    self.user,
                    "Закон Кулона и электростатика",
                    "txt",
                    json.dumps(self.notes_meta, ensure_ascii=False),
                    "# Закон Кулона",
                ),
            )

    def test_recognizes(self):
        from app.telegram_format_actions import recognizes

        valid_id = str(uuid4())
        self.assertTrue(recognizes(f"dl:pdf:{valid_id}"))
        self.assertTrue(recognizes(f"dl:docx:{valid_id}"))
        self.assertTrue(recognizes(f"dl:html:{valid_id}"))
        self.assertTrue(recognizes(f"dl:img:{valid_id}"))
        self.assertTrue(recognizes(f"dl:audio:{valid_id}"))

        self.assertFalse(recognizes("dl:pdf:invalid-uuid"))
        self.assertFalse(recognizes(f"dl:xyz:{valid_id}"))
        self.assertFalse(recognizes("k:dl:pdf:123"))
        self.assertFalse(recognizes("fc:q:123:0"))
        self.assertFalse(recognizes(None))

    def test_handle_pdf_callback(self):
        from app.telegram_format_actions import handle

        screen = handle(self.user, f"dl:pdf:{self.doc_id}", self.binding)
        text, markup = screen
        self.assertIn("PDF", text)
        self.assertIn("Закон Кулона", text)
        self.assertIsNotNone(markup)
        self.assertEqual(screen.document_export, {"doc_id": self.doc_id, "format": "pdf"})

    def test_handle_docx_callback(self):
        from app.telegram_format_actions import handle

        screen = handle(self.user, f"dl:docx:{self.doc_id}", self.binding)
        text, markup = screen
        self.assertIn("Word", text)
        self.assertEqual(screen.document_export, {"doc_id": self.doc_id, "format": "docx"})

    def test_handle_html_callback(self):
        from app.telegram_format_actions import handle

        screen = handle(self.user, f"dl:html:{self.doc_id}", self.binding)
        text, markup = screen
        self.assertIn("HTML", text)
        self.assertEqual(screen.document_export, {"doc_id": self.doc_id, "format": "html"})

    def test_handle_img_callback(self):
        from app.telegram_format_actions import handle

        screen = handle(self.user, f"dl:img:{self.doc_id}", self.binding)
        text, markup = screen
        self.assertIn("инфографик", text.lower())
        self.assertEqual(screen.photo_export, {"doc_id": self.doc_id})

    def test_handle_audio_callback(self):
        from app.telegram_format_actions import handle

        screen = handle(self.user, f"dl:audio:{self.doc_id}", self.binding)
        text, markup = screen
        self.assertIn("аудио", text.lower())
        self.assertEqual(screen.audio_export, {"doc_id": self.doc_id})

    def test_handle_not_found(self):
        from app.telegram_format_actions import handle

        missing_id = str(uuid4())
        with self.assertRaises(HTTPException) as ctx:
            handle(self.user, f"dl:pdf:{missing_id}", self.binding)
        self.assertEqual(ctx.exception.status_code, 404)
