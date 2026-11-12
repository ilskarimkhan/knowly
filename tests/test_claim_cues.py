import unittest

from app.claim_cues import claim_cues
from app.evidence_check import claim_support_metrics


class ClaimCues(unittest.TestCase):
    def test_changed_number_and_negation_are_flagged(self):
        warnings = claim_cues("Срок 20 числа", "Срок сдачи 25 числа")
        self.assertIn("numbers_not_in_quote", warnings)
        self.assertIn("negation_differs", claim_cues("Занятие состоится", "Занятие не состоится"))
        self.assertIn(
            "negation_differs",
            claim_cues("The meeting is cancelled", "The meeting is not cancelled"),
        )

    def test_same_words_can_still_be_wrong_without_a_warning(self):
        self.assertEqual(claim_cues("Скорость зависит от массы", "Масса зависит от скорости"), [])
        self.assertEqual(claim_cues("2,5 метра", "Длина составляет 2.5 метра"), [])

    def test_supported_calculation_can_be_flagged(self):
        self.assertIn("numbers_not_in_quote", claim_cues("Итого 4", "2 плюс 2"))

    def test_reordered_values_are_warning_not_a_contradiction_verdict(self):
        quote = "Первая работа 30 минут, вторая 15 минут."
        self.assertIn(
            "number_order_differs", claim_cues("Первая работа 15 минут, вторая 30 минут", quote)
        )
        self.assertIn(
            "number_order_differs", claim_cues("Вторая работа 15 минут, первая 30 минут", quote)
        )

    def test_whole_fragment_overlap_does_not_prove_the_quote(self):
        claim = "срок сдачи пятница"
        source = "Срок сдачи пятница. Другое сообщение: занятие в среду."
        quote = "занятие в среду"
        self.assertEqual(claim_support_metrics(claim, source)["lexical_overlap"], 1.0)
        self.assertEqual(claim_support_metrics(claim, quote)["lexical_overlap"], 0.0)
