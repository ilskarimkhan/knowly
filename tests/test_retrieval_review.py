"""Blind packets never include reference labels and reject changed input."""

import csv
import json
import tempfile
import unittest
from pathlib import Path

from tools.review_retrieval import FIELDS, compare, prepare, validate


class RetrievalReview(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.file = Path(self.folder.name) / "review.csv"
        self.cases = json.loads(Path("evals/retrieval_cases.json").read_text())

    def test_packet_is_blind_and_disagreements_are_reported(self):
        result = prepare(self.cases, self.file)
        with self.file.open(encoding="utf-8-sig", newline="") as file:
            reader = csv.DictReader(file)
            self.assertEqual(reader.fieldnames, list(FIELDS))
            rows = list(reader)
        self.assertEqual(result["pairs"], len(rows))
        self.assertTrue(all(row["judgment"] == "" for row in rows))
        expected = {query["id"]: set(query["relevant"]) for query in self.cases["queries"]}
        for row in rows:
            row["judgment"] = (
                "relevant" if row["chunk_id"] in expected[row["query_id"]] else "irrelevant"
            )
        rows[0]["judgment"] = "unsure"
        with self.file.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        report = validate(self.cases, self.file, "reviewer-1")
        self.assertFalse(report["independence_verified"])
        self.assertEqual(report["uncertain"], 1)
        self.assertEqual(report["disagreements"], [])
        rows[1]["chunk"] = "altered"
        with self.file.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        with self.assertRaisesRegex(ValueError, "modified"):
            validate(self.cases, self.file, "reviewer-1")

    def test_spreadsheet_formula_and_overwrite_are_rejected(self):
        cases = json.loads(json.dumps(self.cases))
        cases["queries"][0]["text"] = ' =HYPERLINK("http://example.com")'
        with self.assertRaisesRegex(ValueError, "Unsafe spreadsheet"):
            prepare(cases, self.file)
        prepare(self.cases, self.file)
        with self.assertRaises(FileExistsError):
            prepare(self.cases, self.file)

    def test_compare_reports_agreement_without_claiming_independence(self):
        prepare(self.cases, self.file)
        with self.file.open(encoding="utf-8-sig", newline="") as file:
            rows = list(csv.DictReader(file))
        for index, row in enumerate(rows):
            row["judgment"] = "relevant" if index % 2 else "irrelevant"
        second = Path(self.folder.name) / "second.csv"
        for path in (self.file, second):
            with path.open("w", encoding="utf-8-sig", newline="") as file:
                writer = csv.DictWriter(file, fieldnames=FIELDS)
                writer.writeheader()
                writer.writerows(rows)
        report = compare(self.cases, self.file, second)
        self.assertEqual(report["agreement"], 1)
        self.assertEqual(report["cohen_kappa"], 1)
        self.assertFalse(report["independence_verified"])
        with self.assertRaisesRegex(ValueError, "two separate"):
            compare(self.cases, self.file, self.file)
        rows[0]["judgment"] = "unsure"
        rows[1]["judgment"] = "irrelevant"
        with second.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        report = compare(self.cases, self.file, second)
        self.assertEqual(report["uncertain"], 1)
        self.assertEqual(len(report["disagreements"]), 2)
        self.assertLess(report["agreement"], 1)
