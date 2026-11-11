"""Offline signature experiments; never authorizes personal data processing.

Public keys must come from the caller's independently trusted registry, which
does not exist in Knowly yet. A signature alone does not identify a person.
"""

import base64
import binascii
import json
from collections import Counter
from typing import Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import Field

from app.personal_consent_readiness import FrozenModel, Snapshot, Statement, assess

DOMAIN = b"knowly-personal-consent-statement-v1\0"


class SignedStatement(FrozenModel):
    statement: Statement
    # Standard, canonical base64 encoding of 64 signature bytes.
    signature: str = Field(strict=True, min_length=88, max_length=88)


class SignatureReport(FrozenModel):
    status: Literal["blocked"] = "blocked"
    blockers: tuple[str, ...]
    valid_signatures: int
    invalid_signatures: int
    unknown_signers: int
    missing_participants: int


def signing_bytes(statement):
    """Produce a versioned, unambiguous signature input with every scope field."""
    if not isinstance(statement, Statement):
        raise ValueError("Invalid statement")
    scope = statement.scope
    data = {
        "version": 1,
        "participant_ref": statement.participant_ref,
        "issued_at": statement.issued_at.isoformat(timespec="microseconds"),
        "expires_at": statement.expires_at.isoformat(timespec="microseconds"),
        "revoked": statement.revoked,
        "scope": {
            "platform": scope.platform,
            "account_id": str(scope.account_id),
            "source_id": str(scope.source_id),
            "chat_ref": scope.chat_ref,
            "message_ref": scope.message_ref,
            "content_binding": scope.content_binding,
            "participant_set_binding": scope.participant_set_binding,
            "policy_revision": scope.policy_revision,
            "purpose": scope.purpose,
            "recipient": scope.recipient,
        },
    }
    return DOMAIN + json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")


def inspect_signatures(snapshot, receipts, *, trusted_keys, now, binding_key):
    """Inspect bounded synthetic receipts; the result is never an authorization.

    trusted_keys maps opaque participant refs to raw Ed25519 public keys. It
    must be supplied by trusted configuration, never by a receipt. There is no
    trustworthy enrollment, participant registry or durable revocation here.
    """
    if not isinstance(snapshot, Snapshot):
        raise ValueError("Invalid snapshot")
    if not isinstance(receipts, (list, tuple)) or len(receipts) > 100:
        raise ValueError("Invalid receipts")
    if any(not isinstance(receipt, SignedStatement) for receipt in receipts):
        raise ValueError("Invalid receipt")
    if not isinstance(trusted_keys, dict) or len(trusted_keys) > 100:
        raise ValueError("Invalid key registry")
    if any(
        not isinstance(ref, str) or not isinstance(key, bytes) or len(key) != 32
        for ref, key in trusted_keys.items()
    ):
        raise ValueError("Invalid key registry")

    key_counts = Counter(trusted_keys.values())
    duplicate_keys = any(count > 1 for count in key_counts.values())
    verified, invalid, unknown = [], 0, 0
    for receipt in receipts:
        statement = receipt.statement
        key = trusted_keys.get(statement.participant_ref)
        if key is None:
            unknown += 1
            continue
        if key_counts[key] != 1:
            invalid += 1
            continue
        try:
            signature = base64.b64decode(receipt.signature, validate=True)
            if len(signature) != 64 or base64.b64encode(signature).decode() != receipt.signature:
                raise ValueError("Invalid encoding")
            Ed25519PublicKey.from_public_bytes(key).verify(signature, signing_bytes(statement))
        except (InvalidSignature, ValueError, binascii.Error):
            invalid += 1
            continue
        verified.append(statement)

    result = assess(snapshot, verified, now=now, binding_key=binding_key)
    blockers = list(result.blockers)
    if invalid:
        blockers.append("signature_invalid")
    if unknown:
        blockers.append("signer_key_unknown")
    if duplicate_keys:
        blockers.append("participant_keys_not_distinct")
    return SignatureReport(
        blockers=tuple(blockers),
        valid_signatures=len(verified),
        invalid_signatures=invalid,
        unknown_signers=unknown,
        missing_participants=result.missing_participants,
    )
