"""Evaluate production retrieval on disposable synthetic data."""

import argparse
import asyncio
import json
import math
import os
import tempfile
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4


async def evaluate(
    cases,
    limit=3,
    path="knowledge",
    *,
    provider=None,
    model=None,
    url=None,
    min_similarity=None,
    embedding_format="plain",
    split="all",
):
    from app.db import db
    from app.knowledge import index_chunk, retrieve

    if not 1 <= limit <= 20:
        raise ValueError("limit must be between 1 and 20")
    if split not in ("all", "tuning", "held_out"):
        raise ValueError("split must be all, tuning or held_out")
    if path not in ("knowledge", "agent", "semantic") or (path == "agent" and limit > 4):
        raise ValueError("agent path supports at most four results")
    if path == "semantic":
        from app.runtime import loopback_url

        if provider not in ("ollama", "llamacpp") or not model or not url:
            raise ValueError(
                "semantic evaluation requires a local provider, model and loopback URL"
            )
        loopback_url(url)
        if embedding_format not in ("plain", "e5"):
            raise ValueError("invalid embedding format")
        if min_similarity is not None and (
            not math.isfinite(min_similarity) or not -1 <= min_similarity <= 1
        ):
            raise ValueError("minimum similarity must be finite and between -1 and 1")
    elif provider or model or url or min_similarity is not None or embedding_format != "plain":
        raise ValueError("provider, model and URL are only accepted for semantic evaluation")

    queries = list(cases.get("queries", []))
    if split != "all":
        partition = cases.get("partition")
        if partition == split:
            pass
        else:
            queries = [q for q in queries if q.get("partition") == split]
            if not queries:
                raise ValueError(f"No queries found for partition {split}")

    with tempfile.TemporaryDirectory(prefix="knowly-retrieval-eval-") as directory:
        env = {
            "KNOWLY_DB": str(Path(directory) / "eval.db"),
            "KNOWLY_NODE_ROLE": "device",
            "KNOWLY_MODE": "local",
            "KNOWLY_AUTH_MODE": "local",
            "KNOWLY_EMBED_PROVIDER": "auto",
        }
        if path == "semantic":
            env["KNOWLY_EMBED_PROVIDER"] = provider
            env["KNOWLY_EMBED_FORMAT"] = embedding_format
            if min_similarity is not None:
                env.update(
                    KNOWLY_SEMANTIC_MIN_SIMILARITY=str(min_similarity),
                    KNOWLY_SEMANTIC_THRESHOLD_MODEL=(
                        ("e5-v1:" if embedding_format == "e5" else "") + provider + ":" + model
                    ),
                )
            if provider == "ollama":
                env.update(OLLAMA_EMBED_MODEL=model, OLLAMA_URL=url)
            else:
                env.update(LLAMACPP_EMBED_MODEL=model, LLAMACPP_EMBED_URL=url)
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
            if path == "semantic":
                for document in cases["documents"]:
                    if document["allowed"]:
                        for index in range(len(document["chunks"])):
                            indexed = await index_chunk(user, document["id"] + ":" + str(index))
                            if indexed.get("status") == "discarded":
                                raise RuntimeError("An evaluation source was not indexed")
            results = []
            for case in queries:
                if path == "agent":
                    from app.agent import search_context
                    from app.provenance import Reader

                    with db(read_only=True) as c:
                        items, truncated = search_context(c, user, case["text"], Reader(c, user))
                    result = {"items": items[:limit], "scan_truncated": truncated}
                else:
                    result = await retrieve(user, case["text"], limit=limit)
                    if path == "semantic" and result["method"] != "local_cosine":
                        raise RuntimeError(
                            "Semantic evaluation unavailable; lexical fallback is not a semantic result"
                        )
                found = [item["id"] for item in result["items"]]
                found_documents = [item["document_id"] for item in result["items"]]
                relevant = set(case.get("relevant", []))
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
                        "query_vector_unusable": result.get("query_vector_unusable", False),
                        "no_usable_vectors": result.get("no_usable_vectors", False),
                    }
                )
            positive = [row for row in results if row["recall"] is not None]
            denied = {doc["id"] for doc in cases["documents"] if not doc["allowed"]}
            independent_review_claimed = cases.get("independent_review") is True
            report = {
                "method": "production "
                + path
                + " retrieval; "
                + (
                    "review claimed, independence unverified"
                    if independent_review_claimed
                    else "synthetic fixture"
                )
                + "; "
                + ("local model only" if path == "semantic" else "no external calls"),
                "independent_evaluation": False,
                "independent_review_claimed": independent_review_claimed,
                "independence_verified": False,
                "synthetic_fixture": None if independent_review_claimed else True,
                "split": split,
                "provider": provider if path == "semantic" else None,
                "model": model if path == "semantic" else None,
                "embedding_format": embedding_format if path == "semantic" else None,
                "min_similarity": min_similarity,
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
                "zero_query_vectors": sum(r["query_vector_unusable"] for r in results),
                "denied_document_leaks": sum(
                    len(set(r["retrieved_documents"]) & denied) for r in results
                ),
                "results": results,
            }
            if min_similarity is not None:
                report["threshold_calibrated"] = False
                report["threshold_partition"] = cases.get("partition", split)
                report["threshold_warning"] = (
                    "This single run CANNOT be treated as calibrated for production. "
                    "The input's independence claim is unverified; tuning, held-out validation "
                    "and a documented decision are required."
                )
            return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", default="evals/retrieval_cases.json")
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--path", choices=("knowledge", "agent", "semantic"), default="knowledge")
    parser.add_argument("--provider", choices=("ollama", "llamacpp"))
    parser.add_argument("--model")
    parser.add_argument("--url", help="Loopback URL of the local embedding server")
    parser.add_argument("--min-similarity", type=float, help="Experimental cosine threshold")
    parser.add_argument("--embedding-format", choices=("plain", "e5"), default="plain")
    parser.add_argument(
        "--split", choices=("all", "tuning", "held_out"), default="all", help="Dataset partition"
    )
    parser.add_argument("--output", help="Optional path to save JSON report")
    args = parser.parse_args()
    report = asyncio.run(
        evaluate(
            json.loads(Path(args.cases).read_text(encoding="utf-8")),
            args.limit,
            args.path,
            provider=args.provider,
            model=args.model,
            url=args.url,
            min_similarity=args.min_similarity,
            embedding_format=args.embedding_format,
            split=args.split,
        )
    )
    formatted = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(formatted + "\n", encoding="utf-8")
        print(f"Report saved to {args.output}")
    else:
        print(formatted)


if __name__ == "__main__":
    main()
