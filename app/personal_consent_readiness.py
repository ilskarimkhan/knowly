"""Offline consistency checks for a future personal-message consent flow.

This module authenticates no evidence and MUST NOT authorize an AI request.
There is no route, persistence, connector or provider integration.
"""

import hashlib
import hmac
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

Opaque = Annotated[
    str, StringConstraints(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
]
Binding = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Scope(FrozenModel):
    platform: Literal["telegram_personal"]
    account_id: UUID
    source_id: UUID
    chat_ref: Opaque
    message_ref: Opaque
    content_binding: Binding
    participant_set_binding: Binding
    policy_revision: int = Field(strict=True, ge=0)
    purpose: Literal["chat", "extraction"]
    recipient: Literal["groq", "gemini", "ollama", "llamacpp"]


def content_binding(key, *, account_id, source_id, chat_ref, message_ref, text):
    """Bind exact UTF-8 text and its location with a caller-held secret key."""
    if not isinstance(key, bytes) or len(key) < 32 or not isinstance(text, str):
        raise ValueError("A secret key and text are required")
    if len(text) > 80000 or len(text.encode("utf-8")) > 80000:
        raise ValueError("Text is too large")
    for value in (chat_ref, message_ref):
        if not isinstance(value, str) or not value or len(value) > 128:
            raise ValueError("Invalid source reference")
    payload = json.dumps(
        [str(UUID(str(account_id))), str(UUID(str(source_id))), chat_ref, message_ref, text],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hmac.new(key, b"knowly-personal-message-v1\0" + payload, hashlib.sha256).hexdigest()


def participants_binding(key, *, account_id, source_id, chat_ref, participants):
    """Bind a bounded, canonical participant set to one account and chat."""
    if not isinstance(key, bytes) or len(key) < 32:
        raise ValueError("A secret key is required")
    if not isinstance(chat_ref, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", chat_ref):
        raise ValueError("Invalid chat reference")
    if not isinstance(participants, (list, tuple, set, frozenset)) or len(participants) > 100:
        raise ValueError("Invalid participant set")
    if any(
        not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value)
        for value in participants
    ):
        raise ValueError("Invalid participant reference")
    if len(set(participants)) != len(participants):
        raise ValueError("Duplicate participants")
    payload = json.dumps(
        [str(UUID(str(account_id))), str(UUID(str(source_id))), chat_ref, sorted(participants)],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hmac.new(key, b"knowly-personal-participants-v1\0" + payload, hashlib.sha256).hexdigest()


class Statement(FrozenModel):
    participant_ref: Opaque
    scope: Scope
    issued_at: datetime
    expires_at: datetime
    revoked: bool = Field(default=False, strict=True)

    @field_validator("issued_at", "expires_at")
    @classmethod
    def aware(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("A timezone is required")
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def bounded_lifetime(self):
        if self.expires_at <= self.issued_at or self.expires_at - self.issued_at > timedelta(
            hours=24
        ):
            raise ValueError("Statement lifetime must be positive and at most 24 hours")
        return self


class Snapshot(FrozenModel):
    scope: Scope
    participants: frozenset[Opaque] = Field(max_length=100)
    participant_list_complete: bool = Field(strict=True)


class Readiness(FrozenModel):
    status: Literal["blocked"] = "blocked"
    blockers: tuple[str, ...]
    missing_participants: int


def assess(snapshot, statements, *, now, binding_key):
    """Check consistency only; the result is always blocked and never an authorization.

    Every input is untrusted until a future identity, participant and platform
    verification system independently authenticates it. No such system exists here.
    """
    if not isinstance(snapshot, Snapshot) or not isinstance(now, datetime):
        raise ValueError("Invalid snapshot or clock")
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("A timezone is required")
    if not isinstance(statements, (list, tuple)) or len(statements) > 100:
        raise ValueError("Invalid statements")
    if any(not isinstance(item, Statement) for item in statements):
        raise ValueError("Invalid statement")
    now = now.astimezone(timezone.utc)
    expected_participants = participants_binding(
        binding_key,
        account_id=snapshot.scope.account_id,
        source_id=snapshot.scope.source_id,
        chat_ref=snapshot.scope.chat_ref,
        participants=snapshot.participants,
    )
    by_participant = {}
    for statement in statements:
        by_participant.setdefault(statement.participant_ref, []).append(statement)
    missing = 0
    for participant in snapshot.participants:
        records = by_participant.get(participant, [])
        # Conflicting, repeated or superseded records require independent resolution.
        if len(records) != 1:
            missing += 1
            continue
        record = records[0]
        if (
            record.revoked
            or record.scope != snapshot.scope
            or not record.issued_at <= now < record.expires_at
        ):
            missing += 1
    blockers = [
        "live_integration_disabled",
        "participant_identity_unverified",
        "platform_authorization_unverified",
    ]
    if not snapshot.participant_list_complete or not snapshot.participants:
        blockers.append("participant_list_incomplete")
    if not hmac.compare_digest(snapshot.scope.participant_set_binding, expected_participants):
        blockers.append("participant_set_changed")
    if missing:
        blockers.append("participant_statement_missing_or_invalid")
    if set(by_participant) - snapshot.participants:
        blockers.append("unexpected_participant_statement")
    return Readiness(blockers=tuple(blockers), missing_participants=missing)
