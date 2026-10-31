"""Evaluate the production lexical retrieval path on disposable synthetic data."""

import argparse
import asyncio
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4


async def evaluate(cases, limit=3, path="knowledge"):
    from app.db import db
    from app.knowledge import retrieve

    if not 1 <= limit <= 20:
        raise ValueError("limit must be between 1 and 20")
    if path not in ("knowledge", "agent") or (path == "agent" and limit > 4):
        raise ValueError("agent path supports at most four results")
    with tempfile.TemporaryDirectory(prefix="knowly-retrieval-eval-") as directory:
        env = {
            "KNOWLY_DB": str(Path(directory) / "eval.db"),
            "KNOWLY_NODE_ROLE": "device",
            "KNOWLY_MODE": "local",
            "KNOWLY_AUTH_MODE": "local",
            "KNOWLY_EMBED_PROVIDER": "auto",
        }
        with patch.dict(os.environ, env, clear=True):
            user = str(uuid4())
            with db(write=True) as c:
                c.execute("INSERT INTO users VALUES(?,?)", (user, user))
                for document in cases["documents"]:
                    ident = document["id"]
                    c.execute(
                        "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                        (ident, user, ident + ".txt", "txt", "{}", "\n".join(document["chunks"])),
                    )
                    c.execute(
                        "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,?)",
                        (user, ident, int(document["allowed"])),
                    )
                    for index, text in enumerate(document["chunks"]):
                        c.execute(
                            "INSERT INTO chunks VALUES(?,?,?,?,?)",
                            (ident + ":" + str(index), user, ident, index, text),
                        )
            results = []
            for case in cases["queries"]:
                if path == "agent":
                    from app.agent import search_context
                    from app.provenance import Reader

                    with db(read_only=True) as c:
                        items, truncated = search_context(c, user, case["text"], Reader(c, user))
                    result = {"items": items[:limit], "scan_truncated": truncated}
                else:
                    result = await retrieve(user, case["text"], limit=limit)
                found = [item["id"] for item in result["items"]]
                found_documents = [item["document_id"] for item in result["items"]]
                relevant = set(case["relevant"])
                matches = relevant.intersection(found)
                rank = next(
                    (index + 1 for index, value in enumerate(found) if value in relevant), None
                )
                results.append(
                    {
                        "id": case["id"],
                        "relevant": sorted(relevant),
                        "retrieved": found,
                        "retrieved_documents": found_documents,
                        "precision_at_k": len(matches) / limit,
                        "recall": len(matches) / len(relevant) if relevant else None,
                        "reciprocal_rank": 1 / rank if rank else 0,
                        "unexpected_results": bool(found) if not relevant else False,
                        "scan_truncated": result["scan_truncated"],
                    }
                )
            positive = [row for row in results if row["recall"] is not None]
            denied = {doc["id"] for doc in cases["documents"] if not doc["allowed"]}
            return {
                "method": "production "
                + path
                + " lexical retrieval; synthetic fixture; no external calls",
                "limit": limit,
                "queries": len(results),
                "mean_precision_at_k": sum(r["precision_at_k"] for r in results) / len(results)
                if results
                else None,
                "mean_recall": sum(r["recall"] for r in positive) / len(positive)
                if positive
                else None,
                "mean_reciprocal_rank": sum(r["reciprocal_rank"] for r in positive) / len(positive)
                if positive
                else None,
                "negative_queries_with_results": sum(r["unexpected_results"] for r in results),
                "denied_document_leaks": sum(
                    len(set(r["retrieved_documents"]) & denied) for r in results
                ),
                "results": results,
            }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", default="evals/retrieval_cases.json")
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--path", choices=("knowledge", "agent"), default="knowledge")
    args = parser.parse_args()
    report = asyncio.run(evaluate(json.loads(Path(args.cases).read_text()), args.limit, args.path))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
