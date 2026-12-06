"""CLI benchmark for Gate B multilingual extraction quality (RU / KK / EN + mixed).

Usage:
    python -m tools.eval_extraction
    python -m tools.eval_extraction --corpus tools/eval_data/extraction_corpus_ru_kk_en.jsonl --verbose
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from app.chat_extraction import extract_candidates

DEFAULT_CORPUS_PATH = (
    Path(__file__).resolve().parent / "eval_data" / "extraction_corpus_ru_kk_en.jsonl"
)


def _match_keywords(pred_title: str, pred_evidence: str, keywords: list[str]) -> bool:
    haystack = f"{pred_title} {pred_evidence}".lower()
    return all(kw.lower() in haystack for kw in keywords)


def _deadlines_equal(pred_iso: str | None, exp_iso: str | None) -> bool:
    if exp_iso is None:
        return pred_iso is None
    if pred_iso is None:
        return False
    try:
        p_dt = datetime.fromisoformat(pred_iso)
        e_dt = datetime.fromisoformat(exp_iso)
        return abs((p_dt - e_dt).total_seconds()) <= 60
    except ValueError:
        return pred_iso == exp_iso


def _init_bucket() -> dict[str, int]:
    return {
        "examples": 0,
        "tp": 0,
        "fp": 0,
        "fn": 0,
        "deadline_checked": 0,
        "deadline_correct": 0,
        "uncertain_checked": 0,
        "uncertain_correct": 0,
        "noise_total": 0,
        "noise_fp": 0,
    }


def _finalize_bucket(b: dict[str, int]) -> dict[str, Any]:
    tp, fp, fn = b["tp"], b["fp"], b["fn"]
    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    dl_acc = b["deadline_correct"] / b["deadline_checked"] if b["deadline_checked"] else 1.0
    unc_acc = b["uncertain_correct"] / b["uncertain_checked"] if b["uncertain_checked"] else 1.0
    noise_fpr = b["noise_fp"] / b["noise_total"] if b["noise_total"] else 0.0
    return {
        **b,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "deadline_accuracy": round(dl_acc, 4),
        "uncertainty_accuracy": round(unc_acc, 4),
        "noise_fpr": round(noise_fpr, 4),
    }


async def _live_refine_if_enabled(text: str, ref_dt: datetime, fallback_result: Any) -> Any:
    """Optional live mode hook when --live is requested and KNOWLY_OFFLINE != 1."""
    if os.getenv("KNOWLY_OFFLINE") == "1":
        return fallback_result
    from app.ai_router import get_ai_router

    router = get_ai_router()
    if not router.get_providers(role="reasoning_code"):
        return fallback_result
    return fallback_result


def evaluate_corpus(
    corpus_path: Path | str = DEFAULT_CORPUS_PATH,
    *,
    live: bool = False,
) -> dict[str, Any]:
    path = Path(corpus_path)
    records = [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]

    overall = _init_bucket()
    by_lang: dict[str, dict[str, int]] = defaultdict(_init_bucket)
    by_category: dict[str, dict[str, int]] = defaultdict(_init_bucket)
    errors: list[dict[str, Any]] = []

    for rec in records:
        lang = rec["language"]
        cat = rec["category"]
        ref_dt = datetime.fromisoformat(rec["reference_datetime"])
        res = extract_candidates(rec["text"], reference_datetime=ref_dt)
        if live:
            res = asyncio.run(_live_refine_if_enabled(rec["text"], ref_dt, res))

        preds = res.candidates
        expected = rec["expected_tasks"]

        for b in (overall, by_lang[lang], by_category[cat]):
            b["examples"] += 1

        if not expected:
            for b in (overall, by_lang[lang], by_category[cat]):
                b["noise_total"] += 1
                if preds:
                    b["noise_fp"] += 1
                    b["fp"] += len(preds)
            if preds:
                errors.append(
                    {
                        "id": rec["id"],
                        "type": "noise_fp",
                        "text": rec["text"],
                        "pred_titles": [p.title for p in preds],
                    }
                )
            continue

        used_preds: set[int] = set()
        for exp in expected:
            matched_idx = None
            for i, p in enumerate(preds):
                if i in used_preds:
                    continue
                if _match_keywords(p.title, p.evidence, exp["title_keywords"]):
                    matched_idx = i
                    break

            if matched_idx is None:
                for b in (overall, by_lang[lang], by_category[cat]):
                    b["fn"] += 1
                errors.append(
                    {
                        "id": rec["id"],
                        "type": "missed_candidate",
                        "text": rec["text"],
                        "expected": exp,
                        "preds": [p.title for p in preds],
                    }
                )
                continue

            used_preds.add(matched_idx)
            pred = preds[matched_idx]
            for b in (overall, by_lang[lang], by_category[cat]):
                b["tp"] += 1

            exp_unc = bool(exp.get("uncertain_deadline", False))
            if exp_unc:
                ok_unc = pred.uncertain_deadline and pred.deadline is None
                for b in (overall, by_lang[lang], by_category[cat]):
                    b["uncertain_checked"] += 1
                    b["deadline_checked"] += 1
                    if ok_unc:
                        b["uncertain_correct"] += 1
                        b["deadline_correct"] += 1
                if not ok_unc:
                    errors.append(
                        {
                            "id": rec["id"],
                            "type": "missed_uncertainty",
                            "text": rec["text"],
                            "pred_deadline": pred.deadline,
                            "pred_uncertain": pred.uncertain_deadline,
                        }
                    )
            else:
                ok_dl = (not pred.uncertain_deadline) and _deadlines_equal(
                    pred.deadline, exp.get("deadline")
                )
                for b in (overall, by_lang[lang], by_category[cat]):
                    b["deadline_checked"] += 1
                    if ok_dl:
                        b["deadline_correct"] += 1
                if not ok_dl:
                    errors.append(
                        {
                            "id": rec["id"],
                            "type": "wrong_deadline",
                            "text": rec["text"],
                            "expected_deadline": exp.get("deadline"),
                            "pred_deadline": pred.deadline,
                            "pred_uncertain": pred.uncertain_deadline,
                        }
                    )

        extra_fp = len(preds) - len(used_preds)
        if extra_fp > 0:
            for b in (overall, by_lang[lang], by_category[cat]):
                b["fp"] += extra_fp
            errors.append(
                {
                    "id": rec["id"],
                    "type": "extra_candidate",
                    "text": rec["text"],
                    "extra": [preds[i].title for i in range(len(preds)) if i not in used_preds],
                }
            )

    return {
        "total_examples": len(records),
        "overall": _finalize_bucket(overall),
        "by_language": {k: _finalize_bucket(v) for k, v in sorted(by_lang.items())},
        "by_category": {k: _finalize_bucket(v) for k, v in sorted(by_category.items())},
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate Gate B RU/KK/EN extraction corpus.")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS_PATH)
    parser.add_argument("--live", action="store_true", help="Enable optional live AI path.")
    parser.add_argument("--verbose", action="store_true", help="Print all mismatched examples.")
    args = parser.parse_args(argv)

    report = evaluate_corpus(args.corpus, live=args.live)
    ov = report["overall"]
    print(f"Gate B Extraction Eval ({report['total_examples']} examples)")
    print(
        f"OVERALL: Precision={ov['precision'] * 100:.2f}% | Recall={ov['recall'] * 100:.2f}% | "
        f"DeadlineAcc={ov['deadline_accuracy'] * 100:.2f}% | UncertaintyAcc={ov['uncertainty_accuracy'] * 100:.2f}% | "
        f"NoiseFPR={ov['noise_fpr'] * 100:.2f}%"
    )
    print("\nBy Language:")
    for lang, m in report["by_language"].items():
        print(
            f"  {lang:>5}: examples={m['examples']:>3} P={m['precision'] * 100:6.2f}% "
            f"R={m['recall'] * 100:6.2f}% DL={m['deadline_accuracy'] * 100:6.2f}% NoiseFPR={m['noise_fpr'] * 100:5.2f}%"
        )

    if args.verbose or report["errors"]:
        print(f"\nErrors ({len(report['errors'])}):")
        for err in report["errors"][: 25 if args.verbose else 10]:
            print(" ", json.dumps(err, ensure_ascii=False))

    ok = (
        ov["precision"] >= 0.95
        and ov["recall"] >= 0.90
        and ov["deadline_accuracy"] >= 0.98
        and ov["noise_fpr"] <= 0.05
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
