"""Tests for study notes and flashcards generator."""

import json

from app.db import db
from tests.test_calendar import CalendarFixture


class TestStudyNotes(CalendarFixture):
    def test_generate_study_notes_known_topic(self):
        from app.study_notes import generate_study_notes

        with db(write=True) as c:
            notes = generate_study_notes(
                c,
                self.user,
                topic="Закон Кулона",
                subject="Физика",
            )

        self.assertIsNotNone(notes)
        self.assertIn("Закон Кулона", notes["title"])
        self.assertIn("F =", notes["summary_text"])
        self.assertTrue(len(notes["flashcards"]) >= 3)
        self.assertIn("document_id", notes)
        self.assertTrue(notes["filename"].endswith(".md"))
        self.assertTrue(len(notes["file_bytes"]) > 100)

        # Verify persisted in documents table
        with db() as c:
            row = c.execute(
                "SELECT name, text, preview FROM documents WHERE id=? AND user_id=?",
                (notes["document_id"], self.user),
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertIn("Закон Кулона", row["name"])
            meta = json.loads(row["preview"])
            self.assertIn("cards", meta)
            self.assertEqual(len(meta["cards"]), len(notes["flashcards"]))

    def test_generate_study_notes_fallback_topic(self):
        from app.study_notes import generate_study_notes

        with db(write=True) as c:
            notes = generate_study_notes(
                c,
                self.user,
                topic="Основы термодинамики",
                subject="Физика",
            )

        self.assertIsNotNone(notes)
        self.assertIn("термодинамик", notes["title"].lower())
        self.assertTrue(len(notes["flashcards"]) >= 2)
        self.assertIn("document_id", notes)
