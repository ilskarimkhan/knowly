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
    if not cases["queries"] or not cases["documents"]:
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
                    "original_relevant": chunk_id in query["relevant"],
                }
    known = {item["chunk_id"] for item in result.values()}
    for query in cases["queries"]:
        if any(ident not in known for ident in query["relevant"]):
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("prepare", "validate", "compare"):
        command = sub.add_parser(action)
        command.add_argument("--cases", default="evals/retrieval_cases.json")
        if action == "prepare":
            command.add_argument("--output", required=True)
            command.add_argument("--seed", type=int, default=2026)
        elif action == "validate":
            command.add_argument("--input", required=True)
            command.add_argument("--reviewer", required=True)
        else:
            command.add_argument("--first", required=True)
            command.add_argument("--second", required=True)
    args = parser.parse_args()
    cases = json.loads(Path(args.cases).read_text())
    if args.action == "prepare":
        result = prepare(cases, args.output, args.seed)
    elif args.action == "validate":
        result = validate(cases, args.input, args.reviewer)
    else:
        result = compare(cases, args.first, args.second)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
