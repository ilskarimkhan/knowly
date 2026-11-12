import unittest

from tools.evaluate_claim_similarity import report


class ClaimSimilarityReport(unittest.TestCase):
    def test_similar_contradiction_is_not_declared_supported(self):
        data = {
            "cases": [
                {"id": "a", "label": "supported", "claim": "Open", "quote": "Open"},
                {"id": "b", "label": "contradicted", "claim": "Open", "quote": "Not open"},
                {"id": "c", "label": "insufficient", "claim": "Open now", "quote": "Open"},
            ]
        }
        result = report(data, {"a": 0.9, "b": 0.9, "c": 0.9})
        self.assertEqual(result["groups"]["contradicted"]["above_cutoff"]["0.8"], 1)
        self.assertFalse(result["semantic_support_verified"])
        self.assertFalse(result["independent_review_verified"])
        self.assertFalse(result["threshold_calibrated"])
        self.assertNotIn("claim", result["cases"][0])
        self.assertNotIn("quote", result["cases"][0])

    def test_requires_complete_finite_scores(self):
        data = {"cases": [{"id": "a", "label": "supported", "claim": "x", "quote": "x"}]}
        for invalid in ({}, {"a": float("nan")}, {"a": 2.0}, {"a": True}, {"a": 0.5, "b": 0.1}):
            with self.assertRaises(ValueError):
                report(data, invalid)

    def test_zero_sized_label_group_is_explicit(self):
        data = {"cases": [{"id": "a", "label": "supported", "claim": "x", "quote": "x"}]}
        result = report(data, {"a": 0.5})
        self.assertEqual(result["groups"]["contradicted"]["cases"], 0)
        self.assertIsNone(result["groups"]["contradicted"]["mean_similarity"])
