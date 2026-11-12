"""Measure warning frequency on labelled examples, not semantic correctness."""

import argparse
import json
from collections import Counter
from pathlib import Path

from app.claim_cues import claim_cues

LABELS = ("supported", "contradicted", "insufficient")


def evaluate(data):
    cases = data.get("cases") if isinstance(data, dict) else None
    if not isinstance(cases, list) or not 1 <= len(cases) <= 1000:
        raise ValueError("Expected 1–1000 cases")
    seen, rows = set(), []
    for case in cases:
        if not isinstance(case, dict) or set(case) != {"id", "label", "claim", "quote"}:
            raise ValueError("Invalid case fields")
        ident, label, claim, quote = (case[key] for key in ("id", "label", "claim", "quote"))
        if (
            not isinstance(ident, str)
            or not ident.strip()
            or ident in seen
            or label not in LABELS
            or not isinstance(claim, str)
            or not claim.strip()
            or len(claim) > 2000
            or not isinstance(quote, str)
            or not quote.strip()
            or len(quote) > 2000
        ):
            raise ValueError("Invalid case")
        seen.add(ident)
        rows.append({"id": ident, "label": label, "warnings": claim_cues(claim, quote)})
    groups = {}
    for label in LABELS:
        group = [row for row in rows if row["label"] == label]
        groups[label] = {
            "cases": len(group),
            "with_warning": sum(bool(row["warnings"]) for row in group),
            "without_warning": sum(not row["warnings"] for row in group),
            "warnings": dict(Counter(w for row in group for w in row["warnings"])),
        }
    return {
        "scope": "synthetic provisional labels; warnings are not semantic verdicts",
        "independent_review_verified": False,
        "semantic_support_verified": False,
        "groups": groups,
        "cases": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", default="evals/claim_support_synthetic.json")
    args = parser.parse_args()
    print(
        json.dumps(
            evaluate(json.loads(Path(args.cases).read_text(encoding="utf-8"))),
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
