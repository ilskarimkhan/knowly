"""Evaluation uses synthetic data and the production retrieval implementation."""

import json
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from tools.evaluate_retrieval import evaluate


class RetrievalEvaluation(unittest.IsolatedAsyncioTestCase):
    def test_hard_negative_labels_are_bounded_and_new(self):
        hard = json.loads(Path("evals/retrieval_hard_negative_synthetic.json").read_text())
        earlier = [
            json.loads(Path(path).read_text())
            for path in (
                "evals/retrieval_multilingual_cases.json",
                "evals/retrieval_holdout_synthetic.json",
            )
        ]
        self.assertEqual(hard["partition"], "held_out")
        self.assertFalse(hard["independent_review"])
        prior_queries = {q["text"] for data in earlier for q in data["queries"]}
        self.assertFalse(prior_queries & {q["text"] for q in hard["queries"]})
        allowed = {
            f"{d['id']}:{i}"
            for d in hard["documents"]
            if d["allowed"]
            for i, _ in enumerate(d["chunks"])
        }
        self.assertEqual(len({q["id"] for q in hard["queries"]}), len(hard["queries"]))
        self.assertEqual(sum(not q["relevant"] for q in hard["queries"]), 8)
        for query in hard["queries"]:
            self.assertTrue(set(query["relevant"]).issubset(allowed))

    def test_synthetic_holdout_is_disjoint_and_labels_are_valid(self):
        tuning = json.loads(Path("evals/retrieval_multilingual_cases.json").read_text())
        holdout = json.loads(Path("evals/retrieval_holdout_synthetic.json").read_text())
        self.assertEqual(holdout["partition"], "held_out")
        self.assertFalse(holdout["independent_review"])
        self.assertFalse(
            {q["text"] for q in tuning["queries"]} & {q["text"] for q in holdout["queries"]}
        )
        self.assertFalse(
            {text for d in tuning["documents"] for text in d["chunks"]}
            & {text for d in holdout["documents"] for text in d["chunks"]}
        )
        allowed = {
            f"{d['id']}:{i}"
            for d in holdout["documents"]
            if d["allowed"]
            for i, _ in enumerate(d["chunks"])
        }
        self.assertEqual(len({q["id"] for q in holdout["queries"]}), len(holdout["queries"]))
        self.assertEqual(sum(not q["relevant"] for q in holdout["queries"]), 3)
        for query in holdout["queries"]:
            self.assertTrue(set(query["relevant"]).issubset(allowed))

    async def test_e5_evaluation_passes_document_and_query_prefixes(self):
        cases = json.loads(Path("evals/retrieval_multilingual_cases.json").read_text())
        sent = []

        async def local_response(provider, path, body, transport=None):
            sent.append(body["input"])
            return {"embeddings": [[1, 0]]}

        with patch("app.local_ai.call", side_effect=local_response):
            report = await evaluate(
                cases,
                path="semantic",
                provider="ollama",
                model="e5-test",
                url="http://127.0.0.1:11434",
                embedding_format="e5",
                min_similarity=0.5,
            )
        indexed = sum(
            len(document["chunks"]) for document in cases["documents"] if document["allowed"]
        )
        self.assertTrue(all(text.startswith("passage: ") for text in sent[:indexed]))
        self.assertTrue(all(text.startswith("query: ") for text in sent[indexed:]))
        self.assertEqual(len(sent[indexed:]), len(cases["queries"]))
        self.assertEqual(report["embedding_format"], "e5")
        self.assertEqual(report["denied_document_leaks"], 0)

    async def test_threshold_is_opt_in_and_validated(self):
        cases = json.loads(Path("evals/retrieval_cases.json").read_text())
        with self.assertRaises(ValueError):
            await evaluate(cases, min_similarity=0.5)
        for value in (float("nan"), 2):
            with self.assertRaises(ValueError):
                await evaluate(
                    cases,
                    path="semantic",
                    provider="ollama",
                    model="test",
                    url="http://127.0.0.1:11434",
                    min_similarity=value,
                )

        async def local_response(provider, path, body, transport=None):
            return {"embeddings": [[1, 0]]}

        with patch("app.local_ai.call", side_effect=local_response):
            report = await evaluate(
                cases,
                path="semantic",
                provider="ollama",
                model="test",
                url="http://127.0.0.1:11434",
                min_similarity=0.5,
            )
        self.assertEqual(report["min_similarity"], 0.5)
        self.assertEqual(report["denied_document_leaks"], 0)

    async def test_local_semantic_path_uses_real_index_and_retrieval_without_cloud(self):
        cases = json.loads(Path("evals/retrieval_cases.json").read_text())
        sent = []

        async def local_response(provider, path, body, transport=None):
            sent.append(body["input"])
            return {"embeddings": [[1, 0] if "Newton" in body["input"] else [0, 1]]}

        with patch("app.local_ai.call", side_effect=local_response):
            report = await evaluate(
                cases,
                path="semantic",
                provider="ollama",
                model="test-local",
                url="http://127.0.0.1:11434",
            )
        self.assertEqual(report["provider"], "ollama")
        self.assertEqual(report["model"], "test-local")
        self.assertEqual(report["denied_document_leaks"], 0)
        self.assertFalse(any("confidential marker" in value for value in sent[:7]))
        self.assertIn("local model only", report["method"])

    async def test_semantic_evaluation_rejects_remote_url_and_lexical_fallback(self):
        cases = json.loads(Path("evals/retrieval_cases.json").read_text())
        with self.assertRaises(HTTPException):
            await evaluate(
                cases, path="semantic", provider="ollama", model="test", url="https://example.com"
            )
        with (
            patch("app.knowledge.index_chunk", AsyncMock(return_value={})),
            patch(
                "app.knowledge.retrieve",
                AsyncMock(return_value={"method": "lexical", "items": [], "scan_truncated": False}),
            ),
            self.assertRaisesRegex(RuntimeError, "lexical fallback"),
        ):
            await evaluate(
                cases,
                path="semantic",
                provider="ollama",
                model="test",
                url="http://127.0.0.1:11434",
            )

    async def test_labeled_retrieval_and_denied_sources(self):
        cases = json.loads(Path("evals/retrieval_cases.json").read_text())
        report = await evaluate(cases)
        self.assertEqual(report["queries"], len(cases["queries"]))
        self.assertEqual(report["denied_document_leaks"], 0)
        records = {row["id"]: row for row in report["results"]}
        self.assertEqual(records["ru_math"]["retrieved"][0], "algebra:0")
        self.assertEqual(records["denied_only"]["retrieved"], [])
        self.assertEqual(records["en_paraphrase"]["recall"], 0)
        self.assertLess(report["mean_recall"], 1)

    async def test_agent_search_path_runs_with_denied_sources(self):
        cases = json.loads(Path("evals/retrieval_cases.json").read_text())
        report = await evaluate(cases, path="agent")
        self.assertIn("agent", report["method"])
        self.assertEqual(report["denied_document_leaks"], 0)
        self.assertEqual(
            next(row for row in report["results"] if row["id"] == "denied_only")["retrieved"], []
        )

    async def test_independent_evaluation_status_and_split(self):
        cases = json.loads(Path("evals/retrieval_cases.json").read_text())
        synthetic_report = await evaluate(cases)
        self.assertFalse(synthetic_report["independent_evaluation"])
        self.assertTrue(synthetic_report["synthetic_fixture"])

        async def local_response(provider, path, body, transport=None):
            return {"embeddings": [[1, 0]]}

        with patch("app.local_ai.call", side_effect=local_response):
            synth_thresh = await evaluate(
                cases,
                path="semantic",
                provider="ollama",
                model="test",
                url="http://127.0.0.1:11434",
                min_similarity=0.5,
            )
        self.assertFalse(synth_thresh["threshold_calibrated"])
        self.assertIn("CANNOT be treated as calibrated", synth_thresh["threshold_warning"])

        # With independent_review flag
        indep_cases = dict(cases)
        indep_cases["independent_review"] = True
        indep_cases["partition"] = "held_out"
        with patch("app.local_ai.call", side_effect=local_response):
            indep_thresh = await evaluate(
                indep_cases,
                path="semantic",
                provider="ollama",
                model="test",
                url="http://127.0.0.1:11434",
                min_similarity=0.5,
                split="held_out",
            )
        self.assertFalse(indep_thresh["independent_evaluation"])
        self.assertTrue(indep_thresh["independent_review_claimed"])
        self.assertFalse(indep_thresh["independence_verified"])
        self.assertIsNone(indep_thresh["synthetic_fixture"])
        self.assertFalse(indep_thresh["threshold_calibrated"])
        self.assertEqual(indep_thresh["threshold_partition"], "held_out")
