"""Local-only, opt-in Telegram personal-session experiment.

Never connects personal content to Knowly AI, server sync, jobs or the database.
The provider receives updates beyond the selection; only selected plain text is
kept in a bounded volatile buffer. This is not a complete Telegram client.
"""

import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from pydantic import ValidationError

from app.personal_review_hints import contextual_hints, review_hints
from app.personal_rules import PersonalRules, matches


def _local_reply_id(message):
    """Extract only an unambiguous in-chat reply ID, without loading a parent."""
    header = getattr(message, "reply_to", None)
    if (
        header is None
        or any(
            getattr(header, name, None) is not None
            for name in ("reply_to_peer_id", "reply_from", "reply_media")
        )
        or any(
            getattr(header, name, None) is not None and getattr(header, name) is not False
            for name in ("reply_to_scheduled", "reply_to_ephemeral")
        )
    ):
        return None
    parent = getattr(header, "reply_to_msg_id", None)
    child = getattr(message, "id", None)
    return parent if type(parent) is int and type(child) is int and 0 < parent < child else None


def _buffer_context(events):
    """Map child sequences to available in-chat parent sequences only."""
    by_id = {(event["chat_id"], event["message_id"]): event for event in events}
    result = {}
    for event in events:
        parent = by_id.get((event["chat_id"], event.get("_reply_to_id")))
        if parent:
            try:
                if datetime.fromisoformat(parent["source_time"]) <= datetime.fromisoformat(
                    event["source_time"]
                ):
                    result[event["sequence"]] = parent["sequence"]
            except (ValueError, TypeError):
                continue
    return result


def check_network(user):
    from app.db import db
    from app.privacy import active
    from app.runtime import preferences, require_network

    require_network(user)
    if preferences(user)["age_group"] != "adult":
        raise HTTPException(403, "Personal source experiment is limited to adult profiles")
    with db(read_only=True) as c:
        active(c, user)


async def vault_call(function, *args):
    """Complete OS-vault mutation before releasing the session lock on cancellation."""
    operation = asyncio.create_task(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(operation)
    except asyncio.CancelledError:
        await operation
        raise


class OSVault:
    """Use only known OS keyrings; reject plaintext/file fallback backends."""

    def __init__(self, user):
        try:
            import keyring
        except ImportError:
            raise HTTPException(503, "A supported OS credential vault is required") from None

        try:
            backend = keyring.get_keyring()
        except Exception:
            raise HTTPException(503, "A supported OS credential vault is required") from None
        module = type(backend).__module__
        allowed = (
            "keyring.backends.SecretService",
            "keyring.backends.Windows",
            "keyring.backends.macOS",
            "keyring.backends.kwallet",
        )
        if module not in allowed:
            raise HTTPException(503, "A supported OS credential vault is required")
        profile = os.path.realpath(os.getenv("KNOWLY_DB", "work/knowly.db"))
        self.service = (
            "knowly.personal.telegram."
            + hashlib.sha256((profile + "\0" + user).encode()).hexdigest()
        )
        self.keyring = keyring

    def load(self):
        try:
            raw = self.keyring.get_password(self.service, "session")
            return json.loads(raw) if raw else None
        except Exception:
            raise HTTPException(503, "Personal session vault is unavailable") from None

    def save(self, value):
        raw = json.dumps(value, separators=(",", ":"))
        try:
            self.keyring.set_password(self.service, "session", raw)
            if self.keyring.get_password(self.service, "session") != raw:
                raise ValueError("Vault write was not confirmed")
        except Exception:
            raise HTTPException(503, "Personal session vault could not save the session") from None

    def delete(self):
        try:
            if self.keyring.get_password(self.service, "session") is not None:
                self.keyring.delete_password(self.service, "session")
            return self.keyring.get_password(self.service, "session") is None
        except Exception:
            return False


def default_client(api_id, api_hash, session):
    try:
        from telethon import TelegramClient
        from telethon.sessions import StringSession
    except ImportError:
        raise HTTPException(503, "Install the optional personal Telegram dependencies") from None
    logger = logging.getLogger("knowly.personal.telethon")
    logger.setLevel(logging.CRITICAL + 1)
    logger.propagate = False
    if not logger.handlers:
        logger.addHandler(logging.NullHandler())
    client = TelegramClient(
        StringSession(session or ""),
        api_id,
        api_hash,
        catch_up=False,
        receive_updates=True,
        base_logger=logger,
    )
    client.session.save_entities = False
    return client


def default_events():
    from telethon import events

    return events.NewMessage(), events.MessageEdited(), events.MessageDeleted()


def password_needed(error):
    try:
        from telethon.errors import SessionPasswordNeededError
    except ImportError:
        return False
    return isinstance(error, SessionPasswordNeededError)


@dataclass(repr=False)
class Session:
    client: object
    vault: object
    api_id: int
    api_hash: str
    state: str = "connecting"
    selected: set = field(default_factory=set)
    dialogs: set = field(default_factory=set)
    rules: dict | None = None
    buffer_id: str = field(default_factory=lambda: secrets.token_hex(16))
    events: deque = field(default_factory=lambda: deque(maxlen=50))
    deleted: set = field(default_factory=set)
    edit_versions: dict = field(default_factory=dict)
    ordering_guard_full: bool = False
    sequence: int = 0
    dropped: int = 0
    expired: int = 0
    stale_rejected: int = 0
    monitoring: bool = False
    ever_monitored: bool = False
    coverage_gap: bool = False
    gaps: deque = field(default_factory=lambda: deque(maxlen=10))
    gaps_omitted: int = 0
    last_catch_up: float | None = None
    uri: str | None = None
    expires: float | None = None
    task: asyncio.Task | None = None
    health_task: asyncio.Task | None = None
    user_id: int | None = None
    error: str | None = None
    handlers: list = field(default_factory=list)


class PersonalTelegram:
    def __init__(
        self,
        vault_factory=OSVault,
        client_factory=default_client,
        event_factory=default_events,
        monitor_interval=2.0,
    ):
        self.vault_factory = vault_factory
        self.client_factory = client_factory
        self.event_factory = event_factory
        self.monitor_interval = monitor_interval
        self.sessions = {}
        self.closing = set()
        self.lock = asyncio.Lock()

    def _get(self, user):
        session = self.sessions.get(user)
        if session is None:
            raise HTTPException(404, "Personal session is not connected")
        return session

    def _ready(self, user):
        session = self._get(user)
        if session.state != "ready":
            raise HTTPException(409, "Personal session is not ready")
        return session

    @staticmethod
    def _open_gap(session, reason):
        if not session.monitoring:
            return
        session.coverage_gap = True
        if session.gaps and session.gaps[-1]["resumed_at"] is None:
            return
        if len(session.gaps) == session.gaps.maxlen:
            session.gaps_omitted += 1
        session.gaps.append(
            {
                "detected_at": datetime.now(timezone.utc).isoformat(),
                "resumed_at": None,
                "reason": reason,
            }
        )

    @staticmethod
    def _close_gap(session):
        if session.gaps and session.gaps[-1]["resumed_at"] is None:
            session.gaps[-1]["resumed_at"] = datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _gap_log(session):
        return {
            "items": [dict(gap) for gap in session.gaps],
            "omitted": session.gaps_omitted,
            "prior_session_coverage": "unknown",
        }

    @staticmethod
    def _pause_disconnected(session):
        if session.state == "ready" and not session.client.is_connected() and session.monitoring:
            PersonalTelegram._open_gap(session, "connection_lost")
            session.monitoring = False
            session.events.clear()
            session.error = "connection_lost"

    @staticmethod
    def _pause_for_policy(session):
        PersonalTelegram._open_gap(session, "policy_unavailable")
        session.monitoring = False
        session.events.clear()
        session.error = "policy_unavailable"

    @staticmethod
    def _pause_for_ordering(session):
        PersonalTelegram._open_gap(session, "ordering_guard_full")
        session.monitoring = False
        session.events.clear()
        session.ordering_guard_full = True
        session.error = "ordering_guard_full"

    @staticmethod
    def _expire(session):
        now = time.time()
        before = len(session.events)
        session.events = deque(
            (event for event in session.events if event.get("_expires_at", 0) > now), maxlen=50
        )
        session.expired += before - len(session.events)

    @staticmethod
    def _same_buffered_snapshot(session, key, msg, edit_date=None):
        """Recognize only fully visible, still-authorized identical snapshots."""
        item = next((e for e in session.events if (e["chat_id"], e["message_id"]) == key), None)
        if (
            not item
            or "_outgoing" not in item
            or item["truncated"]
            or item.get("_expires_at", 0) <= time.time()
        ):
            return False
        now = datetime.now(timezone.utc)
        if edit_date is not None and edit_date > now + timedelta(minutes=2):
            return False
        source_date = getattr(msg, "date", None)
        if (
            not isinstance(source_date, datetime)
            or source_date.tzinfo is None
            or source_date.utcoffset() is None
        ):
            return False
        try:
            source_date = source_date.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            return False
        if source_date.isoformat() != item.get("source_time") or source_date > now + timedelta(
            minutes=2
        ):
            return False
        rule = session.rules.get(key[0]) if session.rules else None
        if not rule:
            return False
        try:
            if source_date + timedelta(hours=rule.get("max_age_hours", 24)) <= now:
                return False
        except OverflowError:
            return False
        if any(
            getattr(msg, name, None) for name in ("media", "ttl_period", "fwd_from", "noforwards")
        ):
            return False
        direction = getattr(msg, "out", None)
        previous_direction = item["_outgoing"]
        if (
            (direction is not None and type(direction) is not bool)
            or (previous_direction is not None and type(previous_direction) is not bool)
            or type(direction) is not type(previous_direction)
            or direction != previous_direction
        ):
            return False
        text = getattr(msg, "message", None)
        if (
            not isinstance(text, str)
            or not text.strip()
            or len(text) > 2000
            or text != item["text"]
        ):
            return False
        if item.get("_reply_to_id") != _local_reply_id(msg):
            return False
        matched = matches(rule, text, direction)
        eligible = matched or (
            rule.get("review_unmatched", False)
            and matches({**rule, "include": []}, text, direction)
        )
        category = "matched" if matched else "unmatched"
        return bool(eligible and category == item.get("match_category", "matched"))

    async def _require_policy(self, user, session):
        try:
            await asyncio.to_thread(check_network, user)
        except Exception:
            self._pause_for_policy(session)
            raise

    def status(self, user):
        session = self.sessions.get(user)
        if session is None:
            return {"state": "disconnected", "monitoring": False}
        self._pause_disconnected(session)
        self._expire(session)
        return {
            "state": session.state,
            "monitoring": session.monitoring,
            "connected": bool(session.client.is_connected()),
            "selected_count": len(session.selected),
            "filtering": "all_selected_text" if session.rules is None else "per_chat_rules",
            "rules_ready": bool(session.selected)
            and session.rules is not None
            and set(session.rules) == session.selected,
            "buffered": len(session.events),
            "dropped": session.dropped,
            "expired": session.expired,
            "stale_rejected": session.stale_rejected,
            "coverage_gap": session.coverage_gap,
            "gap_log": self._gap_log(session),
            "error": "ordering_guard_full" if session.ordering_guard_full else session.error,
            "coverage": "live_best_effort_no_history_or_gap_reconciliation",
        }

    async def _watch_connection(self, user, session):
        while True:
            await asyncio.sleep(self.monitor_interval)
            async with self.lock:
                if self.sessions.get(user) is not session or not session.monitoring:
                    return
                self._pause_disconnected(session)
                if not session.monitoring:
                    return
                try:
                    await self._require_policy(user, session)
                    self._expire(session)
                except Exception:
                    return

    async def begin(self, user, api_id, api_hash):
        async with self.lock:
            await asyncio.to_thread(check_network, user)
            if user in self.sessions or user in self.closing:
                raise HTTPException(409, "Disconnect the existing session first")
            vault = self.vault_factory(user)
            if await vault_call(vault.load) is not None:
                raise HTTPException(409, "A saved session exists; restore or disconnect it")
            client = self.client_factory(api_id, api_hash, None)
            session = Session(client=client, vault=vault, api_id=api_id, api_hash=api_hash)
            session.task = asyncio.current_task()
            self.sessions[user] = session
        try:
            await client.connect()
            qr = await client.qr_login()
            async with self.lock:
                if self.sessions.get(user) is not session:
                    raise HTTPException(409, "Session cancelled")
                session.uri = qr.url
                session.expires = qr.expires.timestamp()
                session.state = "waiting_qr"
                session.task = asyncio.create_task(self._wait(user, session, qr))
            await asyncio.sleep(0)  # QR wait must be running before scanning.
            return self.qr(user)
        except asyncio.CancelledError:
            await self._stop_failed(user, session)
            raise
        except Exception as error:
            await self._stop_failed(user, session)
            if isinstance(error, HTTPException):
                raise
            raise HTTPException(502, "Telegram login could not start") from None

    def qr(self, user):
        session = self._get(user)
        if session.state != "waiting_qr" or not session.uri or session.expires <= time.time():
            raise HTTPException(409, "QR login is unavailable or expired")
        return {"state": "waiting_qr", "auth_uri": session.uri, "expires_at": session.expires}

    async def refresh(self, user):
        async with self.lock:
            await asyncio.to_thread(check_network, user)
            session = self._get(user)
            if session.state not in ("waiting_qr", "login_failed"):
                raise HTTPException(409, "QR cannot be refreshed in this state")
            old_task = session.task
            if old_task and not old_task.done():
                old_task.cancel()
            session.state = "refreshing"
            session.uri = None
            session.expires = None
            session.task = asyncio.current_task()
        try:
            if old_task:
                await asyncio.gather(old_task, return_exceptions=True)
            qr = await session.client.qr_login()
            async with self.lock:
                if self.sessions.get(user) is not session:
                    raise HTTPException(409, "Session cancelled")
                session.uri, session.expires, session.state = (
                    qr.url,
                    qr.expires.timestamp(),
                    "waiting_qr",
                )
                session.task = asyncio.create_task(self._wait(user, session, qr))
            await asyncio.sleep(0)
            return self.qr(user)
        except asyncio.CancelledError:
            await self._stop_failed(user, session)
            raise
        except Exception as error:
            async with self.lock:
                if self.sessions.get(user) is session:
                    session.state = "login_failed"
                    session.error = "QR refresh failed"
                    session.task = None
            if isinstance(error, HTTPException):
                raise
            raise HTTPException(502, "Could not refresh Telegram QR") from None

    async def _wait(self, user, session, qr):
        try:
            identity = await qr.wait()
            await self._activate(user, session, identity)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            async with self.lock:
                if self.sessions.get(user) is session:
                    session.uri = None
                    session.expires = None
                    if session.state not in ("vault_failed", "setup_failed"):
                        session.state = (
                            "password_required" if password_needed(error) else "login_failed"
                        )
                        session.error = (
                            None
                            if session.state == "password_required"
                            else "Login expired or failed"
                        )

    async def password(self, user, password):
        session = None
        try:
            async with self.lock:
                await asyncio.to_thread(check_network, user)
                session = self._get(user)
                if session.state != "password_required":
                    raise HTTPException(409, "Password is not requested")
                session.state = "authorizing"
                session.task = asyncio.current_task()
                try:
                    identity = await asyncio.wait_for(
                        session.client.sign_in(password=password), timeout=15
                    )
                except Exception:
                    session.state = "password_required"
                    session.task = None
                    raise HTTPException(403, "Telegram password was not accepted") from None
            await self._activate(user, session, identity)
            async with self.lock:
                if self.sessions.get(user) is session:
                    session.task = None
            return self.status(user)
        except asyncio.CancelledError:
            if session is not None:
                await self._stop_failed(user, session)
            raise

    async def _activate(self, user, session, identity):
        if not identity or type(getattr(identity, "id", None)) is not int or identity.id <= 0:
            raise HTTPException(502, "Telegram identity is unavailable")
        async with self.lock:
            if self.sessions.get(user) is not session:
                return
            session.user_id = identity.id
            data = {
                "api_id": session.api_id,
                "api_hash": session.api_hash,
                "session": session.client.session.save(),
                "telegram_user_id": identity.id,
                "selected": sorted(session.selected),
                **({"rules": list(session.rules.values())} if session.rules is not None else {}),
            }
            try:
                await vault_call(session.vault.save, data)
            except Exception:
                session.state = "vault_failed"
                session.uri = None
                session.error = (
                    "Could not save session; disconnect and revoke it in Telegram Devices"
                )
                try:
                    await asyncio.wait_for(session.client.log_out(), timeout=10)
                except Exception:
                    pass
                await vault_call(session.vault.delete)
                try:
                    await session.client.disconnect()
                except Exception:
                    pass
                raise HTTPException(
                    503, "Personal session vault could not save the session"
                ) from None
            try:
                self._handlers(user, session)
            except Exception:
                session.state = "setup_failed"
                session.error = "Session setup failed; disconnect or restore it"
                raise HTTPException(503, "Personal session setup failed") from None
            session.uri = None
            session.expires = None
            session.state = "ready"
            session.error = None

    def _handlers(self, user, session):
        new, edited, deleted = self.event_factory()

        async def on_new(event):
            await self._event(user, session, event, False)

        async def on_edit(event):
            await self._event(user, session, event, True)

        async def on_delete(event):
            await self._deleted(user, session, event)

        for handler, event in ((on_new, new), (on_edit, edited), (on_delete, deleted)):
            session.client.add_event_handler(handler, event)
            session.handlers.append(handler)

    async def restore(self, user):
        async with self.lock:
            await asyncio.to_thread(check_network, user)
            if user in self.sessions or user in self.closing:
                raise HTTPException(409, "Disconnect the existing session first")
            vault = self.vault_factory(user)
            data = await vault_call(vault.load)
            if not isinstance(data, dict) or set(data) not in (
                {
                    "api_id",
                    "api_hash",
                    "session",
                    "telegram_user_id",
                    "selected",
                },
                {"api_id", "api_hash", "session", "telegram_user_id", "selected", "rules"},
            ):
                raise HTTPException(404, "No valid saved personal session")
            if (
                type(data["api_id"]) is not int
                or data["api_id"] <= 0
                or not isinstance(data["api_hash"], str)
                or not re.fullmatch(r"[0-9a-fA-F]{32}", data["api_hash"])
                or not isinstance(data["session"], str)
                or not 1 <= len(data["session"]) <= 1000
                or type(data["telegram_user_id"]) is not int
                or data["telegram_user_id"] <= 0
                or not isinstance(data["selected"], list)
                or len(data["selected"]) > 30
                or any(
                    not isinstance(i, str) or not re.fullmatch(r"-?[0-9]{1,20}", i)
                    for i in data["selected"]
                )
            ):
                raise HTTPException(409, "Saved session metadata is invalid")
            rules = None
            if "rules" in data:
                try:
                    parsed = PersonalRules.model_validate({"rules": data["rules"]})
                    rules = {rule.chat_id: rule.model_dump() for rule in parsed.rules}
                    if not set(rules) <= set(data["selected"]):
                        raise ValueError("Rules reference an unselected chat")
                except (ValidationError, ValueError, TypeError):
                    raise HTTPException(409, "Saved chat rules are invalid") from None
            client = self.client_factory(data["api_id"], data["api_hash"], data["session"])
            session = Session(
                client=client,
                vault=vault,
                api_id=data["api_id"],
                api_hash=data["api_hash"],
                selected=set(data["selected"]),
                rules=rules,
            )
            session.task = asyncio.current_task()
            self.sessions[user] = session
        try:
            await client.connect()
            if not await client.is_user_authorized():
                raise HTTPException(409, "Saved Telegram session is no longer authorized")
            identity = await client.get_me()
            if not identity or identity.id != data["telegram_user_id"]:
                raise HTTPException(409, "Saved Telegram identity does not match")
            await self._activate(user, session, identity)
            async with self.lock:
                if self.sessions.get(user) is session:
                    session.task = None
            return self.status(user)
        except asyncio.CancelledError:
            await self._stop_failed(user, session)
            raise
        except Exception as error:
            await self._stop_failed(user, session)
            if isinstance(error, HTTPException):
                raise
            raise HTTPException(502, "Telegram session could not be restored") from None

    async def _stop_failed(self, user, session):
        async with self.lock:
            if self.sessions.get(user) is session:
                self.closing.add(user)
                self.detach_locked(user)
            else:
                return  # A concurrent disconnect owns cleanup of this session.
        try:
            await self.finish_suspend(session)
        finally:
            async with self.lock:
                self.closing.discard(user)

    async def dialogs(self, user):
        async with self.lock:
            session = self._ready(user)
            await self._require_policy(user, session)
        found = []
        try:
            async for item in session.client.iter_dialogs(limit=100):
                if len(found) >= 100:
                    break
                if isinstance(item.id, int) and item.id:
                    found.append({"id": str(item.id), "title": str(item.name or "")[:200]})
        except Exception:
            raise HTTPException(502, "Could not list Telegram chats") from None
        async with self.lock:
            if self.sessions.get(user) is not session or session.state != "ready":
                raise HTTPException(409, "Session changed")
            await self._require_policy(user, session)
            session.dialogs = {item["id"] for item in found}
        return {"items": found, "limit": 100, "more_possible": len(found) == 100}

    async def select(self, user, selected):
        async with self.lock:
            session = self._ready(user)
            self._pause_disconnected(session)
            selected = set(selected)
            if len(selected) > 30 or not selected <= session.dialogs:
                raise HTTPException(422, "Select chats from the current list")
            # A cancelled or uncertain vault write must not leave the old chat
            # selection actively collecting while the durable selection may differ.
            self._open_gap(session, "selection_changed")
            session.monitoring = False
            session.events.clear()
            session.selected.clear()
            session.error = "selection_unconfirmed"
            if session.health_task and not session.health_task.done():
                session.health_task.cancel()
            session.health_task = None
            data = {
                "api_id": session.api_id,
                "api_hash": session.api_hash,
                "session": session.client.session.save(),
                "telegram_user_id": session.user_id,
                "selected": sorted(selected),
                **({"rules": []} if session.rules is not None else {}),
            }
            if session.rules is not None:
                session.rules = {}
            await vault_call(session.vault.save, data)
            session.selected = selected
            session.error = None
            return self.status(user)

    async def rules(self, user):
        async with self.lock:
            session = self._ready(user)
            return {
                "rules": list(session.rules.values()) if session.rules is not None else None,
                "selected_count": len(session.selected),
                "storage": "device_vault",
            }

    async def set_rules(self, user, rules):
        parsed = PersonalRules.model_validate({"rules": rules})
        normalized = {rule.chat_id: rule.model_dump() for rule in parsed.rules}
        async with self.lock:
            session = self._ready(user)
            if set(normalized) != session.selected or not normalized:
                raise HTTPException(422, "Provide exactly one rule for each selected chat")
            self._open_gap(session, "rules_changed")
            session.monitoring = False
            session.events.clear()
            session.rules = {}
            session.error = "rules_unconfirmed"
            if session.health_task and not session.health_task.done():
                session.health_task.cancel()
            session.health_task = None
            data = {
                "api_id": session.api_id,
                "api_hash": session.api_hash,
                "session": session.client.session.save(),
                "telegram_user_id": session.user_id,
                "selected": sorted(session.selected),
                "rules": list(normalized.values()),
            }
            await vault_call(session.vault.save, data)
            session.rules = normalized
            session.error = None
            return self.status(user)

    async def monitoring(self, user, enabled):
        async with self.lock:
            session = self._ready(user)
            if enabled:
                await self._require_policy(user, session)
            self._pause_disconnected(session)
            if enabled and not session.selected:
                raise HTTPException(409, "Select at least one chat first")
            if enabled and (session.rules is None or set(session.rules) != session.selected):
                raise HTTPException(409, "Configure rules for all selected chats first")
            if enabled and not session.client.is_connected():
                raise HTTPException(409, "Telegram connection is unavailable")
            if enabled and session.ordering_guard_full:
                raise HTTPException(409, "Reconnect after ordering protection reached its limit")
            if enabled and not session.monitoring:
                session.coverage_gap = session.coverage_gap or session.ever_monitored
                session.ever_monitored = True
                self._close_gap(session)
            if not enabled and session.monitoring:
                self._open_gap(session, "user_pause")
            session.monitoring = enabled
            if enabled and session.error in ("connection_lost", "policy_unavailable"):
                session.error = None
            if not enabled:
                session.events.clear()
                if session.health_task and not session.health_task.done():
                    session.health_task.cancel()
                    session.health_task = None
            elif not session.health_task or session.health_task.done():
                session.health_task = asyncio.create_task(self._watch_connection(user, session))
            return self.status(user)

    async def request_catch_up(self, user):
        """Ask Telethon to enqueue a catch-up, without claiming it has completed."""
        async with self.lock:
            session = self._ready(user)
            self._pause_disconnected(session)
            await self._require_policy(user, session)
            self._pause_disconnected(session)
            if (
                not session.monitoring
                or not session.coverage_gap
                or not session.selected
                or session.rules is None
                or set(session.rules) != session.selected
                or session.ordering_guard_full
            ):
                raise HTTPException(
                    409, "Catch-up requires active monitoring after an observed gap"
                )
            now = time.monotonic()
            if session.last_catch_up is not None and now - session.last_catch_up < 60:
                raise HTTPException(429, "Wait before requesting catch-up again")
            # A timeout or cancellation can happen after enqueueing. Never retry automatically.
            session.last_catch_up = now
            try:
                await asyncio.wait_for(session.client.catch_up(), timeout=3)
            except asyncio.CancelledError:
                raise
            except Exception:
                raise HTTPException(502, {"code": "CATCH_UP_REQUEST_UNCONFIRMED"}) from None
            return {"status": "requested", "coverage": "unverified", "account_wide": True}

    async def _event(self, user, session, event, edited):
        async with self.lock:
            self._pause_disconnected(session)
            if (
                self.sessions.get(user) is not session
                or session.state != "ready"
                or not session.monitoring
            ):
                return
            chat_id = str(getattr(event, "chat_id", ""))
            if chat_id not in session.selected:
                return
            if session.rules is None or set(session.rules) != session.selected:
                self._open_gap(session, "rules_unconfirmed")
                session.monitoring = False
                session.events.clear()
                session.error = "rules_unconfirmed"
                return
            try:
                await self._require_policy(user, session)
            except Exception:
                return
            msg = getattr(event, "message", None)
            ident = getattr(msg, "id", None) if msg else None
            if type(ident) is not int or ident <= 0:
                return
            key = (chat_id, ident)
            if key in session.deleted or ("*", ident) in session.deleted:
                return
            # Telethon wraps difference.new_messages as NewMessage even when the
            # message already has an edit_date. Preserve that revision boundary.
            revision = edited or getattr(msg, "edit_date", None) is not None
            if not revision and key in session.edit_versions:
                return
            if not revision and any(
                (item["chat_id"], item["message_id"]) == key for item in session.events
            ):
                # Equal original events are common after reconnect. Keep the
                # existing sequence and expiry only when the complete visible
                # fields match. Conflicting snapshots
                # lack an ordering marker, so hide them until reconnect.
                if self._same_buffered_snapshot(session, key, msg):
                    return
                if len(session.deleted) + len(session.edit_versions) >= 1000:
                    self._pause_for_ordering(session)
                    return
                session.edit_versions[key] = None
                session.events = deque(
                    (e for e in session.events if (e["chat_id"], e["message_id"]) != key),
                    maxlen=50,
                )
                return
            if revision:
                if (
                    key not in session.edit_versions
                    and len(session.deleted) + len(session.edit_versions) >= 1000
                ):
                    self._pause_for_ordering(session)
                    return
                value = getattr(msg, "edit_date", None)
                valid = (
                    isinstance(value, datetime)
                    and value.tzinfo is not None
                    and value.utcoffset() is not None
                )
                current = value.astimezone(timezone.utc) if valid else None
                previous = session.edit_versions.get(key)
                if key in session.edit_versions and previous is None:
                    return
                if previous is not None and current is not None and current < previous:
                    return
                if previous is not None and current == previous:
                    if self._same_buffered_snapshot(session, key, msg, current):
                        return
                    current = None  # Indistinguishable versions cannot safely be ordered.
                session.edit_versions[key] = current
                session.events = deque(
                    (
                        e
                        for e in session.events
                        if not (e["chat_id"] == chat_id and e["message_id"] == ident)
                    ),
                    maxlen=50,
                )
                if current is None:
                    return
            rule = session.rules.get(chat_id)
            if not rule:
                return
            source_date = getattr(msg, "date", None)
            now = datetime.now(timezone.utc)
            if (
                not isinstance(source_date, datetime)
                or source_date.tzinfo is None
                or source_date.utcoffset() is None
            ):
                session.stale_rejected += 1
                return
            try:
                source_date = source_date.astimezone(timezone.utc)
                expiry = source_date + timedelta(hours=rule.get("max_age_hours", 24))
            except (ValueError, OverflowError):
                session.stale_rejected += 1
                return
            if expiry <= now or source_date > now + timedelta(minutes=2):
                session.stale_rejected += 1
                return
            if revision and current > now + timedelta(minutes=2):
                session.edit_versions[key] = None
                session.stale_rejected += 1
                return
            if (
                not msg
                or getattr(msg, "media", None)
                or getattr(msg, "ttl_period", None)
                or getattr(msg, "fwd_from", None)
                or getattr(msg, "noforwards", None)
            ):
                return
            text = getattr(msg, "message", None)
            if not isinstance(text, str) or not text.strip():
                return
            if not revision:
                session.events = deque(
                    (
                        e
                        for e in session.events
                        if not (e["chat_id"] == chat_id and e["message_id"] == ident)
                    ),
                    maxlen=50,
                )
            matched = matches(rule, text, getattr(msg, "out", None))
            if not matched and not (
                rule.get("review_unmatched", False)
                and matches({**rule, "include": []}, text, getattr(msg, "out", None))
            ):
                return
            self._expire(session)
            unmatched = [
                event for event in session.events if event.get("match_category") == "unmatched"
            ]
            if not matched and len(unmatched) >= 10:
                session.events.remove(unmatched[0])
                session.dropped += 1
            elif len(session.events) == 50:
                if unmatched:
                    session.events.remove(unmatched[0])
                elif not matched:
                    session.dropped += 1
                    return
                session.dropped += 1
            session.sequence += 1
            session.events.append(
                {
                    "sequence": session.sequence,
                    "chat_id": chat_id,
                    "message_id": ident,
                    "text": text[:2000],
                    "truncated": len(text) > 2000,
                    "edited": revision,
                    "source_time": source_date.isoformat(),
                    "_expires_at": expiry.timestamp(),
                    "_outgoing": getattr(msg, "out", None),
                    "_reply_to_id": _local_reply_id(msg),
                    **({"match_category": "unmatched"} if not matched else {}),
                    **({"topic": rule["topic"]} if rule else {}),
                }
            )

    async def _deleted(self, user, session, event):
        async with self.lock:
            self._pause_disconnected(session)
            if self.sessions.get(user) is not session or not session.monitoring:
                return
            chat = getattr(event, "chat_id", None)
            if chat is not None and str(chat) not in session.selected:
                return
            ids = getattr(event, "deleted_ids", None)
            if (
                not isinstance(ids, (list, tuple, set))
                or len(ids) > 1000
                or any(type(i) is not int or i <= 0 for i in ids)
            ):
                self._pause_for_ordering(session)
                return
            ids = set(ids)
            chat_key = "*" if chat is None else str(chat)
            new_keys = {(chat_key, ident) for ident in ids} - session.deleted
            if len(session.deleted) + len(session.edit_versions) + len(new_keys) > 1000:
                self._pause_for_ordering(session)
                return
            session.deleted.update(new_keys)
            if chat is None:
                # Telegram can omit the peer; conservatively remove these IDs from all chats.
                session.events = deque(
                    (e for e in session.events if e["message_id"] not in ids), maxlen=50
                )
            else:
                session.events = deque(
                    (
                        e
                        for e in session.events
                        if not (e["chat_id"] == str(chat) and e["message_id"] in ids)
                    ),
                    maxlen=50,
                )

    async def read(self, user):
        async with self.lock:
            session = self._ready(user)
            self._pause_disconnected(session)
            await self._require_policy(user, session)
            self._expire(session)
            return {
                "buffer_id": session.buffer_id,
                "items": [
                    {
                        key: value
                        for key, value in event.items()
                        if key not in ("_expires_at", "_outgoing", "_reply_to_id")
                    }
                    for event in session.events
                ],
                "dropped": session.dropped,
                "expired": session.expired,
                "stale_rejected": session.stale_rejected,
                "coverage_gap": session.coverage_gap,
                "gap_log": self._gap_log(session),
                "coverage": "live_best_effort_no_history_or_gap_reconciliation",
            }

    async def index(self, user):
        """List local event metadata without revealing message text."""
        async with self.lock:
            session = self._ready(user)
            self._pause_disconnected(session)
            await self._require_policy(user, session)
            self._expire(session)
            return self._index_response(session, list(session.events))

    async def search(self, user, query, *, chat_id=None, topic=None):
        """Search only the current permitted snapshots, never contacting Telegram."""
        if (
            not isinstance(query, str)
            or not 2 <= len(query.strip()) <= 120
            or re.search(r"[\x00-\x1f\x7f]", query)
        ):
            raise ValueError("Invalid search")
        async with self.lock:
            session = self._ready(user)
            self._pause_disconnected(session)
            await self._require_policy(user, session)
            self._expire(session)
            if chat_id is not None and chat_id not in session.selected:
                raise HTTPException(422, "Select a currently enabled chat")
            needle = " ".join(query.casefold().split())
            matches = [
                event
                for event in session.events
                if (chat_id is None or event["chat_id"] == chat_id)
                and (topic is None or event.get("topic") == topic)
                and needle in " ".join(event["text"].casefold().split())
            ]
            return self._index_response(session, matches)

    def _index_response(self, session, events):
        hints = review_hints(events)
        contextual = contextual_hints(list(session.events), session.rules)
        # A search match may reply to another permitted snapshot that does not
        # itself match the query. Return only its transient sequence, never text.
        contexts = _buffer_context(list(session.events))
        return {
            "buffer_id": session.buffer_id,
            "items": [
                {
                    key: event[key]
                    for key in (
                        "sequence",
                        "chat_id",
                        "topic",
                        "edited",
                        "truncated",
                        "match_category",
                        "source_time",
                    )
                    if key in event
                }
                | ({"review_hints": hints[event["sequence"]]} if event["sequence"] in hints else {})
                | (
                    {"contextual_hint": contextual[event["sequence"]]}
                    if event["sequence"] in contextual
                    else {}
                )
                | (
                    {"reply_to_sequence": contexts[event["sequence"]]}
                    if event["sequence"] in contexts
                    else {}
                )
                for event in events
            ],
            "dropped": session.dropped,
            "expired": session.expired,
            "stale_rejected": session.stale_rejected,
            "coverage_gap": session.coverage_gap,
            "gap_log": self._gap_log(session),
            "coverage": "live_best_effort_no_history_or_gap_reconciliation",
        }

    async def preview(self, user, buffer_id, sequence):
        """Read just the selected live snapshot after checking current policy."""
        async with self.lock:
            session = self._ready(user)
            self._pause_disconnected(session)
            await self._require_policy(user, session)
            self._expire(session)
            if not secrets.compare_digest(session.buffer_id, buffer_id):
                raise HTTPException(409, "Personal buffer changed; refresh it")
            item = next((item for item in session.events if item["sequence"] == sequence), None)
            if not item:
                raise HTTPException(404, "Personal event is no longer available")
            return {
                "item": {
                    key: value
                    for key, value in item.items()
                    if key not in ("_expires_at", "_outgoing", "_reply_to_id")
                }
            }

    async def context(self, user, buffer_id, sequence, context_sequence):
        """Read a still-current direct parent already in this local buffer."""
        async with self.lock:
            session = self._ready(user)
            self._pause_disconnected(session)
            await self._require_policy(user, session)
            self._expire(session)
            if not secrets.compare_digest(session.buffer_id, buffer_id):
                raise HTTPException(409, "Personal buffer changed; refresh it")
            events = list(session.events)
            if _buffer_context(events).get(sequence) != context_sequence:
                raise HTTPException(404, "Reply context is no longer available")
            parent = next((item for item in events if item["sequence"] == context_sequence), None)
            if not parent:
                raise HTTPException(404, "Reply context is no longer available")
            return {
                "item": {
                    key: value
                    for key, value in parent.items()
                    if key not in ("_expires_at", "_outgoing", "_reply_to_id")
                }
            }

    async def dismiss(self, user, buffer_id, sequence):
        """Hide a snapshot for this session without modifying Telegram or disk."""
        async with self.lock:
            session = self._ready(user)
            if not secrets.compare_digest(session.buffer_id, buffer_id):
                raise HTTPException(409, "Personal buffer changed; refresh it")
            item = next((item for item in session.events if item["sequence"] == sequence), None)
            if item is None:
                return {"removed": False}
            key = (item["chat_id"], item["message_id"])
            # Use the existing in-memory tombstone guard, which also prevents
            # later original and edit events from restoring dismissed content.
            if key not in session.deleted:
                if len(session.deleted) + len(session.edit_versions) >= 1000:
                    self._pause_for_ordering(session)
                    return {"removed": True, "monitoring_paused": True}
                session.deleted.add(key)
            session.events = deque(
                (event for event in session.events if event["sequence"] != sequence), maxlen=50
            )
            return {"removed": True}

    def detach_locked(self, user):
        session = self.sessions.pop(user, None)
        if session:
            session.monitoring = False
            session.events.clear()
            session.selected.clear()
            if session.health_task and not session.health_task.done():
                session.health_task.cancel()
            if (
                session.task
                and session.task is not asyncio.current_task()
                and not session.task.done()
            ):
                session.task.cancel()
        return session

    async def finish_suspend(self, session):
        if not session:
            return
        if session.task and session.task is not asyncio.current_task():
            await asyncio.gather(session.task, return_exceptions=True)
        if session.health_task and session.health_task is not asyncio.current_task():
            await asyncio.gather(session.health_task, return_exceptions=True)
        try:
            await session.client.disconnect()
        except Exception:
            pass

    async def disconnect(self, user, *, allow_network=True):
        async with self.lock:
            if user in self.closing:
                raise HTTPException(409, "Personal session removal is already in progress")
            self.closing.add(user)
            session = self.detach_locked(user)
        operation = asyncio.create_task(
            self.finish_disconnect(user, session, allow_network=allow_network)
        )
        try:
            try:
                return await asyncio.shield(operation)
            except asyncio.CancelledError:
                await operation
                raise
        finally:
            async with self.lock:
                self.closing.discard(user)

    async def finish_disconnect(self, user, session, *, allow_network=True):
        vault = session.vault if session else self.vault_factory(user)
        remote_revoked = False
        if session:
            if session.task and session.task is not asyncio.current_task():
                await asyncio.gather(session.task, return_exceptions=True)
            if session.health_task and session.health_task is not asyncio.current_task():
                await asyncio.gather(session.health_task, return_exceptions=True)
            if allow_network:
                async with self.lock:
                    try:
                        from app.runtime import mode

                        if await asyncio.to_thread(mode, user) != "local":
                            remote_revoked = bool(
                                await asyncio.wait_for(session.client.log_out(), timeout=10)
                            )
                    except Exception:
                        pass
        local_removed = await vault_call(vault.delete)
        if session:
            try:
                await session.client.disconnect()
            except Exception:
                pass
        return {
            "state": "disconnected",
            "local_removed": local_removed,
            "provider_revoked": remote_revoked,
        }

    async def close(self):
        async with self.lock:
            sessions = [self.detach_locked(user) for user in list(self.sessions)]
        for session in sessions:
            await self.finish_suspend(session)  # Keep the vault session for explicit restore.
