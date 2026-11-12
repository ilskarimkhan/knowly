"""Offline E5 similarity diagnostics on labelled claims; never an entailment verdict.

Optional onnxruntime, numpy and tokenizers are needed only to run the model.
No server or network is used; output contains IDs and scores, not input text.
"""

import argparse
import json
import math
from pathlib import Path

from tools.evaluate_claim_cues import LABELS, evaluate


def report(data, scores, thresholds=(0.8, 0.85)):
    validated = evaluate(data)
    if not isinstance(scores, dict) or set(scores) != {row["id"] for row in validated["cases"]}:
        raise ValueError("A score is required for every case and no others")
    for score in scores.values():
        if type(score) not in (int, float) or not math.isfinite(score) or not -1 <= score <= 1:
            raise ValueError("Scores must be finite cosine values")
    if not thresholds or any(
        type(t) not in (int, float) or not math.isfinite(t) or not -1 <= t <= 1 for t in thresholds
    ):
        raise ValueError("Invalid diagnostic thresholds")
    groups = {}
    for label in LABELS:
        rows = [row for row in validated["cases"] if row["label"] == label]
        values = [scores[row["id"]] for row in rows]
        groups[label] = {
            "cases": len(rows),
            "mean_similarity": round(sum(values) / len(values), 6) if values else None,
            "above_cutoff": {str(t): sum(value >= t for value in values) for t in thresholds},
        }
    return {
        "scope": "synthetic developer-labelled data; similarity is not entailment or fact checking",
        "independent_review_verified": False,
        "semantic_support_verified": False,
        "threshold_calibrated": False,
        "groups": groups,
        "cases": [
            {"id": row["id"], "label": row["label"], "cosine": round(scores[row["id"]], 6)}
            for row in validated["cases"]
        ],
    }


def model_scores(data, model_dir, threads=2):
    # Validate all text before loading the optional model or reading its inputs.
    evaluate(data)
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    model_dir = Path(model_dir)
    tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=512)
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    session = ort.InferenceSession(
        str(model_dir / "model_quantized.onnx"),
        sess_options=options,
        providers=["CPUExecutionProvider"],
    )
    names = {item.name for item in session.get_inputs()}

    def vector(text):
        encoded = tokenizer.encode(text)
        inputs = {
            "input_ids": np.asarray([encoded.ids], dtype=np.int64),
            "attention_mask": np.asarray([encoded.attention_mask], dtype=np.int64),
            "token_type_ids": np.asarray([encoded.type_ids], dtype=np.int64),
        }
        state = session.run(None, {k: v for k, v in inputs.items() if k in names})[0]
        mask = inputs["attention_mask"][..., None]
        pooled = (state * mask).sum(axis=1) / mask.sum(axis=1)
        norm = float(np.linalg.norm(pooled))
        if not math.isfinite(norm) or not norm:
            raise ValueError("Invalid embedding")
        return pooled[0] / norm

    return {
        case["id"]: max(
            -1.0,
            min(
                1.0,
                float(
                    np.dot(vector("query: " + case["claim"]), vector("passage: " + case["quote"]))
                ),
            ),
        )
        for case in data["cases"]
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--cases", default="evals/claim_support_synthetic.json")
    parser.add_argument("--threads", type=int, choices=range(1, 33), default=2)
    args = parser.parse_args()
    data = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    print(
        json.dumps(
            report(data, model_scores(data, args.model_dir, args.threads)),
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
