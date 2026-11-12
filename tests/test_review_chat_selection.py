import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.chat_selection import Candidate
from tools.review_chat_selection import FIELDS, compare, evaluate, prepare, read_review


def fixture():
    return {
        "cases": [
            {
                "id": "thread",
                "rules": {
                    "1": {
                        "chat_id": "1",
                        "topic": "study",
                        "include": ["срок"],
                        "review_unmatched": True,
                    }
                },
                "messages": [
                    {"chat": "1", "id": 1, "hours": 3, "text": "Срок завтра", "label": "noise"},
                    {
                        "chat": "1",
                        "id": 2,
                        "hours": 2,
                        "text": "Да",
                        "reply_to": 1,
                        "label": "noise",
                    },
                    {"chat": "1", "id": 3, "hours": 1, "text": "Ладно", "label": "important"},
                    {
                        "chat": "1",
                        "id": 4,
                        "hours": 25,
                        "text": "Срок старый",
                        "label": "important",
                    },
                    {"chat": "1", "id": 5, "hours": 1, "text": "Срок уточню", "label": "important"},
                ],
            }
        ]
    }


class ChatSelectionReviewTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.cases = fixture()
        self.first, self.second = self.root / "first.csv", self.root / "second.csv"
        prepare(self.cases, self.first)
        prepare(self.cases, self.second)

    def label(self, path, labels):
        with path.open(encoding="utf-8-sig", newline="") as file:
            rows = list(csv.DictReader(file))
        for row in rows:
            row["judgment"] = labels[int(row["message_id"].split(":")[1])]
        with path.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)

    def test_packet_is_blind_ordered_and_does_not_overwrite(self):
        with self.first.open(encoding="utf-8-sig", newline="") as file:
            rows = list(csv.DictReader(file))
        self.assertTrue(all(row["judgment"] == "" for row in rows))
        self.assertEqual([row["message_id"] for row in rows[:3]], ["msg:4", "msg:1", "msg:2"])
        self.assertEqual(rows[2]["reply_to"], "msg:1")
        with self.assertRaises(FileExistsError):
            prepare(self.cases, self.first)

    def test_two_reviews_score_only_agreed_non_uncertain_labels(self):
        self.label(
            self.first, {1: "important", 2: "important", 3: "noise", 4: "outside", 5: "important"}
        )
        self.label(
            self.second, {1: "important", 2: "important", 3: "noise", 4: "outside", 5: "unsure"}
        )
        result = evaluate(self.cases, self.first, self.second)
        self.assertFalse(result["independence_verified"])
        self.assertEqual(result["counts"]["important"], 2)
        self.assertEqual(result["counts"]["important_selected"], 2)
        self.assertEqual(result["counts"]["important_normal"], 2)
        self.assertEqual(result["counts"]["outside_selected"], 0)
        self.assertEqual(result["rates"]["important_selected"], 1.0)
        self.assertEqual(result["rates"]["outside_selected"], 0.0)
        self.assertEqual(result["counts"]["excluded_from_scoring"], 1)
        self.assertEqual(result["comparison"]["uncertain"], 1)
        self.assertEqual(result["comparison"]["agreement"], 1)

    def test_policy_leaks_and_missed_and_demoted_are_reported(self):
        labels = {1: "important", 2: "important", 3: "noise", 4: "outside", 5: "unsure"}
        self.label(self.first, labels)
        self.label(self.second, labels)
        with patch(
            "tools.review_chat_selection.select",
            return_value=[Candidate("1", 2, "low", (), (4,)), Candidate("1", 4, "normal", (), ())],
        ):
            result = evaluate(self.cases, self.first, self.second)
        self.assertEqual(result["counts"]["outside_selected"], 1)
        self.assertEqual(result["counts"]["outside_context_inclusions"], 1)
        self.assertEqual(result["missed_important"][0]["id"], 1)
        self.assertEqual(result["demoted_important"][0]["id"], 2)

    def test_conflicting_and_unsure_reviews_are_excluded(self):
        self.label(
            self.first, {1: "important", 2: "important", 3: "noise", 4: "outside", 5: "unsure"}
        )
        self.label(self.second, {1: "noise", 2: "important", 3: "noise", 4: "outside", 5: "unsure"})
        result = evaluate(self.cases, self.first, self.second)
        self.assertEqual(result["counts"]["excluded_from_scoring"], 2)
        self.assertEqual(result["comparison"]["disagreements"], 1)
        self.assertEqual(result["comparison"]["uncertain"], 1)

    def test_all_uncertain_never_claims_quality(self):
        labels = {ident: "unsure" for ident in range(1, 6)}
        self.label(self.first, labels)
        self.label(self.second, labels)
        result = evaluate(self.cases, self.first, self.second)
        self.assertIsNone(result["comparison"]["agreement"])
        self.assertTrue(all(value is None for value in result["rates"].values()))
        self.assertEqual(result["counts"]["excluded_from_scoring"], 5)

    def test_modified_duplicate_and_incomplete_packets_rejected(self):
        labels = {1: "important", 2: "important", 3: "noise", 4: "outside", 5: "noise"}
        self.label(self.first, labels)
        with self.first.open(encoding="utf-8-sig", newline="") as file:
            rows = list(csv.DictReader(file))
        for replacement in (
            [rows[0]] + rows,
            rows[:-1],
            [rows[0] | {"text": "modified"}] + rows[1:],
        ):
            with self.first.open("w", encoding="utf-8-sig", newline="") as file:
                writer = csv.DictWriter(file, fieldnames=FIELDS)
                writer.writeheader()
                writer.writerows(replacement)
            with self.assertRaises(ValueError):
                read_review(self.cases, self.first)

    def test_same_file_and_spreadsheet_formulas_rejected(self):
        with self.assertRaises(ValueError):
            compare(self.cases, self.first, self.first)
        self.cases["cases"][0]["messages"][0]["text"] = '  =HYPERLINK("https://invalid")'
        with self.assertRaises(ValueError):
            prepare(self.cases, self.root / "unsafe.csv")


if __name__ == "__main__":
    unittest.main()
