import json
import unittest
from pathlib import Path

from tools.evaluate_claim_cues import evaluate


class ClaimCuesEvaluation(unittest.TestCase):
    def test_report_separates_labels_without_a_semantic_verdict(self):
        cases = json.loads(Path("evals/claim_support_synthetic.json").read_text())
        result = evaluate(cases)
        self.assertEqual(
            {key: group["cases"] for key, group in result["groups"].items()},
            {"supported": 8, "contradicted": 8, "insufficient": 8},
        )
        rows = {row["id"]: row for row in result["cases"]}
        self.assertIn("number_order_differs", rows["c04"]["warnings"])
        self.assertIn("number_order_differs", rows["s06"]["warnings"])
        self.assertEqual(rows["c05"]["warnings"], [])
        self.assertFalse(result["semantic_support_verified"])
        self.assertFalse(result["independent_review_verified"])

    def test_rejects_duplicate_and_invalid_labels(self):
        example = {"id": "1", "claim": "hello", "quote": "hello", "label": "supported"}
        with self.assertRaises(ValueError):
            evaluate({"cases": [example, example]})
        with self.assertRaises(ValueError):
            evaluate({"cases": [{**example, "label": "guaranteed"}]})
