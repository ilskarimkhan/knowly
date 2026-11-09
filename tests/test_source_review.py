import copy
import json
import tempfile
import unittest
from pathlib import Path

from tools.evaluate_source import validate_cases
from tools.export_source_requests import export
from tools.review_source import compare, finalize, labels, prepare, template, write_json


class SourceReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = json.loads(Path("evals/source_review_candidates.json").read_text("utf-8"))

    def review(self, packet, name, status="not_actionable"):
        result = template(packet)
        result["reviewer"] = name
        for row in result["judgments"]:
            row["expected"] = []
            row["empty_status"] = status
        return result

    def test_blinding_excludes_original_ids_and_labels(self):
        packet = prepare(self.inputs)
        self.assertEqual(len(packet["cases"]), 20)
        self.assertEqual(sum(case["language"] == "ru" for case in packet["cases"]), 10)
        self.assertEqual(sum(case["language"] == "kk" for case in packet["cases"]), 10)
        self.assertTrue(all(case["id"].startswith("case_") for case in packet["cases"]))
        self.assertTrue(all("expected" not in case for case in packet["cases"]))
        with self.assertRaises(ValueError):
            prepare([{**self.inputs[0], "expected": []}])
        self.assertNotEqual(packet["cases"][0]["id"], prepare(self.inputs)["cases"][0]["id"])

    def test_consensus_and_adjudication(self):
        packet = prepare(self.inputs[:2])
        first = self.review(packet, "reviewer_a")
        second = self.review(packet, "reviewer_b")
        second["judgments"][0]["empty_status"] = "needs_clarification"
        result = compare(packet, first, second)
        self.assertEqual(result["exact_agreement"], 0.5)
        self.assertFalse(result["independence_verified"])
        with self.assertRaises(ValueError):
            finalize(packet, first, second)
        third = copy.deepcopy(first)
        third["reviewer"] = "reviewer_c"
        third["judgments"][0]["expected"] = None
        third["judgments"][0]["empty_status"] = None
        with self.assertRaises(ValueError):
            finalize(packet, first, second, third)
        third["judgments"][0] = copy.deepcopy(second["judgments"][0])
        third["judgments"][1]["empty_status"] = "needs_clarification"
        with self.assertRaises(ValueError):
            finalize(packet, first, second, third)
        third["judgments"][1] = copy.deepcopy(first["judgments"][1])
        final = finalize(packet, first, second, third)
        self.assertEqual(final[0]["empty_status"], "needs_clarification")
        self.assertEqual(len(validate_cases(final)), 2)

    def test_unanswered_is_not_consensus_and_packet_integrity(self):
        packet = prepare(self.inputs[:1])
        first = self.review(packet, "one")
        second = self.review(packet, "two")
        second["judgments"][0]["expected"] = None
        second["judgments"][0]["empty_status"] = None
        self.assertEqual(compare(packet, first, second)["comparable"], 0)
        with self.assertRaises(ValueError):
            finalize(packet, first, second)
        tampered = copy.deepcopy(packet)
        tampered["cases"][0]["text"] += " altered"
        with self.assertRaises(ValueError):
            labels(tampered, first)
        second["reviewer"] = "ONE"
        with self.assertRaises(ValueError):
            compare(packet, first, second)

    def test_invalid_source_evidence_rejected(self):
        packet = prepare(self.inputs[:1])
        review = self.review(packet, "one")
        review["judgments"][0]["empty_status"] = None
        review["judgments"][0]["expected"] = [
            {
                "kind": "create_task",
                "anchor": "fabricated",
                "accepted_titles": ["Task"],
                "evidence_support": ["fabricated"],
                "deadline": None,
                "duration_minutes": None,
                "uncertain_fields": ["deadline", "duration_minutes"],
            }
        ]
        with self.assertRaises(ValueError):
            labels(packet, review)

    def test_output_files_are_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "packet.json"
            write_json(path, {"keep": True})
            with self.assertRaises(FileExistsError):
                write_json(path, {})
            self.assertEqual(json.loads(path.read_text("utf-8")), {"keep": True})

    def test_production_request_is_captured_without_labels_or_provider(self):
        packet = prepare(self.inputs[:1])
        bundle = export(packet)
        self.assertEqual(bundle["requests"][0]["schema_name"], "Extraction")
        payload = bundle["requests"][0]["payload"]
        self.assertEqual(payload["message"], self.inputs[0]["text"])
        self.assertNotIn("expected", payload)
        self.assertIn("open_tasks", payload)
        self.assertIn("Treat all messages", bundle["requests"][0]["system"])


if __name__ == "__main__":
    unittest.main()
