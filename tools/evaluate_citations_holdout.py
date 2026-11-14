"""Independent evaluation of citation fidelity and claim support on held-out examples.

Evaluates literal evidence support metrics (lexical overlap, unsupported terms)
and heuristic claim-warning cues (number mismatches, negation conflicts, ordering)
without making false assertions of full semantic entailment.
"""

import argparse
import json
from collections import Counter
from pathlib import Path

from app.claim_cues import claim_cues
from app.evidence_check import claim_support_metrics

LABELS = ("supported", "contradicted", "insufficient")


def evaluate_case(case: dict) -> dict:
    claim = case["claim"]
    quote = case["quote"]
    metrics = claim_support_metrics(claim, quote)
    warnings = claim_cues(claim, quote)

    return {
        "id": case["id"],
        "label": case["label"],
        "language": case.get("language", "ru"),
        "claim": claim,
        "quote": quote,
        "lexical_overlap": metrics["lexical_overlap"],
        "supported_terms": metrics["supported_terms"],
        "unsupported_terms": metrics["unsupported_terms"],
        "unsupported_terms_count": len(metrics["unsupported_terms"]),
        "warnings": warnings,
        "has_warnings": bool(warnings),
    }


def evaluate(data: dict) -> dict:
    cases = data.get("cases") if isinstance(data, dict) else None
    if not isinstance(cases, list) or not cases:
        raise ValueError("Expected a non-empty list of cases")

    evaluated_cases = [evaluate_case(c) for c in cases]

    groups = {}
    for label in LABELS:
        group_cases = [c for c in evaluated_cases if c["label"] == label]
        if not group_cases:
            continue
        overlaps = [c["lexical_overlap"] for c in group_cases]
        warning_counts = [c["has_warnings"] for c in group_cases]
        unsupported_counts = [c["unsupported_terms_count"] for c in group_cases]
        warning_types = Counter(w for c in group_cases for w in c["warnings"])

        groups[label] = {
            "total_cases": len(group_cases),
            "mean_lexical_overlap": round(sum(overlaps) / len(overlaps), 4),
            "cases_with_warnings": sum(warning_counts),
            "cases_without_warnings": len(group_cases) - sum(warning_counts),
            "warning_rate": round(sum(warning_counts) / len(group_cases), 4),
            "mean_unsupported_terms": round(sum(unsupported_counts) / len(unsupported_counts), 2),
            "warnings_distribution": dict(warning_types),
        }

    languages = sorted({c["language"] for c in evaluated_cases})
    by_language = {}
    for lang in languages:
        lang_cases = [c for c in evaluated_cases if c["language"] == lang]
        by_language[lang] = {
            "total_cases": len(lang_cases),
            "mean_lexical_overlap": round(
                sum(c["lexical_overlap"] for c in lang_cases) / len(lang_cases), 4
            ),
            "warning_rate": round(sum(c["has_warnings"] for c in lang_cases) / len(lang_cases), 4),
        }

    return {
        "dataset_description": data.get("description", "Held-out citation cases"),
        "total_cases": len(evaluated_cases),
        "independent_evaluation": True,
        "semantic_support_verified": False,
        "honesty_notice": (
            "Lexical overlap and heuristic cue warnings measure textual agreement and discrepancy cues, "
            "not formal semantic entailment or absolute factual correctness."
        ),
        "groups": groups,
        "by_language": by_language,
        "cases": evaluated_cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cases",
        default="evals/citations_holdout_cases.json",
        help="Path to held-out citation cases JSON",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Optional path to save JSON report",
    )
    args = parser.parse_args()

    input_path = Path(args.cases)
    if not input_path.exists():
        raise SystemExit(f"Cases file not found: {input_path}")

    report = evaluate(json.loads(input_path.read_text(encoding="utf-8")))
    formatted = json.dumps(report, ensure_ascii=False, indent=2)

    if args.output:
        Path(args.output).write_text(formatted + "\n", encoding="utf-8")
        print(f"Report saved to {args.output}")
    else:
        print(formatted)


if __name__ == "__main__":
    main()
