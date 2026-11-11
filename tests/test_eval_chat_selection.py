import json
import unittest
from unittest.mock import patch

from app.chat_selection import Candidate
from tools.eval_chat_selection import DEFAULT, evaluate


class SelectionEvaluationTests(unittest.TestCase):
    def test_reports_misses_demotions_and_protected_scope(self):
        data = json.loads(DEFAULT.read_text(encoding="utf-8"))
        result = evaluate(data)
        counts = result["counts"]
        self.assertEqual(counts["important"], 10)
        self.assertEqual(counts["outside_selected"], 0)
        self.assertEqual(counts["outside_context_inclusions"], 0)
        self.assertEqual(
            len(result["missed_important"]), counts["important"] - counts["important_selected"]
        )
        self.assertEqual(
            len(result["demoted_important"]),
            counts["important_selected"] - counts["important_normal"],
        )

    def test_metrics_distinguish_omitted_and_demoted(self):
        data = {
            "cases": [
                {
                    "id": "x",
                    "rules": {},
                    "messages": [
                        {"id": 1, "chat": "1", "hours": 1, "text": "a", "label": "important"},
                        {"id": 2, "chat": "1", "hours": 1, "text": "b", "label": "important"},
                        {"id": 3, "chat": "1", "hours": 1, "text": "c", "label": "outside"},
                    ],
                }
            ]
        }
        with patch(
            "tools.eval_chat_selection.select",
            return_value=[Candidate("1", 2, "low", (), (3,)), Candidate("1", 3, "normal", (), ())],
        ):
            result = evaluate(data)
        self.assertEqual(result["missed_important"][0]["id"], 1)
        self.assertEqual(result["demoted_important"][0]["id"], 2)
        self.assertEqual(result["counts"]["outside_selected"], 1)
        self.assertEqual(result["counts"]["outside_context_inclusions"], 1)

    def test_rejects_duplicate_case(self):
        case = {"id": "x", "rules": {}, "messages": []}
        with self.assertRaises(ValueError):
            evaluate({"cases": [case, case]})
