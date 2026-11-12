"""Explicitly missing source fields must require human review."""

import unittest

from app.extraction_uncertainty import explicitly_unknown, protect_action
from app.models import Action


class ExtractionUncertaintyTests(unittest.TestCase):
    def test_explicitly_missing_fields_in_multiple_languages(self):
        examples = [
            (
                "Срок сдачи и длительность преподаватель не указал.",
                {"deadline", "duration_minutes"},
            ),
            ("Deadline not specified. Duration not provided.", {"deadline", "duration_minutes"}),
            (
                "Тапсыру мерзімі көрсетілмеген. Жұмыс ұзақтығы белгісіз.",
                {"deadline", "duration_minutes"},
            ),
            ("Срок 12 ноября в 18:00, длительность 30 минут.", set()),
        ]
        for text, expected in examples:
            with self.subTest(text=text):
                self.assertEqual(explicitly_unknown(text), expected)

    def test_model_values_do_not_override_explicit_missing_fields(self):
        action = Action(
            tool="create_task",
            task={"title": "Алгебра", "deadline": "2030-01-10T13:00:00Z", "duration_minutes": 30},
            evidence="Алгебра. Срок не указан.",
            uncertain_fields=["subject"],
        )
        guarded = protect_action(action)
        self.assertEqual(guarded.uncertain_fields, ["deadline", "duration_minutes", "subject"])
        self.assertIsNone(guarded.task.deadline)
        self.assertIsNone(guarded.task.duration_minutes)
        self.assertEqual(action.uncertain_fields, ["subject"])
