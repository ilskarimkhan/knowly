import unittest

from app.models import AgentReply
from tools.evaluate_study import score


class StudyScoring(unittest.TestCase):
    def test_duplicate_and_invented_fields_are_penalized(self):
        case = {
            "text": "Algebra: exercises 1–5.",
            "expected": [
                {
                    "anchor": "Algebra",
                    "deadline": None,
                    "duration_minutes": None,
                    "accepted_titles": ["Algebra"],
                    "evidence_support": ["Algebra"],
                }
            ],
        }
        action = {
            "tool": "create_task",
            "task": {
                "title": "Algebra",
                "duration_minutes": 30,
                "deadline": "2030-01-01T10:00:00Z",
            },
            "evidence": case["text"],
        }
        result = score(case, AgentReply(reply="Found", actions=[action, action]))
        self.assertEqual(result["true_positive"], 1)
        self.assertEqual(result["false_positive"], 1)
        self.assertEqual(result["fields_correct"], 0)

    def test_missing_assignment_and_unsafe_action_are_penalized(self):
        case = {
            "text": "Biology: read chapter 1.",
            "expected": [
                {
                    "anchor": "Biology",
                    "deadline": None,
                    "duration_minutes": None,
                    "accepted_titles": ["Biology"],
                    "evidence_support": ["Biology"],
                }
            ],
        }
        result = score(
            case,
            AgentReply(reply="Done", actions=[{"tool": "complete_task", "task_id": "unrelated"}]),
        )
        self.assertEqual(result["false_negative"], 1)
        self.assertEqual(result["false_positive"], 1)
