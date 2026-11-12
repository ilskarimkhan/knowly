import json
import unittest
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from pydantic import ValidationError

from app.personal_consent_readiness import (
    Scope,
    Snapshot,
    Statement,
    assess,
    content_binding,
    participants_binding,
)


class PersonalConsentReadiness(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 11, 9, 0, tzinfo=timezone.utc)
        self.account, self.source = uuid4(), uuid4()
        self.secret = b"k" * 32
        self.text = "Задание: решить упражнения 1–5"
        self.binding = self.bind(self.text)
        self.scope = Scope(
            platform="telegram_personal",
            account_id=self.account,
            source_id=self.source,
            chat_ref="chat_1",
            message_ref="msg_1",
            content_binding=self.binding,
            participant_set_binding=participants_binding(
                self.secret,
                account_id=self.account,
                source_id=self.source,
                chat_ref="chat_1",
                participants={"actor_a", "actor_b"},
            ),
            policy_revision=3,
            purpose="extraction",
            recipient="groq",
        )
        self.snapshot = Snapshot(
            scope=self.scope, participants={"actor_a", "actor_b"}, participant_list_complete=True
        )

    def bind(self, text, **changes):
        data = {
            "account_id": self.account,
            "source_id": self.source,
            "chat_ref": "chat_1",
            "message_ref": "msg_1",
            "text": text,
        }
        return content_binding(self.secret, **(data | changes))

    def statement(self, actor, **changes):
        data = {
            "participant_ref": actor,
            "scope": self.scope,
            "issued_at": self.now - timedelta(minutes=1),
            "expires_at": self.now + timedelta(hours=1),
        }
        return Statement(**(data | changes))

    def report(self, statements, snapshot=None, now=None):
        return assess(
            snapshot or self.snapshot, statements, now=now or self.now, binding_key=self.secret
        )

    def test_complete_claims_still_cannot_authorize(self):
        report = self.report([self.statement("actor_a"), self.statement("actor_b")])
        self.assertEqual(report.status, "blocked")
        self.assertEqual(report.missing_participants, 0)
        self.assertIn("live_integration_disabled", report.blockers)
        self.assertIn("participant_identity_unverified", report.blockers)
        self.assertIn("platform_authorization_unverified", report.blockers)
        self.assertNotIn("actor_a", report.model_dump_json())
        self.assertNotIn(self.text, report.model_dump_json())

    def test_missing_expired_revoked_and_duplicate_cannot_be_treated_as_consent(self):
        good = self.statement("actor_a")
        for other in (
            [],
            [self.statement("actor_b", revoked=True)],
            [
                self.statement(
                    "actor_b", issued_at=self.now - timedelta(hours=2), expires_at=self.now
                )
            ],
            [self.statement("actor_b"), self.statement("actor_b")],
        ):
            report = self.report([good] + other)
            self.assertEqual(report.missing_participants, 1)
            self.assertIn("participant_statement_missing_or_invalid", report.blockers)
            self.assertEqual(report.status, "blocked")

    def test_revocation_and_expiry_are_rechecked_on_every_assessment(self):
        first = self.statement("actor_a")
        second = self.statement("actor_b")
        self.assertEqual(self.report([first, second]).missing_participants, 0)
        revoked = self.statement("actor_b", revoked=True)
        self.assertEqual(self.report([first, revoked]).missing_participants, 1)
        self.assertEqual(
            self.report([first, second], now=self.now + timedelta(hours=1)).missing_participants, 2
        )
        future = self.statement(
            "actor_b",
            issued_at=self.now + timedelta(minutes=1),
            expires_at=self.now + timedelta(hours=1),
        )
        self.assertEqual(self.report([first, future]).missing_participants, 1)

    def test_timezone_offsets_compare_the_same_instant(self):
        zone = timezone(timedelta(hours=5))
        first = self.statement(
            "actor_a",
            issued_at=(self.now - timedelta(minutes=1)).astimezone(zone),
            expires_at=(self.now + timedelta(hours=1)).astimezone(zone),
        )
        second = self.statement("actor_b")
        self.assertEqual(
            self.report([first, second], now=self.now.astimezone(zone)).missing_participants, 0
        )
        self.assertEqual(first.issued_at.utcoffset(), timedelta(0))

    def test_content_chat_provider_purpose_account_and_revision_are_bound(self):
        variants = [
            {"content_binding": self.bind(self.text + "!")},
            {"chat_ref": "chat_2"},
            {"message_ref": "msg_2"},
            {"account_id": uuid4()},
            {"source_id": uuid4()},
            {"policy_revision": 4},
            {"purpose": "chat"},
            {"recipient": "gemini"},
        ]
        for change in variants:
            with self.subTest(change=change):
                altered = Scope.model_validate(self.scope.model_dump() | change)
                report = self.report(
                    [self.statement("actor_a"), self.statement("actor_b", scope=altered)]
                )
                self.assertEqual(report.missing_participants, 1)
                self.assertEqual(report.status, "blocked")

    def test_unverified_or_changed_membership_never_becomes_authorization(self):
        statements = [self.statement("actor_a"), self.statement("actor_b")]
        incomplete = Snapshot(
            scope=self.scope, participants={"actor_a", "actor_b"}, participant_list_complete=False
        )
        self.assertIn("participant_list_incomplete", self.report(statements, incomplete).blockers)
        changed = Snapshot(
            scope=self.scope,
            participants={"actor_a", "actor_b", "actor_c"},
            participant_list_complete=True,
        )
        self.assertEqual(self.report(statements, changed).missing_participants, 1)
        self.assertIn("participant_set_changed", self.report(statements, changed).blockers)
        rebound = Scope.model_validate(
            self.scope.model_dump()
            | {
                "participant_set_binding": participants_binding(
                    self.secret,
                    account_id=self.account,
                    source_id=self.source,
                    chat_ref="chat_1",
                    participants=changed.participants,
                )
            }
        )
        fresh = Snapshot(
            scope=rebound, participants=changed.participants, participant_list_complete=True
        )
        self.assertEqual(self.report(statements, fresh).missing_participants, 3)
        empty = Snapshot(scope=self.scope, participants=set(), participant_list_complete=True)
        self.assertIn("participant_list_incomplete", self.report([], empty).blockers)
        self.assertIn("unexpected_participant_statement", self.report(statements, empty).blockers)

    def test_validation_and_opaque_content_binding(self):
        self.assertNotEqual(self.binding, self.bind(self.text, chat_ref="chat_2"))
        self.assertNotEqual(self.binding, self.bind(self.text, account_id=uuid4()))
        self.assertNotEqual(self.binding, self.bind(self.text, message_ref="msg_2"))
        participant_args = {
            "account_id": self.account,
            "source_id": self.source,
            "chat_ref": "chat_1",
        }
        self.assertEqual(
            participants_binding(
                self.secret, **participant_args, participants=["actor_b", "actor_a"]
            ),
            participants_binding(
                self.secret, **participant_args, participants=["actor_a", "actor_b"]
            ),
        )
        with self.assertRaises(ValueError):
            participants_binding(
                self.secret, **participant_args, participants=["actor_a", "actor_a"]
            )
        self.assertNotIn(self.text, json.dumps(self.binding))
        with self.assertRaises(ValueError):
            content_binding(
                b"short",
                account_id=self.account,
                source_id=self.source,
                chat_ref="chat_1",
                message_ref="msg_1",
                text=self.text,
            )
        with self.assertRaises(ValidationError):
            self.statement("actor_a", expires_at=self.now + timedelta(days=2))
        with self.assertRaises(ValidationError):
            self.statement("actor_a", issued_at=self.now.replace(tzinfo=None))
        with self.assertRaises(ValidationError):
            Scope.model_validate(self.scope.model_dump() | {"recipient": "unknown_provider"})
        with self.assertRaises(ValueError):
            assess(self.snapshot, [], now=self.now.replace(tzinfo=None), binding_key=self.secret)


if __name__ == "__main__":
    unittest.main()
