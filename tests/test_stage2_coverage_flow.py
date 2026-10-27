"""Known partial files must not silently reach automatic extraction."""

import io
import json
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException, UploadFile

from app.api_plans import parse_schedule_file
from app.document_coverage import require_complete, summary
from app.viewer import render
from tests import test_stage1_privacy as privacy_fixture


class CoverageFlow(unittest.IsolatedAsyncioTestCase):
    async def test_timetable_partial_stops_before_model(self):
        model = AsyncMock()
        with (
            patch(
                "app.api_plans.parse_async",
                AsyncMock(return_value={"needs_ocr": False, "partial": True}),
            ),
            patch("app.api_plans.ai.generate", model),
            patch("app.limits.parse_attempt"),
        ):
            with self.assertRaises(HTTPException) as caught:
                await parse_schedule_file(
                    UploadFile(filename="schedule.xlsx", file=io.BytesIO(b"data")), user="user"
                )
        self.assertEqual(caught.exception.detail["code"], "DOCUMENT_PARTIAL")
        model.assert_not_awaited()

    def test_partial_and_legacy_unknown_are_explicit(self):
        self.assertEqual(summary({"partial": True})["coverage"], "partial")
        self.assertEqual(summary({})["coverage"], "unknown")
        with self.assertRaises(HTTPException):
            require_complete({"partial": True})

    def test_viewer_warns_without_adding_a_slide_or_html_injection(self):
        html = render(
            {"kind": "slides", "partial": True, "pages": [{"title": "<script>", "blocks": []}]}
        )
        self.assertIn("Часть документа не прочитана", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertEqual(html.count("<section>"), 1)
        self.assertIn('<aside role="status">', html)


class PartialAgent(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = privacy_fixture.Stage1Privacy.asyncSetUp
    asyncTearDown = privacy_fixture.Stage1Privacy.asyncTearDown
    make_document = privacy_fixture.Stage1Privacy.make_document

    async def test_document_partial_never_reaches_agent_provider(self):
        from app.agent import chat
        from app.db import db
        from app.models import Chat

        with db(write=True) as c:
            c.execute(
                "UPDATE documents SET preview=? WHERE id=? AND user_id=?",
                (json.dumps({"partial": True}), self.document, self.user),
            )
        model = AsyncMock()
        with patch("app.agent.ai.generate", model):
            with self.assertRaises(HTTPException) as caught:
                await chat(self.user, Chat(text="прочитай", request_id="partial"), self.document)
        self.assertEqual(caught.exception.detail["code"], "DOCUMENT_PARTIAL")
        model.assert_not_awaited()
