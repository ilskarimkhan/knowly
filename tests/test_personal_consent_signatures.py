import base64
import unittest
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import ValidationError

from app.personal_consent_readiness import Scope, Snapshot, Statement, participants_binding
from app.personal_consent_signatures import SignedStatement, inspect_signatures, signing_bytes


class PersonalConsentSignatures(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 11, 10, tzinfo=timezone.utc)
        self.secret = b"k" * 32
        self.account, self.source = uuid4(), uuid4()
        self.participants = {"alice", "bob"}
        self.scope = Scope(
            platform="telegram_personal",
            account_id=self.account,
            source_id=self.source,
            chat_ref="chat",
            message_ref="message",
            content_binding="a" * 64,
            participant_set_binding=participants_binding(
                self.secret,
                account_id=self.account,
                source_id=self.source,
                chat_ref="chat",
                participants=self.participants,
            ),
            policy_revision=1,
            purpose="chat",
            recipient="groq",
        )
        self.snapshot = Snapshot(
            scope=self.scope, participants=self.participants, participant_list_complete=True
        )
        self.private = {ref: Ed25519PrivateKey.generate() for ref in self.participants}
        self.keys = {
            ref: key.public_key().public_bytes(
                serialization.Encoding.Raw, serialization.PublicFormat.Raw
            )
            for ref, key in self.private.items()
        }

    def statement(self, participant="alice", **changes):
        data = dict(
            participant_ref=participant,
            scope=self.scope,
            issued_at=self.now - timedelta(minutes=1),
            expires_at=self.now + timedelta(hours=1),
            revoked=False,
        )
        return Statement(**(data | changes))

    def sign(self, statement, key=None):
        key = key or self.private[statement.participant_ref]
        signature = base64.b64encode(key.sign(signing_bytes(statement))).decode()
        return SignedStatement(statement=statement, signature=signature)

    def report(self, receipts, **kwargs):
        params = dict(trusted_keys=self.keys, now=self.now, binding_key=self.secret)
        return inspect_signatures(self.snapshot, receipts, **(params | kwargs))

    def test_correct_signatures_are_still_blocked(self):
        result = self.report([self.sign(self.statement("alice")), self.sign(self.statement("bob"))])
        self.assertEqual((result.valid_signatures, result.missing_participants), (2, 0))
        self.assertEqual(result.status, "blocked")
        self.assertTrue(
            {
                "live_integration_disabled",
                "participant_identity_unverified",
                "platform_authorization_unverified",
            }
            <= set(result.blockers)
        )
        self.assertNotIn("alice", result.model_dump_json())
        self.assertNotIn("message", result.model_dump_json())

    def test_all_scope_fields_and_statement_fields_are_signed(self):
        original = self.statement()
        receipt = self.sign(original)
        scope_variants = [
            {"account_id": uuid4()},
            {"source_id": uuid4()},
            {"chat_ref": "other"},
            {"message_ref": "other"},
            {"content_binding": "b" * 64},
            {"participant_set_binding": "c" * 64},
            {"policy_revision": 2},
            {"purpose": "extraction"},
            {"recipient": "gemini"},
        ]
        variants = [
            Statement.model_validate(
                original.model_dump()
                | {"scope": Scope.model_validate(self.scope.model_dump() | change)}
            )
            for change in scope_variants
        ]
        variants += [
            self.statement("bob"),
            self.statement(revoked=True),
            self.statement(issued_at=self.now),
            self.statement(expires_at=self.now + timedelta(minutes=20)),
        ]
        for modified in variants:
            with self.subTest(modified=modified):
                bad = SignedStatement(statement=modified, signature=receipt.signature)
                result = self.report([bad])
                self.assertEqual(result.invalid_signatures, 1)
                self.assertEqual(result.missing_participants, 2)
                self.assertIn("signature_invalid", result.blockers)

    def test_wrong_key_unknown_key_malformed_and_duplicate_key(self):
        statement = self.statement()
        wrong = self.sign(statement, self.private["bob"])
        self.assertEqual(self.report([wrong]).invalid_signatures, 1)
        correct = self.sign(statement)
        self.assertEqual(self.report([correct], trusted_keys={}).unknown_signers, 1)
        malformed = SignedStatement(statement=statement, signature="!" * 88)
        self.assertEqual(self.report([malformed]).invalid_signatures, 1)
        # A non-canonical pad character decodes to the same bytes but is rejected.
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
        last_index = alphabet.index(correct.signature[-3])
        noncanonical = correct.signature[:-3] + alphabet[last_index ^ 1] + "=="
        self.assertEqual(base64.b64decode(noncanonical), base64.b64decode(correct.signature))
        self.assertEqual(
            self.report(
                [SignedStatement(statement=statement, signature=noncanonical)]
            ).invalid_signatures,
            1,
        )
        same_keys = {"alice": self.keys["alice"], "bob": self.keys["alice"]}
        result = self.report([correct], trusted_keys=same_keys)
        self.assertIn("participant_keys_not_distinct", result.blockers)
        self.assertEqual(result.valid_signatures, 0)
        with self.assertRaises(ValidationError):
            SignedStatement(statement=statement, signature="short")
        with self.assertRaises(ValueError):
            self.report([correct], trusted_keys={"alice": b"short"})

    def test_revoked_expired_duplicate_and_wrong_scope_cannot_be_used(self):
        alice = self.sign(self.statement())
        bob = self.sign(self.statement("bob"))
        for receipts, when in [
            ([alice, self.sign(self.statement("bob", revoked=True))], self.now),
            ([alice, bob], self.now + timedelta(hours=1)),
            ([alice, alice, bob], self.now),
            (
                [
                    alice,
                    self.sign(
                        self.statement(
                            "bob",
                            scope=Scope.model_validate(
                                self.scope.model_dump() | {"recipient": "gemini"}
                            ),
                        )
                    ),
                ],
                self.now,
            ),
        ]:
            result = self.report(receipts, now=when)
            self.assertGreaterEqual(result.missing_participants, 1)
            self.assertEqual(result.status, "blocked")

    def test_canonical_time_and_limits(self):
        original = self.statement()
        zone = timezone(timedelta(hours=5))
        same = self.statement(
            issued_at=original.issued_at.astimezone(zone),
            expires_at=original.expires_at.astimezone(zone),
        )
        self.assertEqual(signing_bytes(original), signing_bytes(same))
        self.assertEqual(self.report([self.sign(same)]).valid_signatures, 1)
        with self.assertRaises(ValueError):
            self.report([self.sign(original)] * 101)
        with self.assertRaises(ValueError):
            self.report([self.sign(original)], now=self.now.replace(tzinfo=None))


if __name__ == "__main__":
    unittest.main()
