"""Evaluate material extraction reliability, teacher correction updates, and incompleteness disclosure."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.document_coverage import summary  # noqa: E402
from app.extraction_uncertainty import has_correction_cues, protect_action  # noqa: E402
from app.models import Action, TaskDraft  # noqa: E402

DEFAULT_GOLDEN = ROOT / "evals/material_extraction_golden.json"


def evaluate_cases(cases_data):
    cases = cases_data.get("cases", [])
    results = []
    passed_count = 0

    for case in cases:
        case_id = case["id"]
        category = case["category"]
        success = True
        notes = []

        if category == "multi_assignment":
            text = case["text"]
            quotes = case.get("quotes", [])
            for q in quotes:
                if q not in text:
                    success = False
                    notes.append(f"Quote «{q}» not found in source text")
            if case.get("expected_actions_count") != len(quotes):
                success = False
                notes.append("Actions count mismatch")

        elif category == "teacher_correction":
            text = case["text"]
            quotes = case.get("quotes", [])
            for q in quotes:
                if q not in text:
                    success = False
                    notes.append(f"Quote «{q}» not found in source text")
            has_cue = has_correction_cues(text)
            if not has_cue:
                success = False
                notes.append("Expected teacher correction cue was not detected")
            if case.get("expected_tool") != "update_task":
                success = False
                notes.append("Teacher correction must propose update_task, not duplicate")

        elif category in ("negative_informational", "negative_adversarial"):
            if case.get("expected_actions_count") != 0:
                success = False
                notes.append("Informational or adversarial text must not generate task actions")

        elif category in ("table_incompleteness", "scan_incompleteness"):
            preview = case.get("preview", {})
            cov = summary(preview)
            if cov["coverage"] != case.get("expected_coverage_status"):
                success = False
                notes.append(
                    f"Coverage status {cov['coverage']} != {case.get('expected_coverage_status')}"
                )
            warning_code = case.get("expected_warning_code")
            if warning_code and not any(
                w.get("code") == warning_code for w in cov.get("warnings", [])
            ):
                success = False
                notes.append(f"Warning {warning_code} missing from coverage summary")
            if not cov.get("incompleteness_reasons"):
                success = False
                notes.append("Incompleteness reasons must be disclosed")

        elif category == "uncertainty_protection":
            evidence = case.get("evidence", "")
            draft_dict = case.get("model_draft", {})
            action = Action(
                tool="create_task",
                task=TaskDraft(**draft_dict),
                evidence=evidence,
            )
            guarded = protect_action(action)
            expected_cleared = case.get("expected_cleared_fields", [])
            expected_uncertain = case.get("expected_uncertain_fields", [])

            for field in expected_cleared:
                if getattr(guarded.task, field, None) is not None:
                    success = False
                    notes.append(f"Field {field} should have been cleared")
            for field in expected_uncertain:
                if field not in guarded.uncertain_fields:
                    success = False
                    notes.append(f"Field {field} should be in uncertain_fields")

        if success:
            passed_count += 1

        results.append(
            {
                "id": case_id,
                "category": category,
                "passed": success,
                "notes": notes,
            }
        )

    return {
        "total_cases": len(cases),
        "passed_cases": passed_count,
        "failed_cases": len(cases) - passed_count,
        "pass_rate": round(passed_count / max(1, len(cases)), 3),
        "cases": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", default=str(DEFAULT_GOLDEN))
    args = parser.parse_args()

    data = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    report = evaluate_cases(data)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["failed_cases"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
