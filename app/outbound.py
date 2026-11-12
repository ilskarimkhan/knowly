"""Shared non-blocking output budgets; only definitely unsent work is deferred."""

import hashlib
import json
import math
import os
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from functools import wraps

from fastapi import HTTPException

from app.blocking import run
from app.db import db
from app.worker_health import clock

_guards = ContextVar("outbound_guards", default=())
_context = ContextVar("outbound_context", default=None)


class OutboundDeferred(HTTPException):
    def __init__(self, retry_after, charge_attempt=False):
        self.retry_after = max(0.05, min(3600, float(retry_after)))
        self.charge_attempt = charge_attempt
        super().__init__(
            503,
            {"code": "OUTBOUND_DEFERRED"},
            headers={"Retry-After": str(math.ceil(self.retry_after))},
        )


class OutputDiscarded(Exception):
    pass


@contextmanager
def output_guard(check):
    token = _guards.set((*_guards.get(), check))
    try:
        yield
    finally:
        _guards.reset(token)


def context():
    return _context.get()


def settings(category):
    if category == "typing":
        return ((1, 1 / 3), (1, 1 / 3))
    try:
        per_minute = int(os.getenv("KNOWLY_OUTBOUND_ACCOUNT_PER_MINUTE", "120"))
        burst = int(os.getenv("KNOWLY_OUTBOUND_ACCOUNT_BURST", "10"))
        chat_rate = int(os.getenv("KNOWLY_OUTBOUND_CHAT_PER_SECOND", "5"))
        if not 1 <= per_minute <= 6000 or not 2 <= burst <= 1000 or not 1 <= chat_rate <= 1000:
            raise ValueError()
    except ValueError:
        raise HTTPException(503, "Invalid outbound budget configuration") from None
    return ((burst, per_minute / 60), (max(2, chat_rate), chat_rate))


def scopes(user, platform, channel, category):
    return [
        hashlib.sha256(json.dumps([user, platform, category, recipient]).encode()).hexdigest()
        for recipient in (None, str(channel))
    ]


def reserve(user, platform, channel, amount=1, category="message"):
    budgets = settings(category)
    if amount not in (1, 2):
        raise ValueError("Invalid outbound reservation")
    keys = scopes(user, platform, channel, category)
    with db(write=True) as c:
        if (
            c.postgres
            and not c.execute(
                "SELECT pg_try_advisory_xact_lock(hashtextextended(?,0)) AS acquired",
                ("knowly.outbound:" + user + ":" + platform + ":" + category,),
            ).fetchone()["acquired"]
        ):
            raise OutboundDeferred(0.1)
        now = float(c.execute("SELECT " + clock(c) + " AS now").fetchone()["now"])
        values, delay = [], 0
        for key, (capacity, rate) in zip(keys, budgets, strict=True):
            row = c.execute(
                "SELECT tokens,updated_at,blocked_until FROM outbound_limits WHERE scope=?", (key,)
            ).fetchone()
            tokens = (
                min(capacity, row["tokens"] + max(0, now - row["updated_at"]) * rate)
                if row
                else capacity
            )
            blocked = max(0, row["blocked_until"] - now) if row else 0
            delay = max(delay, blocked, (amount - tokens) / rate)
            values.append((key, user, tokens - amount, now, row["blocked_until"] if row else 0))
        if delay > 0.000001:
            raise OutboundDeferred(delay)
        for value in sorted(values):
            updated = c.execute(
                "INSERT INTO outbound_limits VALUES(?,?,?,?,?) ON CONFLICT(scope) DO UPDATE SET tokens=excluded.tokens,updated_at=excluded.updated_at "
                "WHERE outbound_limits.blocked_until<=excluded.updated_at",
                value,
            )
            if updated.rowcount != 1:
                raise OutboundDeferred(5)


def cooldown(user, platform, channel, category, seconds):
    with db(write=True) as c:
        from app.privacy import active

        active(c, user)
        # Atomic MAX upserts do not move an existing longer cooldown backwards.
        for key in sorted(scopes(user, platform, channel, category)):
            c.execute(
                "INSERT INTO outbound_limits VALUES(?,?,0," + clock(c) + "," + clock(c) + "+?) "
                "ON CONFLICT(scope) DO UPDATE SET blocked_until=CASE WHEN outbound_limits.blocked_until>excluded.blocked_until THEN outbound_limits.blocked_until ELSE excluded.blocked_until END",
                (key, user, seconds),
            )


async def preflight():
    current = context()
    if current is None:
        return

    def check():
        from app.runtime import require_network

        require_network(current["user"])
        for guard in _guards.get():
            if guard() is False:
                raise OutputDiscarded()

    try:
        await run(check)
    except OutboundDeferred:
        raise
    except HTTPException as error:
        if error.status_code == 403:
            raise OutputDiscarded() from None
        raise OutboundDeferred(5, charge_attempt=True) from None
    except OutputDiscarded:
        raise
    except Exception:
        raise OutboundDeferred(5, charge_attempt=True) from None


async def rejected(response):
    current = context()
    if current is None or response.status_code != 429:
        return
    seconds = 5
    try:
        data = response.json()
        value = data.get("parameters", {}).get(
            "retry_after", response.headers.get("retry-after", 5)
        )
        seconds = float(value)
        if not math.isfinite(seconds):
            seconds = 5
    except (ValueError, TypeError, AttributeError):
        pass
    seconds = max(1, min(3600, seconds))
    try:
        await run(
            cooldown,
            current["user"],
            current["platform"],
            current["channel"],
            current["category"],
            seconds,
        )
    except Exception:
        pass  # The current job still honors the explicit provider rejection.
    raise OutboundDeferred(seconds, charge_attempt=True)


@asynccontextmanager
async def outgoing(source, channel, amount=1, category="message"):
    user, platform = source["user_id"], source["platform"]
    try:
        await run(reserve, user, platform, channel, amount, category)
    except OutboundDeferred:
        raise
    except HTTPException as error:
        if error.status_code == 403:
            raise OutputDiscarded() from None
        raise OutboundDeferred(5, charge_attempt=True) from None
    except Exception:
        raise OutboundDeferred(5, charge_attempt=True) from None
    value = {
        "user": user,
        "platform": platform,
        "channel": channel,
        "category": category,
        "sent": 0,
    }
    token = _context.set(value)
    try:
        yield value
    except OutboundDeferred:
        if value["sent"]:
            raise HTTPException(
                502, "Partial messenger delivery; automatic resend is unsafe"
            ) from None
        raise
    finally:
        _context.reset(token)


def limited_output(function):
    @wraps(function)
    async def wrapped(source, credentials, channel, *args, **kwargs):
        if function.__name__ == "send_reply" and source["platform"] == "ms_teams":
            return await function(source, credentials, channel, *args, **kwargs)
        amount = (
            2
            if function.__name__ == "send_reply"
            and source["platform"] == "telegram"
            and kwargs.get("reset_keyboard")
            and kwargs.get("reply_markup") is not None
            else 1
        )
        async with outgoing(source, channel, amount):
            return await function(source, credentials, channel, *args, **kwargs)

    return wrapped
