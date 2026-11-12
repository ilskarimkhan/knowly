"""Create a blind synthetic relevance packet and validate a completed review."""

import argparse
import csv
import json
import random
from pathlib import Path

FIELDS = ("query_id", "query", "chunk_id", "chunk", "judgment")
LABELS = {"relevant", "irrelevant", "unsure"}


def pairs(cases):
    result = {}
    query_ids, document_ids = set(), set()
    if not cases.get("queries") or not cases.get("documents"):
        raise ValueError("At least one query and document are required")
    for query in cases["queries"]:
        if (
            not isinstance(query["id"], str)
            or not query["id"]
            or not isinstance(query["text"], str)
            or not query["text"]
            or query["id"] in query_ids
        ):
            raise ValueError("Invalid or duplicate query")
        query_ids.add(query["id"])
    for doc in cases["documents"]:
        if (
            not isinstance(doc["id"], str)
            or not doc["id"]
            or type(doc["allowed"]) is not bool
            or not doc["chunks"]
            or any(not isinstance(text, str) for text in doc["chunks"])
            or doc["id"] in document_ids
        ):
            raise ValueError("Invalid or duplicate document")
        document_ids.add(doc["id"])
    for query in cases["queries"]:
        for doc in cases["documents"]:
            for number, text in enumerate(doc["chunks"]):
                chunk_id = doc["id"] + ":" + str(number)
                result[(query["id"], chunk_id)] = {
                    "query_id": query["id"],
                    "query": query["text"],
                    "chunk_id": chunk_id,
                    "chunk": text,
                    "judgment": "",
                    "allowed": doc["allowed"],
                    "original_relevant": chunk_id in query.get("relevant", []),
                }
    known = {item["chunk_id"] for item in result.values()}
    for query in cases["queries"]:
        if any(ident not in known for ident in query.get("relevant", [])):
            raise ValueError("Unknown relevant fragment")
    return result


def prepare(cases, output, seed=2026):
    rows = list(pairs(cases).values())
    for row in rows:
        if any(
            str(row[key]).lstrip().startswith(("=", "+", "-", "@"))
            or str(row[key]).startswith(("\t", "\r"))
            for key in FIELDS[:-1]
        ):
            raise ValueError(
                "Unsafe spreadsheet cell; use a synthetic fixture without formula prefixes"
            )
    random.Random(seed).shuffle(rows)
    with Path(output).open("x", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return {"pairs": len(rows), "labels_included": False}


def read_labels(cases, input_path):
    expected, submitted = pairs(cases), {}
    with Path(input_path).open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != list(FIELDS):
            raise ValueError("Unexpected columns")
        for row in reader:
            if None in row or any(row.get(key) is None for key in FIELDS):
                raise ValueError("Malformed row")
            key = (row["query_id"], row["chunk_id"])
            if key not in expected or key in submitted:
                raise ValueError("Unknown or repeated pair")
            reference = expected[key]
            if row["query"] != reference["query"] or row["chunk"] != reference["chunk"]:
                raise ValueError("Query or fragment was modified")
            label = row["judgment"].strip().lower()
            if label not in LABELS:
                raise ValueError("Every row needs relevant, irrelevant or unsure")
            submitted[key] = label
    if len(submitted) != len(expected):
        raise ValueError("Incomplete packet")
    return expected, submitted


def validate(cases, input_path, reviewer):
    if not reviewer.strip() or len(reviewer) > 100:
        raise ValueError("Provide a reviewer pseudonym of at most 100 characters")
    expected, submitted = read_labels(cases, input_path)
    disagreements = []
    for key, label in submitted.items():
        item = expected[key]
        if (
            item["allowed"]
            and label != "unsure"
            and (label == "relevant") != item["original_relevant"]
        ):
            disagreements.append(
                {
                    "query_id": key[0],
                    "chunk_id": key[1],
                    "review": label,
                    "original_relevant": item["original_relevant"],
                }
            )
    return {
        "reviewer": reviewer,
        "pairs": len(submitted),
        "uncertain": sum(v == "unsure" for v in submitted.values()),
        "disagreements": disagreements,
        "independence_verified": False,
        "note": "Human independence and expertise require separate verification; no labels are changed.",
    }


def compare(cases, first, second):
    if Path(first).samefile(second):
        raise ValueError("Provide two separate review files")
    _, a = read_labels(cases, first)
    _, b = read_labels(cases, second)
    clear = [(a[key], b[key]) for key in a if a[key] != "unsure" and b[key] != "unsure"]
    count = len(clear)
    agree = sum(left == right for left, right in clear)
    kappa = None
    if count:
        observed = agree / count
        left_yes = sum(left == "relevant" for left, _ in clear) / count
        right_yes = sum(right == "relevant" for _, right in clear) / count
        chance = left_yes * right_yes + (1 - left_yes) * (1 - right_yes)
        if chance < 1:
            kappa = (observed - chance) / (1 - chance)
    return {
        "pairs": len(a),
        "comparable": count,
        "uncertain": len(a) - count,
        "agreement": agree / count if count else None,
        "cohen_kappa": kappa,
        "disagreements": [
            {"query_id": key[0], "chunk_id": key[1], "first": a[key], "second": b[key]}
            for key in a
            if a[key] != b[key] or "unsure" in (a[key], b[key])
        ],
        "independence_verified": False,
        "note": "No labels are changed; adjudicate disagreements independently.",
    }


def split(cases, tuning_output, held_out_output, ratio=0.5, seed=2026):
    if not (0.1 <= ratio <= 0.9):
        raise ValueError("split ratio must be between 0.1 and 0.9")
    tuning_path, held_out_path = Path(tuning_output), Path(held_out_output)
    if tuning_path.exists() or held_out_path.exists():
        raise FileExistsError("Output files must not already exist")
    queries = list(cases["queries"])
    positives = [q for q in queries if q.get("relevant")]
    negatives = [q for q in queries if not q.get("relevant")]
    random.Random(seed).shuffle(positives)
    random.Random(seed + 1).shuffle(negatives)
    pos_cut = (
        max(1, min(len(positives) - 1, int(round(len(positives) * ratio))))
        if len(positives) > 1
        else len(positives)
    )
    neg_cut = (
        max(1, min(len(negatives) - 1, int(round(len(negatives) * ratio))))
        if len(negatives) > 1
        else len(negatives)
    )
    tuning_queries = sorted(positives[:pos_cut] + negatives[:neg_cut], key=lambda q: q["id"])
    held_out_queries = sorted(positives[pos_cut:] + negatives[neg_cut:], key=lambda q: q["id"])

    tuning_cases = {
        "description": cases.get("description", "") + " (tuning split)",
        "partition": "tuning",
        "split_ratio": ratio,
        "split_seed": seed,
        "independent_review": cases.get("independent_review", False),
        "documents": cases["documents"],
        "queries": tuning_queries,
    }
    held_out_cases = {
        "description": cases.get("description", "") + " (held-out test split)",
        "partition": "held_out",
        "split_ratio": ratio,
        "split_seed": seed,
        "independent_review": cases.get("independent_review", False),
        "documents": cases["documents"],
        "queries": held_out_queries,
    }
    tuning_path.write_text(
        json.dumps(tuning_cases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    held_out_path.write_text(
        json.dumps(held_out_cases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return {
        "tuning_queries": len(tuning_queries),
        "held_out_queries": len(held_out_queries),
        "total_queries": len(queries),
        "tuning_output": str(tuning_path),
        "held_out_output": str(held_out_path),
    }


def adjudicate(cases, first, second, output, adjudicator="adjudicator"):
    if not adjudicator.strip() or len(adjudicator) > 100:
        raise ValueError("Provide an adjudicator pseudonym of at most 100 characters")
    if Path(first).samefile(second):
        raise ValueError("Provide two separate review files")
    output_path = Path(output)
    if output_path.exists():
        raise FileExistsError("Output file must not already exist")
    expected, a = read_labels(cases, first)
    _, b = read_labels(cases, second)

    agreed_relevant = set()
    agreed_irrelevant = set()
    disagreements = []
    comparable_count = 0
    agreement_matches = 0

    for key in expected:
        label_a = a[key]
        label_b = b[key]
        if label_a != "unsure" and label_b != "unsure":
            comparable_count += 1
            if label_a == label_b:
                agreement_matches += 1
        if label_a == "relevant" and label_b == "relevant":
            agreed_relevant.add(key)
        elif label_a == "irrelevant" and label_b == "irrelevant":
            agreed_irrelevant.add(key)
        else:
            disagreements.append(
                {"query_id": key[0], "chunk_id": key[1], "first": label_a, "second": label_b}
            )

    agreement = agreement_matches / comparable_count if comparable_count else None
    kappa = None
    if comparable_count:
        observed = agreement
        clear = [(a[k], b[k]) for k in a if a[k] != "unsure" and b[k] != "unsure"]
        left_yes = sum(left == "relevant" for left, _ in clear) / comparable_count
        right_yes = sum(right == "relevant" for _, right in clear) / comparable_count
        chance = left_yes * right_yes + (1 - left_yes) * (1 - right_yes)
        if chance < 1:
            kappa = (observed - chance) / (1 - chance)

    adjudicated_queries = []
    for query in cases["queries"]:
        relevant_chunks = sorted(
            chunk_id for q_id, chunk_id in agreed_relevant if q_id == query["id"]
        )
        adjudicated_queries.append(
            {
                "id": query["id"],
                "text": query["text"],
                "relevant": relevant_chunks,
            }
        )

    adjudicated_cases = {
        "description": "Independently reviewed and adjudicated retrieval dataset",
        "independent_review": True,
        "adjudicated": True,
        "adjudicator": adjudicator,
        "reviewers": [Path(first).stem, Path(second).stem],
        "agreement_stats": {
            "total_pairs": len(expected),
            "comparable": comparable_count,
            "uncertain": len(expected) - comparable_count,
            "agreement": agreement,
            "cohen_kappa": kappa,
            "agreed_relevant": len(agreed_relevant),
            "agreed_irrelevant": len(agreed_irrelevant),
            "disagreements": len(disagreements),
        },
        "documents": cases["documents"],
        "queries": adjudicated_queries,
        "disagreements": disagreements,
    }
    output_path.write_text(
        json.dumps(adjudicated_cases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return {
        "output": str(output_path),
        "queries": len(adjudicated_queries),
        "agreed_relevant_pairs": len(agreed_relevant),
        "disagreements_count": len(disagreements),
        "agreement": agreement,
        "cohen_kappa": kappa,
        "independent_review": True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("prepare", "validate", "compare", "split", "adjudicate"):
        command = sub.add_parser(action)
        command.add_argument("--cases", default="evals/retrieval_cases.json")
        if action == "prepare":
            command.add_argument("--output", required=True)
            command.add_argument("--seed", type=int, default=2026)
        elif action == "validate":
            command.add_argument("--input", required=True)
            command.add_argument("--reviewer", required=True)
        elif action == "compare":
            command.add_argument("--first", required=True)
            command.add_argument("--second", required=True)
        elif action == "split":
            command.add_argument("--tuning-output", required=True)
            command.add_argument("--held-out-output", required=True)
            command.add_argument("--ratio", type=float, default=0.5)
            command.add_argument("--seed", type=int, default=2026)
        elif action == "adjudicate":
            command.add_argument("--first", required=True)
            command.add_argument("--second", required=True)
            command.add_argument("--output", required=True)
            command.add_argument("--adjudicator", default="adjudicator")
    args = parser.parse_args()
    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    if args.action == "prepare":
        result = prepare(cases, args.output, args.seed)
    elif args.action == "validate":
        result = validate(cases, args.input, args.reviewer)
    elif args.action == "compare":
        result = compare(cases, args.first, args.second)
    elif args.action == "split":
        result = split(cases, args.tuning_output, args.held_out_output, args.ratio, args.seed)
    else:
        result = adjudicate(cases, args.first, args.second, args.output, args.adjudicator)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
