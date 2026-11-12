import unittest

from pydantic import ValidationError

from app.personal_rules import PersonalRules as PersonalRuleSet
from app.personal_rules import Rules, matches


class PersonalRules(unittest.TestCase):
    def test_unmatched_opt_in_is_personal_only_and_defaults_off(self):
        item = {"chat_id": "1", "topic": "study", "include": ["math"]}
        self.assertFalse(
            PersonalRuleSet.model_validate({"rules": [item]}).rules[0].review_unmatched
        )
        self.assertEqual(
            PersonalRuleSet.model_validate({"rules": [item]}).rules[0].max_age_hours, 24
        )
        for invalid in (0, 169, True, "24"):
            with self.assertRaises(ValidationError):
                PersonalRuleSet.model_validate({"rules": [{**item, "max_age_hours": invalid}]})
        self.assertTrue(
            PersonalRuleSet.model_validate({"rules": [{**item, "review_unmatched": True}]})
            .rules[0]
            .review_unmatched
        )
        with self.assertRaises(ValidationError):
            Rules.model_validate({"rules": [{**item, "review_unmatched": True}]})

    def test_match_all_must_be_explicit(self):
        with self.assertRaises(ValidationError):
            Rules.model_validate({"rules": [{"chat_id": "1", "topic": "study"}]})
        with self.assertRaises(ValidationError):
            Rules.model_validate(
                {
                    "rules": [
                        {"chat_id": "1", "topic": "study", "match_all": True, "include": ["math"]}
                    ]
                }
            )

    def test_exclusions_cover_full_message_and_inclusions_must_be_visible(self):
        rule = (
            Rules.model_validate(
                {
                    "rules": [
                        {
                            "chat_id": "1",
                            "topic": "study",
                            "include": ["math"],
                            "exclude": ["private"],
                        }
                    ]
                }
            )
            .rules[0]
            .model_dump()
        )
        self.assertTrue(matches(rule, "MATH homework", False))
        self.assertFalse(matches(rule, "math " + "x" * 2000 + " private", False))
        self.assertFalse(matches(rule, "x" * 2000 + "math", False))
        self.assertFalse(matches(rule, "math " + "x" * 10001, False))
        self.assertFalse(matches(rule, "math", None))
