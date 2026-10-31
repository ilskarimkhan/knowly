"""Blind packets never include reference labels and reject changed input."""

import csv
import json
import tempfile
import unittest
from pathlib import Path

from tools.review_retrieval import FIELDS, adjudicate, compare, prepare, split, validate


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

    def test_split_partitions_queries_and_preserves_documents(self):
        tuning = Path(self.folder.name) / "tuning.json"
        held_out = Path(self.folder.name) / "held_out.json"
        result = split(self.cases, tuning, held_out, ratio=0.5, seed=2026)
        self.assertEqual(result["total_queries"], len(self.cases["queries"]))
        self.assertEqual(
            result["tuning_queries"] + result["held_out_queries"], len(self.cases["queries"])
        )
        tuning_data = json.loads(tuning.read_text(encoding="utf-8"))
        held_out_data = json.loads(held_out.read_text(encoding="utf-8"))
        self.assertEqual(tuning_data["partition"], "tuning")
        self.assertEqual(held_out_data["partition"], "held_out")
        self.assertEqual(len(tuning_data["documents"]), len(self.cases["documents"]))
        self.assertEqual(len(held_out_data["documents"]), len(self.cases["documents"]))
        # No query overlap
        tuning_ids = {q["id"] for q in tuning_data["queries"]}
        held_out_ids = {q["id"] for q in held_out_data["queries"]}
        self.assertEqual(len(tuning_ids & held_out_ids), 0)
        self.assertEqual(tuning_ids | held_out_ids, {q["id"] for q in self.cases["queries"]})
        # Fails on existing file
        with self.assertRaises(FileExistsError):
            split(self.cases, tuning, held_out)
        # Fails on invalid ratio
        with self.assertRaises(ValueError):
            split(
                self.cases,
                Path(self.folder.name) / "t1.json",
                Path(self.folder.name) / "h1.json",
                ratio=0.05,
            )

    def test_adjudicate_combines_consensus_and_records_audit(self):
        prepare(self.cases, self.file)
        with self.file.open(encoding="utf-8-sig", newline="") as file:
            rows = list(csv.DictReader(file))
        # Reviewer 1: agrees on all except last pair
        for row in rows:
            row["judgment"] = "relevant" if row["chunk_id"] == "algebra:0" else "irrelevant"
        second = Path(self.folder.name) / "rev2.csv"
        rows_rev2 = [dict(r) for r in rows]
        # Introduce 1 disagreement and 1 unsure
        rows_rev2[0]["judgment"] = "unsure"
        rows_rev2[1]["judgment"] = (
            "relevant" if rows[1]["judgment"] == "irrelevant" else "irrelevant"
        )
        for path, r_data in ((self.file, rows), (second, rows_rev2)):
            with path.open("w", encoding="utf-8-sig", newline="") as file:
                writer = csv.DictWriter(file, fieldnames=FIELDS)
                writer.writeheader()
                writer.writerows(r_data)
        out_cases = Path(self.folder.name) / "adjudicated.json"
        res = adjudicate(self.cases, self.file, second, out_cases, adjudicator="expert-1")
        self.assertTrue(res["independent_review"])
        self.assertGreater(res["disagreements_count"], 0)
        data = json.loads(out_cases.read_text(encoding="utf-8"))
        self.assertTrue(data["independent_review"])
        self.assertTrue(data["adjudicated"])
        self.assertEqual(data["adjudicator"], "expert-1")
        self.assertIn("agreement_stats", data)
        self.assertIn("disagreements", data)
