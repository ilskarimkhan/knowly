"""Versioned experimental owner consent; never activates message collection.

Each call must run under the owner's revision lock. It is an owner preference,
not proof of another participant's consent and not an AI processing grant.
"""

import time

from fastapi import HTTPException

from app.api_telegram_business import _binding
from app.db import changed
from app.telegram_business_binding import retire_business_messages
from app.telegram_business_inbox import context

POLICY_VERSION = 1


def state(c, user, source_id):
    binding = _binding(c, user, source_id)
    row = c.execute(
        "SELECT * FROM telegram_business_collection_consent WHERE user_id=? AND source_id=?",
        (user, source_id),
    ).fetchone()
    if not row:
        return {
            "status": "not_granted",
            "version": 0,
            "binding_version": binding["version"],
            "collection_enabled": False,
        }
    status = "revoked" if row["revoked"] else "recorded"
    if not row["revoked"] and (
        binding["revoked"]
        or row["binding_version"] != binding["version"]
        or row["policy_version"] != POLICY_VERSION
    ):
        status = "settings_changed"
    elif not row["revoked"] and time.time() >= row["expires_at"]:
        status = "expired"
    return {
        "status": status,
        "version": row["consent_version"],
        "binding_version": binding["version"],
        "expires_at": row["expires_at"],
        "retention_hours": row["retention_hours"],
        "collection_enabled": False,
    }


def grant(
    c,
    user,
    source_id,
    expected_binding_version,
    expected_version,
    duration_hours,
    retention_hours,
    owner_channel=None,
):
    binding = _binding(c, user, source_id)
    channel = owner_channel if owner_channel is not None else binding["owner_chat_id"]
    _, _, topics = context(c, user, source_id, channel, expected_binding_version)
    if not topics:
        raise HTTPException(409, "Select at least one private chat first")
    current = state(c, user, source_id)
    if current["version"] != expected_version:
        raise HTTPException(409, "Consent changed; refresh")
    now = time.time()
    c.execute(
        "INSERT INTO telegram_business_collection_consent VALUES(?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(user_id,source_id) DO UPDATE SET binding_version=excluded.binding_version,consent_version=excluded.consent_version,policy_version=excluded.policy_version,granted_at=excluded.granted_at,expires_at=excluded.expires_at,retention_hours=excluded.retention_hours,revoked=0",
        (
            user,
            source_id,
            expected_binding_version,
            expected_version + 1,
            POLICY_VERSION,
            now,
            now + duration_hours * 3600,
            retention_hours,
            0,
        ),
    )
    changed(c, user, "telegram_business.consent", source_id)
    return state(c, user, source_id)


def revoke(c, user, source_id, expected_version, owner_channel=None):
    binding = _binding(c, user, source_id)
    if owner_channel is not None and binding["owner_chat_id"] != owner_channel:
        raise HTTPException(403, "Business connection unavailable")
    current = state(c, user, source_id)
    if current["version"] != expected_version or expected_version < 1:
        raise HTTPException(409, "Consent changed; refresh")
    if current["status"] != "revoked":
        # Retire all historical Business content, not just content created under
        # a new policy. Already displayed or externally delivered data cannot be recalled.
        retire_business_messages(c, user, source_id)
        c.execute(
            "UPDATE telegram_business_collection_consent SET revoked=1,consent_version=consent_version+1 WHERE user_id=? AND source_id=?",
            (user, source_id),
        )
        changed(c, user, "telegram_business.consent_revoked", source_id)
    return state(c, user, source_id)
