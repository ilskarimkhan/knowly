"""Evaluator avoids inflated accuracy; all fixtures and model calls are synthetic."""

import unittest
from unittest.mock import AsyncMock, patch

from app.extraction_prompts import AGENT_INSTRUCTION, agent_payload
from app.models import AgentReply
from tools.evaluate_study import collect, replay_orchestrator, report, score


class EvaluationParity(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.text = "Биология: прочитать главу 2; срок 2030-01-09 18:00, 30 минут."
        self.case = {
            "id": "biology",
            "text": self.text,
            "timezone": "Asia/Qyzylorda",
            "now": "2030-01-07T10:00:00+05:00",
            "expected": [
                {
                    "anchor": "Биология",
                    "accepted_titles": ["Биология: прочитать главу 2"],
                    "evidence_support": [
                        "Биология",
                        "прочитать главу 2",
                        "2030-01-09 18:00",
                        "30 минут",
                    ],
                    "deadline": "2030-01-09T13:00:00Z",
                    "duration_minutes": 30,
                }
            ],
        }

    def response(self, title="Биология: прочитать главу 2", evidence=None, duration=30):
        return AgentReply(
            reply="Проверьте",
            actions=[
                {
                    "tool": "create_task",
                    "task": {
                        "title": title,
                        "deadline": "2030-01-09T13:00:00Z",
                        "duration_minutes": duration,
                    },
                    "evidence": self.text if evidence is None else evidence,
                }
            ],
        )

    async def test_collect_uses_exact_shared_production_instruction_and_envelope(self):
        generate = AsyncMock(return_value=self.response())
        with patch("app.ai.ai.generate", generate):
            result = await collect([self.case], "synthetic-user", "groq")
        call = generate.await_args
        self.assertEqual(call.args[2], AgentReply)
        self.assertEqual(call.args[3], AGENT_INSTRUCTION)
        self.assertEqual(
            call.args[4],
            agent_payload(
                "Извлеки задания из документа",
                [],
                0,
                None,
                [],
                self.case["now"],
                self.case["timezone"],
                {"name": "fixture.txt", "text": self.text},
            ),
        )
        self.assertEqual(call.kwargs["purpose"], "extraction")
        self.assertEqual(
            result["biology"]["actions"][0]["task"]["title"], "Биология: прочитать главу 2"
        )

    def test_mismatched_title_with_correct_quote_is_not_a_true_positive(self):
        stats = score(self.case, self.response(title="Алгебра: решить уравнения"))
        self.assertEqual(
            (stats["true_positive"], stats["false_positive"], stats["false_negative"]), (0, 1, 1)
        )
        self.assertEqual(stats["titles_checked"], 1)
        self.assertEqual(stats["titles_correct"], 0)

    def test_quote_must_support_assignment_and_explicit_fields(self):
        stats = score(self.case, self.response(evidence="Биология: прочитать главу 2"))
        self.assertEqual(
            (stats["true_positive"], stats["false_positive"], stats["false_negative"]), (0, 1, 1)
        )
        self.assertEqual(stats["evidence_valid"], 1)
        self.assertEqual(stats["evidence_supported"], 0)

    def test_invalid_action_rejects_entire_production_response(self):
        reply = self.response().model_dump()
        reply["actions"].append({"tool": "complete_task", "task_id": "foreign"})
        stats = score(self.case, AgentReply.model_validate(reply))
        self.assertEqual(stats["pipeline_rejected"], 1)
        self.assertEqual(stats["true_positive"], 0)
        self.assertEqual(stats["false_negative"], 1)
        self.assertEqual(stats["false_positive"], 2)

    def test_missing_candidate_does_not_inflate_abstention(self):
        self.case["expected"][0]["deadline"] = None
        result = report([self.case], {"biology": {"reply": "No task", "actions": []}})
        self.assertEqual(result["ambiguous_abstention"], 0)
        self.assertEqual(result["recall"], 0)
        self.assertIn("only matched candidates", result["field_accuracy_scope"])

    def test_missing_labels_never_count_as_correct(self):
        self.case["expected"][0].pop("accepted_titles")
        self.assertEqual(score(self.case, self.response())["true_positive"], 0)

    def test_mocked_replay_runs_real_orchestrator_and_scores_delivered_actions(self):
        prediction = self.response().model_dump(mode="json")
        result = replay_orchestrator([self.case], {"biology": prediction})
        self.assertEqual(result["replay_status"]["biology"]["status"], "accepted")
        self.assertEqual(result["replay_status"]["biology"]["model_calls"], 1)
        self.assertEqual(result["counts"]["true_positive"], 1)
        self.assertIn("no model or external service", result["scope"])

    def test_replay_uses_real_evidence_guard_not_just_direct_prompt(self):
        prediction = self.response(evidence="not in source").model_dump(mode="json")
        result = replay_orchestrator([self.case], {"biology": prediction})
        status = result["replay_status"]["biology"]
        self.assertEqual(status["status"], "rejected")
        self.assertEqual(status["http_status"], 502)
        self.assertEqual(status["model_calls"], 1)
        self.assertEqual(result["counts"]["true_positive"], 0)
        self.assertEqual(result["counts"]["false_negative"], 1)
        self.assertEqual(result["raw_prediction_counts"]["pipeline_rejected"], 1)

    def test_cross_tenant_document_rejected_before_mock_model(self):
        result = replay_orchestrator(
            [self.case],
            {"biology": self.response().model_dump(mode="json")},
            cross_tenant_probe=True,
        )
        status = result["replay_status"]["biology"]
        self.assertEqual(status["status"], "rejected")
        self.assertEqual(status["http_status"], 403)
        self.assertEqual(status["model_calls"], 0)
        self.assertEqual(result["counts"]["false_negative"], 1)


if __name__ == "__main__":
    unittest.main()
