"""Evaluation uses synthetic data and the production retrieval implementation."""

import json
import unittest
from pathlib import Path

from tools.evaluate_retrieval import evaluate


class RetrievalEvaluation(unittest.IsolatedAsyncioTestCase):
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
