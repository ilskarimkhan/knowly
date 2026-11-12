"""Opt-in, versioned rolling coverage for an existing Graph watch."""

import json
import math
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app.calendar_sources import require_binding, source
from app.db import db, revision
from app.security import decrypt, encrypt


def validate_policy(policy):
    if policy is None:
        return None
    if not isinstance(policy, dict) or set(policy) != {
        "lookback_days",
        "ahead_days",
        "trigger_days",
    }:
        raise HTTPException(503, "Invalid calendar window policy")
    before, after, trigger = (
        policy[key] for key in ("lookback_days", "ahead_days", "trigger_days")
    )
    if (
        any(type(value) is not int for value in (before, after, trigger))
        or not 0 <= before <= 30
        or not 14 <= after <= 90
        or not 1 <= trigger <= 30
        or trigger >= after
        or before + after > 93
    ):
        raise HTTPException(503, "Invalid calendar window policy")
    return dict(policy)


def get_policy(credentials):
    if not isinstance(credentials, dict):
        raise HTTPException(503, "Invalid calendar credentials")
    return validate_policy(credentials.get("window_policy"))


def policy_version(credentials):
    if not isinstance(credentials, dict):
        raise HTTPException(503, "Invalid calendar credentials")
    value = credentials.get("window_revision", 0)
    if type(value) is not int or value < 0:
        raise HTTPException(503, "Invalid calendar window version")
    return value


def require_policy(c, user, ident, watch_version, expected_policy_version):
    from app.calendar_graph_watch import require_watch

    watch = require_watch(c, user, ident, watch_version)
    credentials = json.loads(decrypt(watch["ciphertext"]))
    if policy_version(credentials) != expected_policy_version or get_policy(credentials) is None:
        raise HTTPException(409, {"code": "CALENDAR_WINDOW_POLICY_CHANGED"})


def set_policy(
    user,
    ident,
    enabled,
    expected_version,
    expected_policy_version,
    lookback_days=7,
    ahead_days=84,
    trigger_days=21,
    binding=None,
):
    policy = (
        validate_policy(
            {"lookback_days": lookback_days, "ahead_days": ahead_days, "trigger_days": trigger_days}
        )
        if enabled
        else None
    )
    with db(write=True) as c:
        revision(c, user)
        require_binding(c, user, binding)
        parent = source(c, user, ident)
        row = c.execute(
            "SELECT enabled,version,ciphertext FROM calendar_graph_watch WHERE user_id=? AND source_id=?",
            (user, ident),
        ).fetchone()
        if not row or not row["enabled"] or (enabled and not parent["enabled"]):
            raise HTTPException(409, "Enable calendar monitoring first")
        if row["version"] != expected_version:
            raise HTTPException(409, "Calendar monitoring changed; refresh settings")
        credentials = json.loads(decrypt(row["ciphertext"]))
        get_policy(credentials)
        old_policy_version = policy_version(credentials)
        if old_policy_version != expected_policy_version:
            raise HTTPException(409, "Calendar window settings changed; refresh settings")
        if policy is None:
            credentials.pop("window_policy", None)
        else:
            credentials["window_policy"] = policy
        credentials["window_revision"] = old_policy_version + 1
        updated = c.execute(
            "UPDATE calendar_graph_watch SET ciphertext=?,next_poll=? WHERE user_id=? AND source_id=? AND enabled=1 AND version=?",
            (encrypt(json.dumps(credentials)), time.time(), user, ident, expected_version),
        )
        if updated.rowcount != 1:
            raise HTTPException(409, "Calendar monitoring changed; refresh settings")
        return {
            "enabled": enabled,
            "watch_version": expected_version,
            "policy_version": old_policy_version + 1,
            "policy": policy,
        }


def next_window(state, zone_name, credentials, now=None):
    """Return a new window only when the opted-in horizon genuinely advances."""
    policy = get_policy(credentials)
    if policy is None:
        return None
    local = ZoneInfo(zone_name)
    today = (now or datetime.now(timezone.utc)).astimezone(local).date()
    try:
        end_at = state["end_at"]
        if type(end_at) not in (int, float) or not math.isfinite(end_at):
            raise ValueError()
        end = datetime.fromtimestamp(end_at, timezone.utc).astimezone(local).date()
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        raise HTTPException(409, "Calendar coverage is invalid") from None
    if today < end - timedelta(days=policy["trigger_days"]):
        return None
    new_end = today + timedelta(days=policy["ahead_days"])
    if new_end <= end:
        return None
    return today - timedelta(days=policy["lookback_days"]), new_end
