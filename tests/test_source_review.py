import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.evaluate_source import validate_cases
from tools.export_source_requests import export
from tools.review_source import compare, finalize, labels, main, prepare, template, write_json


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

    def test_field_evidence_coverage_and_strict_adjudication(self):
        packet = prepare(self.inputs[:1])
        first = self.review(packet, "one")
        first["judgments"][0] = {
            "id": packet["cases"][0]["id"],
            "empty_status": None,
            "expected": [
                {
                    "kind": "create_task",
                    "anchor": "Литература",
                    "accepted_titles": ["Подготовить пересказ"],
                    "evidence_support": ["Литература", "пересказ"],
                    "deadline": "2031-03-13T14:00:00Z",
                    "duration_minutes": 45,
                    "uncertain_fields": [],
                }
            ],
        }
        second = copy.deepcopy(first)
        second["reviewer"] = "two"
        result = compare(packet, first, second)
        self.assertEqual(result["exact_agreement"], 1)
        self.assertEqual(result["field_evidence_coverage"]["first"]["coverage"], 0)
        self.assertEqual(result["field_evidence_coverage"]["first"]["missing_fields"], 2)
        with self.assertRaises(ValueError):
            finalize(packet, first, second, require_field_evidence=True)
        self.assertEqual(len(finalize(packet, first, second)), 1)

        first["judgments"][0]["expected"][0]["field_evidence_support"] = {
            "deadline": ["2031-03-13", "19:00"],
            "duration_minutes": ["45 минут"],
        }
        result = compare(packet, first, second)
        self.assertEqual(result["field_evidence_coverage"]["first"]["coverage"], 1)
        self.assertEqual(len(result["differences"]), 1)
        adjudication = copy.deepcopy(first)
        adjudication["reviewer"] = "three"
        self.assertEqual(
            len(finalize(packet, first, second, adjudication, require_field_evidence=True)), 1
        )
        adjudication["judgments"][0]["expected"][0]["field_evidence_support"].pop("deadline")
        with self.assertRaises(ValueError):
            finalize(packet, first, second, adjudication, require_field_evidence=True)

    def test_no_definite_field_does_not_create_fake_evidence_coverage(self):
        packet = prepare(self.inputs[:1])
        first = self.review(packet, "one")
        second = self.review(packet, "two")
        coverage = compare(packet, first, second)["field_evidence_coverage"]["first"]
        self.assertEqual(coverage["eligible_fields"], 0)
        self.assertIsNone(coverage["coverage"])
        self.assertEqual(len(finalize(packet, first, second, require_field_evidence=True)), 1)

        first["judgments"][0]["expected"] = None
        first["judgments"][0]["empty_status"] = None
        result = compare(packet, first, second)
        self.assertEqual(result["field_evidence_coverage"]["first"]["unreviewed_cases"], 1)
        with self.assertRaises(ValueError):
            finalize(packet, first, second, require_field_evidence=True)

    def test_strict_cli_does_not_write_incomplete_results(self):
        packet = prepare(self.inputs[:1])
        first = self.review(packet, "one")
        first["judgments"][0] = {
            "id": packet["cases"][0]["id"],
            "empty_status": None,
            "expected": [
                {
                    "kind": "create_task",
                    "anchor": "Литература",
                    "accepted_titles": ["Пересказ"],
                    "evidence_support": ["Литература", "пересказ"],
                    "deadline": "2031-03-13T14:00:00Z",
                    "duration_minutes": 45,
                    "uncertain_fields": [],
                }
            ],
        }
        second = copy.deepcopy(first)
        second["reviewer"] = "two"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, content in (
                ("packet.json", packet),
                ("first.json", first),
                ("second.json", second),
            ):
                write_json(root / name, content)
            output = root / "final.json"
            args = [
                "review_source",
                "finalize",
                "--packet",
                str(root / "packet.json"),
                "--first",
                str(root / "first.json"),
                "--second",
                str(root / "second.json"),
                "--output",
                str(output),
                "--require-field-evidence",
            ]
            with patch.object(sys, "argv", args), patch("sys.stderr"):
                self.assertEqual(main(), 1)
            self.assertFalse(output.exists())
            for review in (first, second):
                review["judgments"][0]["expected"][0]["field_evidence_support"] = {
                    "deadline": ["2031-03-13", "19:00"],
                    "duration_minutes": ["45 минут"],
                }
            (root / "first.json").unlink()
            (root / "second.json").unlink()
            write_json(root / "first.json", first)
            write_json(root / "second.json", second)
            with patch.object(sys, "argv", args):
                self.assertEqual(main(), 0)
            self.assertEqual(
                json.loads(output.read_text("utf-8"))[0]["expected"],
                first["judgments"][0]["expected"],
            )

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
