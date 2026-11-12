import copy
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from app.models import Extraction
from tools.evaluate_source import replay, report, validate_cases


def ideal_prediction(case):
    """Construct answers from the labels solely to test the evaluator, not a model."""
    result = {"tasks": [], "edits": [], "needs_clarification": False}
    for expected in case["expected"]:
        spans = expected["evidence_support"]
        start = min(case["text"].index(span) for span in spans)
        end = max(case["text"].index(span) + len(span) for span in spans)
        common = {
            "evidence": case["text"][start:end],
            "uncertain_fields": expected["uncertain_fields"],
        }
        if expected["kind"] == "create_task":
            result["tasks"].append(
                {
                    **common,
                    "title": expected["accepted_titles"][0],
                    "deadline": expected["deadline"],
                    "duration_minutes": expected["duration_minutes"],
                    "confidence": 0.9,
                }
            )
        else:
            result["edits"].append(
                {
                    **common,
                    "action": expected["kind"],
                    "task_id": expected["task_id"],
                    **expected["fields"],
                }
            )
        result["needs_clarification"] |= bool(expected["uncertain_fields"])
    if not case["expected"]:
        result["needs_clarification"] = case["empty_status"] == "needs_clarification"
    return result


class SourceEvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = validate_cases(
            json.loads(Path("evals/source_cases.json").read_text(encoding="utf-8"))
        )
        cls.by_id = {case["id"]: case for case in cls.cases}

    def test_schema_and_candidate_limit(self):
        self.assertEqual(len(self.cases), 26)
        self.assertEqual(sum(case["language"] == "kk" for case in self.cases), 13)
        sample = ideal_prediction(self.by_id["ru_create_explicit"])["tasks"][0]
        edit = ideal_prediction(self.by_id["ru_cancel"])["edits"][0]
        Extraction.model_validate({"tasks": [sample] * 7, "edits": [edit]})
        with self.assertRaises(ValidationError):
            Extraction.model_validate({"tasks": [sample] * 8, "edits": [edit]})
        invalid = copy.deepcopy(self.by_id["ru_shift"])
        invalid["expected"][0]["task_id"] = "00000000-0000-4000-8000-000000000099"
        with self.assertRaises(ValueError):
            validate_cases([invalid])

    def test_gold_derived_replay_checks_harness_not_model_accuracy(self):
        predictions = {case["id"]: ideal_prediction(case) for case in self.cases}
        with patch.dict(
            os.environ,
            {"DATABASE_URL": "must-not-be-inherited", "GROQ_API_KEY": "must-not-be-inherited"},
        ):
            results = replay(self.cases, predictions)
        scored = report(self.cases, predictions, results)
        self.assertEqual(scored["overall"]["strict_recall"], 1.0, scored["cases"])
        self.assertEqual(scored["overall"]["strict_precision"], 1.0, scored["cases"])
        self.assertEqual(scored["overall"]["uncertainty_abstention"], 1.0)
        self.assertEqual(scored["overall"]["empty_case_accuracy"], 1.0)

    def test_errors_and_missing_predictions_are_counted(self):
        ids = [
            "ru_create_explicit",
            "ru_missing_both",
            "ru_shift",
            "ru_negative",
            "kk_missing_both",
        ]
        cases = [self.by_id[ident] for ident in ids]
        predictions = {ident: ideal_prediction(self.by_id[ident]) for ident in ids[:-1]}
        predictions["ru_create_explicit"]["tasks"].append(
            copy.deepcopy(predictions["ru_create_explicit"]["tasks"][0])
        )
        predictions["ru_missing_both"]["tasks"][0]["deadline"] = "2030-01-12T13:00:00Z"
        predictions["ru_missing_both"]["tasks"][0]["uncertain_fields"] = ["duration_minutes"]
        predictions["ru_shift"]["edits"][0]["task_id"] = "00000000-0000-4000-8000-000000000099"
        predictions["ru_negative"]["tasks"] = [
            copy.deepcopy(ideal_prediction(self.by_id["ru_create_explicit"])["tasks"][0])
        ]
        results = replay(cases, predictions)
        rows = report(cases, predictions, results)["cases"]
        self.assertEqual(rows["ru_create_explicit"]["true_positive"], 1)
        self.assertEqual(rows["ru_create_explicit"]["false_positive"], 1)
        self.assertEqual(rows["ru_missing_both"]["model_invented_unknown_fields"], 1)
        self.assertEqual(rows["ru_missing_both"]["invented_unknown_fields"], 0)
        self.assertEqual(rows["ru_missing_both"]["correctly_abstained_fields"], 2)
        self.assertEqual(rows["ru_shift"]["invalid_target_edits"], 1)
        self.assertEqual(rows["ru_negative"]["negative_raw_actions"], 1)
        self.assertEqual(rows["kk_missing_both"]["missing_predictions"], 1)
        self.assertEqual(rows["kk_missing_both"]["correctly_abstained_fields"], 0)

    def test_literal_quote_does_not_imply_full_label_support(self):
        case = self.by_id["ru_create_explicit"]
        prediction = ideal_prediction(case)
        prediction["tasks"][0]["evidence"] = "Алгебра"
        predictions = {case["id"]: prediction}
        rows = report([case], predictions, replay([case], predictions))["cases"]
        self.assertEqual(rows[case["id"]]["unsupported_evidence"], 1)
        self.assertEqual(rows[case["id"]]["false_negative"], 1)

    def test_field_quote_coverage_does_not_treat_partial_quote_as_complete(self):
        case = self.by_id["ru_create_explicit"]
        prediction = ideal_prediction(case)
        prediction["tasks"][0]["evidence"] = case["text"].split(", длительность")[0]
        predictions = {case["id"]: prediction}
        row = report([case], predictions, replay([case], predictions))["cases"][case["id"]]
        self.assertEqual(row["field_quote_labels"], 2)
        self.assertEqual(row["field_quote_supported"], 1)
        self.assertEqual(row["unsupported_evidence"], 1)

        absent = report([case], {}, replay([case], {}))["cases"][case["id"]]
        self.assertEqual(absent["field_quote_labels"], 2)
        self.assertEqual(absent["field_quote_supported"], 0)

    def test_field_support_labels_must_exist_in_source(self):
        case = copy.deepcopy(self.by_id["ru_create_explicit"])
        case["expected"][0]["field_evidence_support"]["deadline"] = ["not in source"]
        with self.assertRaises(ValueError):
            validate_cases([case])

        case = copy.deepcopy(self.by_id["ru_missing_both"])
        case["expected"][0]["field_evidence_support"] = {"deadline": ["Срок сдачи"]}
        with self.assertRaises(ValueError):
            validate_cases([case])

    def test_multiple_tasks_do_not_credit_the_other_tasks_quote(self):
        case = self.by_id["ru_two_tasks"]
        prediction = ideal_prediction(case)
        prediction["tasks"][1]["evidence"] = case["text"].split(". ")[0] + "."
        predictions = {case["id"]: prediction}
        row = report([case], predictions, replay([case], predictions))["cases"][case["id"]]
        self.assertEqual(row["field_quote_labels"], 4)
        self.assertEqual(row["field_quote_supported"], 2)
        self.assertEqual(row["true_positive"], 1)
        self.assertEqual(row["unsupported_evidence"], 1)


if __name__ == "__main__":
    unittest.main()
