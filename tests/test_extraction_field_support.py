"""Source cues trigger conservative review; they are not semantic proof."""

import unittest

from app.extraction_uncertainty import protect_action, review_fields
from app.models import Action, TaskDraft


class SourceFieldSupport(unittest.TestCase):
    def setUp(self):
        self.task = TaskDraft(
            title="Упражнения", deadline="2030-11-15T12:00:00Z", duration_minutes=30
        )

    def test_missing_cues_clear_values_and_require_correction(self):
        action = Action(tool="create_task", task=self.task, evidence="Решить упражнения 1–5.")
        result = protect_action(action)
        self.assertEqual(result.uncertain_fields, ["deadline", "duration_minutes"])
        self.assertIsNone(result.task.deadline)
        self.assertIsNone(result.task.duration_minutes)
        self.assertEqual(action.task.duration_minutes, 30)

    def test_explicit_values_and_common_languages(self):
        for quote in (
            "Сдать завтра, 30 минут.",
            "Due Friday, 30 minutes.",
            "Ертең тапсыру, 30 минут.",
            "Сдать 15.11.2030, 30 мин.",
        ):
            with self.subTest(quote=quote):
                self.assertEqual(review_fields(quote, self.task), set())

    def test_numeric_conflict_range_and_multiple_values_require_review(self):
        for quote in (
            "Сдать завтра, 45 минут.",
            "Сдать завтра, 20–30 минут.",
            "Сдать завтра, 30 минут и ещё 15 минут.",
        ):
            with self.subTest(quote=quote):
                self.assertEqual(review_fields(quote, self.task), {"duration_minutes"})

    def test_compound_duration_and_date_wording_do_not_prove_accuracy(self):
        # These cues avoid a false numeric comparison; they do not verify semantics.
        self.assertEqual(review_fields("В пятницу, 1 час 30 минут.", self.task), set())
        self.assertEqual(
            review_fields("Время не указано. Срок не известен.", self.task),
            {"deadline", "duration_minutes"},
        )

    def test_unrecognized_phrasing_fails_closed(self):
        self.assertEqual(
            review_fields("К началу лекции; длительность по обычному нормативу.", self.task),
            {"deadline", "duration_minutes"},
        )
        self.assertIn("deadline", review_fields("Решить в среднем за 30 минут.", self.task))
