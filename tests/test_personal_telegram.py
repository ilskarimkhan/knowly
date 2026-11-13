"""Local personal-source lifecycle; provider and vault are synthetic."""

import asyncio
import hashlib
import importlib.util
import json
import logging
import os
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as BaseNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app import api_personal
from app.db import db
from app.main import app
from app.personal_telegram import PersonalTelegram


class SimpleNamespace(BaseNamespace):
    """Synthetic Telegram text messages have an explicit provider timestamp."""

    def __init__(self, **kwargs):
        if isinstance(kwargs.get("message"), str):
            kwargs.setdefault("date", datetime.now(timezone.utc))
        super().__init__(**kwargs)


class FakeVault:
    data = {}
    fail_save = False
    fail_delete = False

    def __init__(self, user):
        self.user = user

    def load(self):
        return self.data.get(self.user)

    def save(self, value):
        if self.fail_save:
            raise RuntimeError("vault unavailable")
        self.data[self.user] = value.copy()

    def delete(self):
        if self.fail_delete:
            return False
        self.data.pop(self.user, None)
        return True


class FakeQR:
    def __init__(self):
        self.url = "tg://login?token=synthetic-secret"
        self.expires = datetime.now(timezone.utc) + timedelta(seconds=30)
        self.started = asyncio.Event()
        self.result = asyncio.get_running_loop().create_future()

    async def wait(self):
        self.started.set()
        return await self.result


class FakeClient:
    def __init__(self, api_id, api_hash, session):
        self.session = SimpleNamespace(save=lambda: "synthetic-session")
        self.qrs = []
        self.handlers = []
        self.logout_calls = 0
        self.disconnected = False
        self.authorized = bool(session)
        self.identity = SimpleNamespace(id=8080)
        self.logout_error = False
        self.catch_up_calls = 0

    async def connect(self):
        return None

    def is_connected(self):
        return not self.disconnected

    async def qr_login(self):
        qr = FakeQR()
        self.qrs.append(qr)
        return qr

    async def is_user_authorized(self):
        return self.authorized

    async def catch_up(self):
        self.catch_up_calls += 1

    async def get_me(self):
        return self.identity

    async def sign_in(self, password):
        if password != "test-password":
            raise ValueError("provider internal message")
        return self.identity

    def add_event_handler(self, handler, event):
        self.handlers.append((handler, event))

    async def iter_dialogs(self, limit):
        for item in (SimpleNamespace(id=123, name="School"), SimpleNamespace(id=-456, name="Math")):
            yield item

    async def log_out(self):
        self.logout_calls += 1
        if self.logout_error:
            raise TimeoutError("unconfirmed")
        return True

    async def disconnect(self):
        self.disconnected = True


class PersonalTelegramTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        FakeVault.data, FakeVault.fail_save, FakeVault.fail_delete = {}, False, False
        self.tmp = tempfile.TemporaryDirectory()
        self.user, self.other = str(uuid4()), str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_PERSONAL_QR_EXPERIMENT": "1",
            },
            clear=True,
        )
        self.env.start()
        with db(write=True) as c:
            for user in (self.user, self.other):
                c.execute(
                    "INSERT INTO users VALUES(?,?)",
                    (user, hashlib.sha256(user.encode()).hexdigest()),
                )
                c.execute(
                    "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                    (user, "cloud", "adult", "KZ"),
                )
        self.clients = []

        def factory(*args):
            value = FakeClient(*args)
            self.clients.append(value)
            return value

        self.manager = PersonalTelegram(FakeVault, factory, lambda: ("new", "edit", "delete"))
        self.patch_manager = patch.object(api_personal, "manager", self.manager)
        self.patch_manager.start()
        peer = f"127.{int(self.user[:2], 16)}.{int(self.user[2:4], 16)}.{int(self.user[4:6], 16)}"
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=(peer, 2222)),
            base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + self.user},
        )
        self.path = "/api/personal/telegram"

    async def asyncTearDown(self):
        await self.manager.close()
        await self.client.aclose()
        self.patch_manager.stop()
        self.env.stop()
        self.tmp.cleanup()

    async def login(self):
        response = await self.client.post(
            self.path + "/login",
            json={
                "api_id": 123,
                "api_hash": "a" * 32,
                "acknowledges_personal_session": True,
                "acknowledges_no_ai_or_cloud_sync": True,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        qr = self.clients[-1].qrs[-1]
        self.assertTrue(qr.started.is_set())
        return qr

    async def authorized(self):
        qr = await self.login()
        qr.result.set_result(self.clients[-1].identity)
        await asyncio.wait_for(self.manager.sessions[self.user].task, 3)
        self.assertEqual((await self.client.get(self.path + "/status")).json()["state"], "ready")

    async def allow_selected_for_test(self):
        await self.manager.set_rules(
            self.user,
            [{"chat_id": "123", "topic": "study", "direction": "all", "match_all": True}],
        )

    async def test_duplicate_short_revision_remains_visible_without_refreshing_lifetime(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.allow_selected_for_test()
        await self.manager.monitoring(self.user, True)
        session = self.manager.sessions[self.user]
        now = datetime.now(timezone.utc)

        def event(value="задание", **changes):
            fields = {"id": 1, "message": value, "date": now, "edit_date": now, "out": False}
            fields.update(changes)
            return SimpleNamespace(chat_id=123, message=SimpleNamespace(**fields))

        await self.manager._event(self.user, session, event(), True)
        first = dict(session.events[0])
        data = (await self.client.get(self.path + "/events/index")).json()
        selection = {"buffer_id": data["buffer_id"], "sequence": data["items"][0]["sequence"]}
        await self.manager._event(self.user, session, event(), False)
        self.assertEqual(list(session.events), [first])
        preview = await self.client.post(self.path + "/events/preview", json=selection)
        self.assertEqual(preview.status_code, 200)
        self.assertNotIn("_outgoing", preview.json()["item"])
        self.assertNotIn(
            "_outgoing", (await self.client.get(self.path + "/events")).json()["items"][0]
        )
        self.assertEqual(session.edit_versions[("123", 1)], now)
        await self.manager._event(self.user, session, event("другой текст"), True)
        self.assertEqual(list(session.events), [])
        self.assertIsNone(session.edit_versions[("123", 1)])
        self.assertEqual(
            (await self.client.post(self.path + "/events/preview", json=selection)).status_code, 404
        )
        for ident, direction in ((2, None), (3, True)):
            await self.manager._event(self.user, session, event(id=ident, out=direction), True)
            first = dict(session.events[-1])
            await self.manager._event(self.user, session, event(id=ident, out=direction), False)
            self.assertEqual(session.events[-1], first)

    async def test_same_timestamp_never_bypasses_privacy_metadata_or_expiry(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.manager.set_rules(
            self.user,
            [
                {
                    "chat_id": "123",
                    "topic": "study",
                    "direction": "all",
                    "include": ["алгебра"],
                    "exclude": ["секрет"],
                }
            ],
        )
        await self.manager.monitoring(self.user, True)
        session = self.manager.sessions[self.user]
        now = datetime.now(timezone.utc)

        def event(ident, text="алгебра", **changes):
            fields = {"id": ident, "message": text, "date": now, "edit_date": now, "out": False}
            fields.update(changes)
            return SimpleNamespace(chat_id=123, message=SimpleNamespace(**fields))

        changes = [
            {"out": True},
            {"date": now - timedelta(seconds=1)},
            {"ttl_period": 10},
            {"media": object()},
            {"fwd_from": object()},
            {"noforwards": True},
        ]
        for ident, change in enumerate(changes, 1):
            await self.manager._event(self.user, session, event(ident), True)
            await self.manager._event(self.user, session, event(ident, **change), True)
            self.assertIsNone(session.edit_versions[("123", ident)])
            self.assertFalse(any(e["message_id"] == ident for e in session.events))
        await self.manager._event(self.user, session, event(10), True)
        await self.manager._event(self.user, session, event(10, "алгебра секрет"), True)
        self.assertIsNone(session.edit_versions[("123", 10)])
        long_text = "алгебра " + "x" * 2000
        await self.manager._event(self.user, session, event(11, long_text), True)
        await self.manager._event(self.user, session, event(11, long_text), True)
        self.assertIsNone(session.edit_versions[("123", 11)])
        await self.manager._event(self.user, session, event(12), True)
        session.events[-1]["_expires_at"] = 0

        class ExpiredMessage:
            id = 12
            date = now
            edit_date = now
            out = False

            @property
            def message(self):
                raise AssertionError("Expired message text must not be inspected")

        await self.manager._event(
            self.user, session, SimpleNamespace(chat_id=123, message=ExpiredMessage()), True
        )
        self.assertIsNone(session.edit_versions[("123", 12)])
        past = now - timedelta(hours=2)
        await self.manager._event(self.user, session, event(13, date=past), True)
        session.rules["123"]["max_age_hours"] = 1

        class ExpiredByRule:
            id = 13
            date = past
            edit_date = now
            out = False

            @property
            def message(self):
                raise AssertionError("Text outside the age rule must not be inspected")

        await self.manager._event(
            self.user, session, SimpleNamespace(chat_id=123, message=ExpiredByRule()), True
        )
        self.assertIsNone(session.edit_versions[("123", 13)])
        session.rules["123"]["max_age_hours"] = 24
        await self.manager._event(self.user, session, event(14), True)
        session.rules["123"]["exclude"].append("алгебра")
        await self.manager._event(self.user, session, event(14), True)
        self.assertIsNone(session.edit_versions[("123", 14)])
        self.assertFalse(any(e["message_id"] == 14 for e in session.events))
        session.rules["123"]["exclude"].remove("алгебра")
        await self.manager._event(self.user, session, event(15), True)
        await self.manager.monitoring(self.user, False)
        await self.manager.monitoring(self.user, True)
        await self.manager._event(self.user, session, event(15), True)
        self.assertIsNone(session.edit_versions[("123", 15)])
        self.assertEqual(list(session.events), [])

    @unittest.skipUnless(importlib.util.find_spec("telethon"), "Telethon is not installed")
    async def test_telethon_difference_new_message_preserves_edit_version(self):
        from telethon import events, types
        from telethon._updates.entitycache import EntityCache
        from telethon._updates.messagebox import ENTRY_ACCOUNT, MessageBox

        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.allow_selected_for_test()
        await self.manager.monitoring(self.user, True)
        session = self.manager.sessions[self.user]
        handler = dict((kind, handler) for handler, kind in self.clients[-1].handlers)["new"]
        now = datetime.now(timezone.utc)
        message = types.Message(
            id=17,
            peer_id=types.PeerUser(123),
            date=now,
            message="edited snapshot",
            edit_date=now,
            out=False,
        )
        state = types.updates.State(pts=1, qts=0, date=now, seq=1, unread_count=0)
        diff = types.updates.Difference(
            new_messages=[message],
            new_encrypted_messages=[],
            other_updates=[],
            chats=[],
            users=[],
            state=state,
        )
        updates, _, _ = MessageBox(
            logging.getLogger("synthetic-test"), getting_diff_for={ENTRY_ACCOUNT}
        ).apply_difference(diff, EntityCache())
        new_update = next(
            update for update in updates if isinstance(update, types.UpdateNewMessage)
        )
        incoming = events.NewMessage.build(new_update)
        self.assertEqual(incoming.chat_id, 123)
        await handler(incoming)
        await handler(
            SimpleNamespace(
                chat_id=123, message=SimpleNamespace(id=17, message="older original", out=False)
            )
        )
        self.assertEqual([entry["text"] for entry in session.events], ["edited snapshot"])
        self.assertTrue(session.events[0]["edited"])

    async def test_synthetic_catch_up_dispatch_respects_versions_deletions_and_permissions(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.manager.set_rules(
            self.user,
            [
                {
                    "chat_id": "123",
                    "topic": "study",
                    "include": ["алгебра"],
                    "exclude": ["секрет"],
                    "max_age_hours": 1,
                }
            ],
        )
        await self.manager.monitoring(self.user, True)
        await self.manager.monitoring(self.user, False)
        await self.manager.monitoring(self.user, True)
        client, session = self.clients[-1], self.manager.sessions[self.user]
        handlers = {kind: handler for handler, kind in client.handlers}
        path = self.path + "/catch-up"
        consent = {"acknowledges_account_wide": True, "acknowledges_unverified": True}
        response = await self.client.post(path, json=consent)
        self.assertEqual(response.json()["coverage"], "unverified")
        now = datetime.now(timezone.utc)

        def event(chat, ident, text, revision=None, date=None):
            return SimpleNamespace(
                chat_id=chat,
                message=SimpleNamespace(
                    id=ident, message=text, edit_date=revision, date=date or now, out=False
                ),
            )

        # Telethon's difference.new_messages can dispatch an already edited message as new.
        await handlers["new"](event(123, 1, "алгебра: новый срок", revision=now))
        await handlers["new"](event(123, 1, "алгебра: старый срок"))
        await handlers["edit"](
            event(123, 1, "алгебра: старая правка", revision=now - timedelta(seconds=1))
        )
        self.assertEqual([e["text"] for e in session.events], ["алгебра: новый срок"])
        self.assertTrue(session.events[0]["edited"])
        await handlers["delete"](SimpleNamespace(chat_id=123, deleted_ids=[1]))
        await handlers["new"](event(123, 1, "алгебра: поздний оригинал"))
        await handlers["new"](event(123, 2, "алгебра секрет"))
        await handlers["new"](event(123, 3, "алгебра устарела", date=now - timedelta(hours=2)))

        class Unselected:
            @property
            def message(self):
                raise AssertionError("Unselected chat text must not be read")

        await handlers["new"](SimpleNamespace(chat_id=-456, message=Unselected()))
        self.assertEqual(list(session.events), [])
        await handlers["new"](event(123, 4, "алгебра: подходящее"))
        self.assertEqual(len(session.events), 1)
        with patch("app.personal_telegram.check_network", side_effect=HTTPException(403)):
            await handlers["new"](event(123, 5, "алгебра: после отзыва"))
        self.assertFalse(session.monitoring)
        self.assertEqual(list(session.events), [])
        self.assertTrue(self.manager.status(self.user)["coverage_gap"])
        with db(read_only=True) as c:
            for table in ("messages", "documents", "jobs", "conversations"):
                self.assertEqual(c.execute("SELECT count(*) AS n FROM " + table).fetchone()["n"], 0)

    async def test_catch_up_requires_explicit_consent_gap_and_active_local_session(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.allow_selected_for_test()
        await self.manager.monitoring(self.user, True)
        path = self.path + "/catch-up"
        consent = {"acknowledges_account_wide": True, "acknowledges_unverified": True}
        self.assertEqual(
            (
                await self.client.post(path, json={**consent, "acknowledges_account_wide": False})
            ).status_code,
            422,
        )
        self.assertEqual(
            (
                await self.client.post(path, json={**consent, "acknowledges_unverified": 1})
            ).status_code,
            422,
        )
        self.assertEqual((await self.client.post(path, json=consent)).status_code, 409)
        self.assertEqual(self.clients[-1].catch_up_calls, 0)
        await self.manager.monitoring(self.user, False)
        self.assertEqual((await self.client.post(path, json=consent)).status_code, 409)
        await self.manager.monitoring(self.user, True)
        denied = await self.client.post(
            path, json=consent, headers={"Authorization": "Bearer " + self.other}
        )
        self.assertEqual(denied.status_code, 404)
        with patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}):
            self.assertEqual((await self.client.post(path, json=consent)).status_code, 403)
        with patch("app.personal_telegram.check_network", side_effect=HTTPException(403)):
            self.assertEqual((await self.client.post(path, json=consent)).status_code, 403)
        self.assertEqual(self.clients[-1].catch_up_calls, 0)
        await self.manager.monitoring(self.user, True)
        response = await self.client.post(path, json=consent)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            response.json(), {"status": "requested", "coverage": "unverified", "account_wide": True}
        )
        self.assertEqual(self.clients[-1].catch_up_calls, 1)
        self.assertEqual((await self.client.post(path, json=consent)).status_code, 429)
        self.assertTrue(self.manager.status(self.user)["coverage_gap"])

    async def test_catch_up_failure_does_not_retry_automatically(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.allow_selected_for_test()
        await self.manager.monitoring(self.user, True)
        await self.manager.monitoring(self.user, False)
        await self.manager.monitoring(self.user, True)
        client = self.clients[-1]

        async def fail():
            client.catch_up_calls += 1
            raise RuntimeError("provider details must not escape")

        client.catch_up = fail
        path = self.path + "/catch-up"
        consent = {"acknowledges_account_wide": True, "acknowledges_unverified": True}
        response = await self.client.post(path, json=consent)
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("provider details", response.text)
        self.assertEqual((await self.client.post(path, json=consent)).status_code, 429)
        self.assertEqual(client.catch_up_calls, 1)

    async def test_cancelled_catch_up_remains_rate_limited(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.allow_selected_for_test()
        await self.manager.monitoring(self.user, True)
        await self.manager.monitoring(self.user, False)
        await self.manager.monitoring(self.user, True)
        entered = asyncio.Event()

        async def waiting():
            entered.set()
            await asyncio.Event().wait()

        self.clients[-1].catch_up = waiting
        task = asyncio.create_task(self.manager.request_catch_up(self.user))
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        with self.assertRaises(HTTPException) as error:
            await self.manager.request_catch_up(self.user)
        self.assertEqual(error.exception.status_code, 429)

    async def test_gap_log_tracks_pauses_without_claiming_completeness(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.allow_selected_for_test()
        await self.manager.monitoring(self.user, True)
        session = self.manager.sessions[self.user]
        initial = self.manager.status(self.user)
        self.assertFalse(initial["coverage_gap"])
        self.assertEqual(initial["gap_log"]["prior_session_coverage"], "unknown")
        self.assertEqual(initial["gap_log"]["items"], [])
        await self.manager.monitoring(self.user, False)
        await self.manager.monitoring(self.user, False)
        gap = self.manager.status(self.user)["gap_log"]["items"][0]
        self.assertEqual(gap["reason"], "user_pause")
        self.assertIsNone(gap["resumed_at"])
        self.assertIsNotNone(datetime.fromisoformat(gap["detected_at"]).utcoffset())
        await self.manager.monitoring(self.user, True)
        snapshot = self.manager.status(self.user)["gap_log"]
        self.assertIsNotNone(snapshot["items"][0]["resumed_at"])
        snapshot["items"][0]["reason"] = "mutated"
        self.assertEqual(session.gaps[0]["reason"], "user_pause")
        self.clients[-1].disconnected = True
        self.manager.status(self.user)
        self.assertEqual(
            self.manager.status(self.user)["gap_log"]["items"][-1]["reason"], "connection_lost"
        )
        self.clients[-1].disconnected = False
        await self.manager.monitoring(self.user, True)
        for _ in range(10):
            await self.manager.monitoring(self.user, False)
            await self.manager.monitoring(self.user, True)
        data = (await self.client.get(self.path + "/events/index")).json()
        self.assertEqual(len(data["gap_log"]["items"]), 10)
        self.assertEqual(data["gap_log"]["omitted"], 2)
        self.assertEqual(data["coverage"], "live_best_effort_no_history_or_gap_reconciliation")
        await self.manager.select(self.user, ["123"])
        changed = self.manager.status(self.user)["gap_log"]["items"][-1]
        self.assertEqual(changed["reason"], "selection_changed")
        self.assertIsNone(changed["resumed_at"])

    async def test_source_age_expiration_and_gap_are_visible(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.manager.set_rules(
            self.user,
            [
                {
                    "chat_id": "123",
                    "topic": "study",
                    "direction": "all",
                    "match_all": True,
                    "max_age_hours": 1,
                }
            ],
        )
        await self.manager.monitoring(self.user, True)
        session = self.manager.sessions[self.user]
        now = datetime.now(timezone.utc)

        def event(ident, date):
            return SimpleNamespace(
                chat_id=123, message=SimpleNamespace(id=ident, message="тест", date=date)
            )

        for ident, date in [
            (1, now - timedelta(hours=2)),
            (2, now + timedelta(minutes=5)),
            (3, None),
            (4, now.replace(tzinfo=None)),
        ]:
            await self.manager._event(self.user, session, event(ident, date), False)

        class OldMessage:
            id = 6
            date = now - timedelta(hours=2)

            @property
            def message(self):
                raise AssertionError("Old message text must not be inspected")

        await self.manager._event(
            self.user, session, SimpleNamespace(chat_id=123, message=OldMessage()), False
        )
        self.assertEqual(session.stale_rejected, 5)
        self.assertEqual(list(session.events), [])
        await self.manager._event(self.user, session, event(5, now - timedelta(minutes=30)), False)
        data = (await self.client.get(self.path + "/events/index")).json()
        self.assertEqual(len(data["items"]), 1)
        self.assertIn("source_time", data["items"][0])
        selected = {"buffer_id": data["buffer_id"], "sequence": data["items"][0]["sequence"]}
        self.assertNotIn(
            "_expires_at",
            (await self.client.post(self.path + "/events/preview", json=selected)).json()["item"],
        )
        session.events[0]["_expires_at"] = 0
        self.assertEqual(
            (await self.client.post(self.path + "/events/preview", json=selected)).status_code, 404
        )
        self.assertEqual(self.manager.status(self.user)["expired"], 1)
        await self.manager.monitoring(self.user, False)
        await self.manager.monitoring(self.user, True)
        self.assertTrue(self.manager.status(self.user)["coverage_gap"])

    async def test_duplicate_originals_preserve_only_unambiguous_live_snapshots(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.allow_selected_for_test()
        await self.manager.monitoring(self.user, True)
        session = self.manager.sessions[self.user]
        now = datetime.now(timezone.utc)

        def event(ident, **changes):
            message = {"id": ident, "message": "задание", "date": now, "out": False}
            return SimpleNamespace(chat_id=123, message=SimpleNamespace(**(message | changes)))

        first = event(1)
        await self.manager._event(self.user, session, first, False)
        original = dict(session.events[0])
        await self.manager._event(self.user, session, event(1), False)
        self.assertEqual(list(session.events), [original])
        self.assertEqual(session.sequence, 1)
        preview = {"buffer_id": session.buffer_id, "sequence": original["sequence"]}

        await self.manager._event(self.user, session, event(1, message="подмена"), False)
        self.assertEqual(list(session.events), [])
        self.assertEqual(
            (await self.client.post(self.path + "/events/preview", json=preview)).status_code, 404
        )
        # Neither replaying the original nor a later edit can restore ambiguous data.
        await self.manager._event(self.user, session, first, False)
        await self.manager._event(
            self.user, session, event(1, edit_date=now + timedelta(seconds=1)), True
        )
        self.assertEqual(list(session.events), [])

        for ident, change in enumerate(
            [
                {"media": object()},
                {"ttl_period": 1},
                {"fwd_from": object()},
                {"noforwards": True},
                {"out": True},
                {"date": now - timedelta(seconds=1)},
                {"message": "x" * 2001},
            ],
            start=2,
        ):
            with self.subTest(change=change):
                await self.manager._event(self.user, session, event(ident), False)
                await self.manager._event(self.user, session, event(ident, **change), False)
                await self.manager._event(self.user, session, event(ident), False)
                self.assertNotIn(ident, [item["message_id"] for item in session.events])
                self.assertIsNone(session.edit_versions[("123", ident)])

        await self.manager._event(self.user, session, event(20, message="x" * 2001), False)
        await self.manager._event(self.user, session, event(20, message="x" * 2001), False)
        self.assertNotIn(20, [item["message_id"] for item in session.events])

        await self.manager._event(self.user, session, event(21), False)
        session.events[-1]["_expires_at"] = 0
        await self.manager._event(self.user, session, event(21), False)
        self.assertNotIn(21, [item["message_id"] for item in session.events])
        self.assertIsNone(session.edit_versions[("123", 21)])

        await self.manager._event(self.user, session, event(22), False)
        session.edit_versions = {("123", ident): None for ident in range(1000, 2000)}
        await self.manager._event(self.user, session, event(22, message="подмена"), False)
        self.assertFalse(session.monitoring)
        self.assertTrue(session.ordering_guard_full)
        self.assertEqual(list(session.events), [])

    async def test_out_of_order_deletions_and_edits_do_not_restore_stale_text(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123", "-456"])
        await self.manager.set_rules(
            self.user,
            [
                {"chat_id": "123", "topic": "study", "direction": "all", "match_all": True},
                {"chat_id": "-456", "topic": "study", "direction": "all", "match_all": True},
            ],
        )
        await self.manager.monitoring(self.user, True)
        session = self.manager.sessions[self.user]
        now = datetime.now(timezone.utc)

        def event(chat, ident, text, edited_at=None):
            return SimpleNamespace(
                chat_id=chat, message=SimpleNamespace(id=ident, message=text, edit_date=edited_at)
            )

        await self.manager._deleted(
            self.user, session, SimpleNamespace(chat_id=123, deleted_ids=[1])
        )
        await self.manager._event(self.user, session, event(123, 1, "late original"), False)
        await self.manager._event(self.user, session, event(123, 1, "late edit", now), True)
        self.assertEqual(list(session.events), [])
        await self.manager._event(self.user, session, event(123, 2, "first"), False)
        await self.manager._event(self.user, session, event(123, 2, "new edit", now), True)
        await self.manager._event(self.user, session, event(123, 2, "late original"), False)
        await self.manager._event(
            self.user, session, event(123, 2, "older edit", now - timedelta(seconds=1)), True
        )
        self.assertEqual([e["text"] for e in session.events], ["new edit"])
        await self.manager._event(self.user, session, event(123, 2, "ambiguous", now), True)
        self.assertEqual(list(session.events), [])
        await self.manager._event(
            self.user, session, event(123, 2, "later", now + timedelta(seconds=1)), True
        )
        self.assertEqual(list(session.events), [])
        await self.manager._event(self.user, session, event(-456, 3, "other chat"), False)
        await self.manager._deleted(
            self.user, session, SimpleNamespace(chat_id=None, deleted_ids=[3])
        )
        await self.manager._event(self.user, session, event(123, 3, "ambiguous peer"), False)
        self.assertEqual(list(session.events), [])

    async def test_ordering_guard_limit_pauses_and_refuses_resume(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.allow_selected_for_test()
        await self.manager.monitoring(self.user, True)
        session = self.manager.sessions[self.user]
        session.deleted = {("123", i) for i in range(1, 1001)}
        await self.manager._deleted(
            self.user, session, SimpleNamespace(chat_id=123, deleted_ids=[1001])
        )
        self.assertFalse(session.monitoring)
        self.assertEqual(session.error, "ordering_guard_full")
        self.assertEqual(list(session.events), [])
        with self.assertRaises(HTTPException) as error:
            await self.manager.monitoring(self.user, True)
        self.assertEqual(error.exception.status_code, 409)

    async def test_legacy_session_cannot_monitor_without_explicit_rules(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.manager.close()
        FakeVault.data[self.user].pop("rules", None)  # Legacy saved sessions have no rules key.
        await self.manager.restore(self.user)
        status = self.manager.status(self.user)
        self.assertFalse(status["rules_ready"])
        with self.assertRaises(HTTPException) as error:
            await self.manager.monitoring(self.user, True)
        self.assertEqual(error.exception.status_code, 409)
        session = self.manager.sessions[self.user]
        session.monitoring = True  # A legacy or corrupted runtime must also fail closed.
        await self.manager._event(
            self.user, session, SimpleNamespace(chat_id=123, message=object()), False
        )
        self.assertFalse(session.monitoring)
        self.assertEqual(list(session.events), [])
        await self.allow_selected_for_test()
        self.assertTrue((await self.manager.monitoring(self.user, True))["monitoring"])

    async def test_search_only_current_permitted_buffer_without_text_or_network(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123", "-456"])
        await self.manager.set_rules(
            self.user,
            [
                {
                    "chat_id": "123",
                    "topic": "study",
                    "direction": "all",
                    "match_all": True,
                    "exclude": ["секрет"],
                },
                {"chat_id": "-456", "topic": "work", "direction": "all", "match_all": True},
            ],
        )
        await self.manager.monitoring(self.user, True)
        session = self.manager.sessions[self.user]
        now = datetime.now(timezone.utc)

        async def send(chat, ident, text, date=now):
            message = SimpleNamespace(id=ident, message=text, date=date)
            await self.manager._event(
                self.user, session, SimpleNamespace(chat_id=chat, message=message), False
            )

        await send(123, 1, "Алгебра: домашнее задание")
        await send(-456, 2, "АЛГЕБРА на работе")
        await send(123, 3, "секрет алгебра")
        await send(123, 4, "алгебра старая", date=now - timedelta(days=2))
        await send(123, 5, "x" * 2000 + " алгебра")
        path = self.path + "/events/search"
        response = await self.client.post(path, json={"query": "  алгебра ", "topic": "study"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        data = response.json()
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(data["items"][0]["chat_id"], "123")
        self.assertNotIn("Алгебра", response.text)
        self.assertNotIn("алгебра", response.text)
        self.assertNotIn("message_id", response.text)
        self.assertEqual(
            len((await self.client.post(path, json={"query": "АЛГЕБРА"})).json()["items"]), 2
        )
        self.assertEqual(
            len(
                (await self.client.post(path, json={"query": "алгебра", "chat_id": "-456"})).json()[
                    "items"
                ]
            ),
            1,
        )
        self.assertEqual(
            (await self.client.post(path, json={"query": "алгебра", "chat_id": "777"})).status_code,
            422,
        )
        for query in ("", " ", "x", "x" * 121, "bad\nquery"):
            self.assertEqual((await self.client.post(path, json={"query": query})).status_code, 422)
        self.assertEqual(
            (
                await self.client.post(
                    path,
                    json={"query": "алгебра"},
                    headers={"Authorization": "Bearer " + self.other},
                )
            ).status_code,
            404,
        )

        body = {"buffer_id": data["buffer_id"], "sequence": data["items"][0]["sequence"]}
        await self.manager.dismiss(self.user, **body)
        self.assertEqual(
            (await self.client.post(path, json={"query": "алгебра", "topic": "study"})).json()[
                "items"
            ],
            [],
        )
        for event in session.events:
            if event["chat_id"] == "-456":
                event["_expires_at"] = 0
        self.assertEqual(
            (await self.client.post(path, json={"query": "алгебра"})).json()["items"], []
        )
        with patch("app.personal_telegram.check_network", side_effect=HTTPException(403)):
            self.assertEqual(
                (await self.client.post(path, json={"query": "алгебра"})).status_code, 403
            )
        self.assertFalse(session.monitoring)

    @unittest.skipUnless(importlib.util.find_spec("telethon"), "Telethon is not installed")
    async def test_index_context_only_links_allowed_live_in_chat_snapshots(self):
        from telethon.tl.types import MessageReplyHeader, PeerChannel

        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123", "-456"])
        await self.manager.set_rules(
            self.user,
            [
                {
                    "chat_id": chat,
                    "topic": "study",
                    "direction": "all",
                    "match_all": True,
                    "exclude": ["секрет"],
                }
                for chat in ("123", "-456")
            ],
        )
        await self.manager.monitoring(self.user, True)
        session = self.manager.sessions[self.user]
        now = datetime.now(timezone.utc)

        async def send(chat, ident, text, header=None, at=now):
            message = SimpleNamespace(id=ident, message=text, date=at, reply_to=header)
            await self.manager._event(
                self.user, session, SimpleNamespace(chat_id=chat, message=message), False
            )

        await send(123, 1, "родитель")
        await send(123, 2, "ответ", MessageReplyHeader(reply_to_msg_id=1))
        await send(
            123,
            3,
            "другой чат",
            MessageReplyHeader(reply_to_msg_id=1, reply_to_peer_id=PeerChannel(42)),
        )
        await send(
            123, 4, "отложенный", MessageReplyHeader(reply_to_msg_id=1, reply_to_scheduled=True)
        )
        await send(123, 5, "секретный родитель")
        await send(123, 6, "нет разрешённого родителя", MessageReplyHeader(reply_to_msg_id=5))
        await send(-456, 7, "родитель только в другом чате")
        await send(123, 8, "чужой номер", MessageReplyHeader(reply_to_msg_id=7))
        await send(123, 9, "поздний родитель", at=now)
        await send(
            123,
            10,
            "ранний ответ",
            MessageReplyHeader(reply_to_msg_id=9),
            at=now - timedelta(seconds=1),
        )
        data = (await self.client.get(self.path + "/events/index")).json()
        self.assertEqual(len(data["items"]), 9)
        parent, child = data["items"][:2]
        self.assertEqual(child["reply_to_sequence"], parent["sequence"])
        self.assertTrue(all("reply_to_sequence" not in x for x in data["items"][2:]))
        search = (
            await self.client.post(self.path + "/events/search", json={"query": "ответ"})
        ).json()
        found = next(item for item in search["items"] if item["sequence"] == child["sequence"])
        self.assertEqual(found["reply_to_sequence"], parent["sequence"])
        self.assertNotIn("text", found)
        context_body = {
            "buffer_id": data["buffer_id"],
            "sequence": child["sequence"],
            "context_sequence": parent["sequence"],
        }
        context = await self.client.post(self.path + "/events/context", json=context_body)
        self.assertEqual(context.status_code, 200, context.text)
        self.assertEqual(context.headers["cache-control"], "no-store")
        self.assertEqual(context.json()["item"]["text"], "родитель")
        self.assertNotIn("_reply_to_id", context.json()["item"])
        await send(123, 12, "временный ответ", MessageReplyHeader(reply_to_msg_id=1))
        expiring = session.events[-1]
        expiring["_expires_at"] = 0
        self.assertEqual(
            (
                await self.client.post(
                    self.path + "/events/context",
                    json={**context_body, "sequence": expiring["sequence"]},
                )
            ).status_code,
            404,
        )
        foreign_parent = next(item for item in data["items"] if item["chat_id"] == "-456")
        self.assertEqual(
            (
                await self.client.post(
                    self.path + "/events/context",
                    json={**context_body, "context_sequence": foreign_parent["sequence"]},
                )
            ).status_code,
            404,
        )
        self.assertEqual(
            (
                await self.client.post(
                    self.path + "/events/context", json={**context_body, "buffer_id": "f" * 32}
                )
            ).status_code,
            409,
        )
        self.assertEqual(
            (
                await self.client.post(
                    self.path + "/events/context",
                    json=context_body,
                    headers={"Authorization": "Bearer " + self.other},
                )
            ).status_code,
            404,
        )
        raw = (await self.client.get(self.path + "/events")).json()
        self.assertTrue(all("_reply_to_id" not in item for item in raw["items"]))
        body = {"buffer_id": data["buffer_id"], "sequence": child["sequence"]}
        self.assertNotIn(
            "_reply_to_id",
            (await self.client.post(self.path + "/events/preview", json=body)).json()["item"],
        )

        # An indistinguishable replay with a changed reference is hidden.
        await send(123, 2, "ответ")
        self.assertEqual(
            (await self.client.post(self.path + "/events/preview", json=body)).status_code, 404
        )
        self.assertEqual(
            (await self.client.post(self.path + "/events/context", json=context_body)).status_code,
            404,
        )

        # Removing a parent invalidates the relationship without fetching history.
        await send(123, 11, "другой ответ", MessageReplyHeader(reply_to_msg_id=1))
        new_child = (await self.client.get(self.path + "/events/index")).json()["items"][-1]
        new_context = {**context_body, "sequence": new_child["sequence"]}
        self.assertEqual(
            (await self.client.post(self.path + "/events/context", json=new_context)).status_code,
            200,
        )
        await self.manager.dismiss(self.user, session.buffer_id, parent["sequence"])
        self.assertEqual(
            (await self.client.post(self.path + "/events/context", json=new_context)).status_code,
            404,
        )
        after = (await self.client.get(self.path + "/events/index")).json()
        self.assertTrue(all("reply_to_sequence" not in item for item in after["items"]))
        with patch("app.personal_telegram.check_network", side_effect=HTTPException(403)):
            self.assertEqual(
                (
                    await self.client.post(self.path + "/events/context", json=new_context)
                ).status_code,
                403,
            )
        self.assertFalse(session.monitoring)

    @unittest.skipUnless(importlib.util.find_spec("telethon"), "Telethon is not installed")
    async def test_contextual_review_uses_only_current_allowed_local_snapshots(self):
        from telethon.tl.types import MessageReplyHeader

        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.manager.set_rules(
            self.user,
            [
                {
                    "chat_id": "123",
                    "topic": "study",
                    "direction": "all",
                    "include": ["алгебра"],
                    "exclude": ["секрет"],
                    "review_unmatched": True,
                }
            ],
        )
        await self.manager.monitoring(self.user, True)
        session = self.manager.sessions[self.user]
        now = datetime.now(timezone.utc)

        async def send(ident, value, reply=None, outgoing=False):
            message = SimpleNamespace(
                id=ident,
                message=value,
                date=now,
                out=outgoing,
                reply_to=MessageReplyHeader(reply_to_msg_id=reply) if reply else None,
            )
            await self.manager._event(
                self.user, session, SimpleNamespace(chat_id=123, message=message), False
            )

        await send(1, "алгебра: задание")
        await send(2, "напомни пожалуйста", reply=1)
        await send(3, "алгебра: задание")
        await send(4, "алгебра " + "x" * 2000)
        await send(5, "алгебра направление неизвестно", outgoing=None)
        await send(6, "секрет алгебра")
        response = await self.client.get(self.path + "/events/index")
        self.assertEqual(response.status_code, 200, response.text)
        items = response.json()["items"]
        self.assertEqual(len(items), 5)
        first, child, repeat, truncated, unknown = items
        self.assertEqual(child["contextual_hint"]["priority"], "normal")
        self.assertIn("reply_to_matching_message", child["contextual_hint"]["reasons"])
        self.assertEqual(child["reply_to_sequence"], first["sequence"])
        self.assertEqual(repeat["contextual_hint"]["priority"], "low")
        self.assertNotIn("contextual_hint", truncated)
        self.assertNotIn("contextual_hint", unknown)
        self.assertNotIn("напомни", response.text)
        self.assertTrue(all("text" not in item and "message_id" not in item for item in items))
        found = await self.client.post(self.path + "/events/search", json={"query": "напомни"})
        self.assertEqual(found.json()["items"][0]["contextual_hint"], child["contextual_hint"])

        await self.manager.dismiss(self.user, session.buffer_id, first["sequence"])
        changed = (await self.client.get(self.path + "/events/index")).json()["items"]
        self.assertEqual(changed[0]["contextual_hint"]["priority"], "unmatched")
        self.assertNotIn("reply_to_sequence", changed[0])
        self.assertEqual(changed[1]["contextual_hint"]["priority"], "normal")

    async def test_index_hints_are_local_bounded_and_never_hide_messages(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123", "-456"])
        await self.manager.set_rules(
            self.user,
            [
                {
                    "chat_id": chat,
                    "topic": "study",
                    "direction": "all",
                    "match_all": True,
                    "exclude": ["секрет"],
                }
                for chat in ("123", "-456")
            ],
        )
        await self.manager.monitoring(self.user, True)
        session = self.manager.sessions[self.user]
        now = datetime.now(timezone.utc)

        async def send(chat, ident, value):
            message = SimpleNamespace(id=ident, message=value, date=now)
            await self.manager._event(
                self.user, session, SimpleNamespace(chat_id=chat, message=message), False
            )

        await send(123, 1, "Задание на завтра")
        await send(123, 2, " задание   НА завтра ")
        await send(123, 3, "Да!")
        await send(-456, 4, "Задание на завтра")
        await send(123, 5, "д" * 2001)
        await send(123, 6, "д" * 2001)
        await send(123, 7, "секретная информация")
        response = await self.client.get(self.path + "/events/index")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        data = response.json()
        self.assertEqual(len(data["items"]), 6)
        self.assertNotIn("Задание на завтра", response.text)
        self.assertTrue(
            all("text" not in item and "message_id" not in item for item in data["items"])
        )
        first, second, short, other, long1, long2 = data["items"]
        self.assertNotIn("review_hints", first)
        self.assertEqual(second["review_hints"], ["repeated_text"])
        self.assertEqual(short["review_hints"], ["short_reply"])
        for item in (other, long1, long2):
            self.assertNotIn("review_hints", item)

        # A dismissed/expired prior snapshot is not used for later hints.
        await self.manager.dismiss(self.user, session.buffer_id, first["sequence"])
        data = (await self.client.get(self.path + "/events/index")).json()
        self.assertNotIn("review_hints", data["items"][0])
        short_event = next(e for e in session.events if e["sequence"] == short["sequence"])
        short_event["_expires_at"] = 0
        data = (await self.client.get(self.path + "/events/index")).json()
        self.assertNotIn(short["sequence"], [item["sequence"] for item in data["items"]])

    async def test_dismiss_is_local_idempotent_and_rejects_old_buffer_after_restore(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.allow_selected_for_test()
        await self.manager.monitoring(self.user, True)

        def event(ident, value, edited=False):
            return SimpleNamespace(
                chat_id=123,
                message=SimpleNamespace(
                    id=ident,
                    message=value,
                    edit_date=datetime.now(timezone.utc) if edited else None,
                ),
            )

        session = self.manager.sessions[self.user]
        await self.manager._event(self.user, session, event(1, "first"), False)
        await self.manager._event(self.user, session, event(2, "second"), False)
        initial = await self.client.get(self.path + "/events")
        self.assertEqual(initial.headers["cache-control"], "no-store")
        data = initial.json()
        body = {"buffer_id": data["buffer_id"], "sequence": data["items"][0]["sequence"]}
        path = self.path + "/events/dismiss"
        self.assertEqual(
            (await self.client.post(path, json={**body, "sequence": True})).status_code, 422
        )
        self.assertEqual(
            (
                await self.client.post(
                    path, json=body, headers={"Authorization": "Bearer " + self.other}
                )
            ).status_code,
            404,
        )
        removed = await self.client.post(path, json=body)
        self.assertEqual(removed.json(), {"removed": True})
        self.assertEqual(removed.headers["cache-control"], "no-store")
        self.assertEqual((await self.client.post(path, json=body)).json(), {"removed": False})
        # A removed event stays hidden for the session, including new edits.
        await self.manager._event(self.user, session, event(1, "first replay"), False)
        await self.manager._event(self.user, session, event(1, "first edit", edited=True), True)
        self.assertEqual(
            [x["text"] for x in (await self.client.get(self.path + "/events")).json()["items"]],
            ["second"],
        )

        # An edit has a new sequence; a stale selection cannot hide it.
        second_body = {"buffer_id": data["buffer_id"], "sequence": data["items"][1]["sequence"]}
        await self.manager._event(self.user, session, event(2, "second edited", edited=True), True)
        self.assertEqual(
            (await self.client.post(path, json=second_body)).json(), {"removed": False}
        )
        self.assertEqual(
            (await self.client.get(self.path + "/events")).json()["items"][0]["text"],
            "second edited",
        )

        await self.manager.monitoring(self.user, False)
        await self.allow_selected_for_test()
        await self.manager.monitoring(self.user, True)
        await self.manager._event(self.user, session, event(1, "after pause"), False)
        self.assertEqual((await self.client.get(self.path + "/events")).json()["items"], [])

        await self.manager.close()
        await self.manager.restore(self.user)
        await self.manager.monitoring(self.user, True)
        await self.manager._event(
            self.user, self.manager.sessions[self.user], event(1, "new session"), False
        )
        self.assertEqual((await self.client.post(path, json=body)).status_code, 409)
        self.assertEqual(
            (await self.client.post(self.path + "/events/preview", json=body)).status_code, 409
        )
        self.assertEqual(
            (await self.client.get(self.path + "/events")).json()["items"][0]["text"], "new session"
        )
        with db(read_only=True) as c:
            for table in ("messages", "documents", "jobs", "conversations"):
                self.assertEqual(c.execute("SELECT count(*) AS n FROM " + table).fetchone()["n"], 0)

    async def test_dismiss_is_scoped_to_chat_and_guard_exhaustion_pauses(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123", "-456"])
        await self.manager.set_rules(
            self.user,
            [
                {"chat_id": chat, "topic": "study", "direction": "all", "match_all": True}
                for chat in ("123", "-456")
            ],
        )
        await self.manager.monitoring(self.user, True)
        session = self.manager.sessions[self.user]
        now = datetime.now(timezone.utc)

        def event(chat, ident, text):
            return SimpleNamespace(
                chat_id=chat, message=SimpleNamespace(id=ident, message=text, date=now)
            )

        await self.manager._event(self.user, session, event(123, 1, "one"), False)
        first = {"buffer_id": session.buffer_id, "sequence": session.events[0]["sequence"]}
        self.assertEqual(await self.manager.dismiss(self.user, **first), {"removed": True})
        await self.manager._event(self.user, session, event(-456, 1, "other chat"), False)
        self.assertEqual([item["text"] for item in session.events], ["other chat"])

        session.deleted = {("123", ident) for ident in range(1000, 2000)}
        second = {"buffer_id": session.buffer_id, "sequence": session.events[0]["sequence"]}
        self.assertEqual(
            await self.manager.dismiss(self.user, **second),
            {"removed": True, "monitoring_paused": True},
        )
        self.assertFalse(session.monitoring)
        self.assertTrue(session.ordering_guard_full)
        self.assertEqual(list(session.events), [])
        with self.assertRaises(HTTPException) as error:
            await self.manager.monitoring(self.user, True)
        self.assertEqual(error.exception.status_code, 409)

    async def test_index_and_preview_are_selected_local_and_recheck_access(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.allow_selected_for_test()
        await self.manager.monitoring(self.user, True)
        session = self.manager.sessions[self.user]
        first = SimpleNamespace(chat_id=123, message=SimpleNamespace(id=1, message="private first"))
        second = SimpleNamespace(
            chat_id=123, message=SimpleNamespace(id=2, message="private second")
        )
        await self.manager._event(self.user, session, first, False)
        await self.manager._event(self.user, session, second, False)
        index = await self.client.get(self.path + "/events/index")
        self.assertEqual(index.status_code, 200)
        self.assertEqual(index.headers["cache-control"], "no-store")
        self.assertNotIn("private first", index.text)
        self.assertNotIn("private second", index.text)
        data = index.json()
        self.assertEqual(len(data["items"]), 2)
        body = {"buffer_id": data["buffer_id"], "sequence": data["items"][0]["sequence"]}
        path = self.path + "/events/preview"
        preview = await self.client.post(path, json=body)
        self.assertEqual(preview.headers["cache-control"], "no-store")
        self.assertEqual(preview.json()["item"]["text"], "private first")
        self.assertNotIn("private second", preview.text)
        self.assertEqual(
            (
                await self.client.post(
                    path, json=body, headers={"Authorization": "Bearer " + self.other}
                )
            ).status_code,
            404,
        )

        await self.manager._event(self.user, session, first, True)
        self.assertEqual((await self.client.post(path, json=body)).status_code, 404)
        latest = (await self.client.get(self.path + "/events/index")).json()
        current = {"buffer_id": latest["buffer_id"], "sequence": latest["items"][-1]["sequence"]}
        with db(write=True) as c:
            c.execute(
                "UPDATE runtime_preferences SET age_group='minor' WHERE user_id=?", (self.user,)
            )
        blocked = await self.client.post(path, json=current)
        self.assertEqual(blocked.status_code, 403)
        self.assertNotIn("private first", blocked.text)
        self.assertFalse(session.monitoring)
        self.assertEqual(list(session.events), [])

    async def test_local_guard_and_no_insecure_vault_fallback(self):
        with patch.dict(os.environ, {"KNOWLY_PERSONAL_QR_EXPERIMENT": "0"}):
            self.assertEqual((await self.client.get(self.path + "/status")).status_code, 404)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("192.0.2.10", 111)),
            base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + self.user},
        ) as remote:
            self.assertEqual((await remote.get(self.path + "/status")).status_code, 403)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 111)),
            base_url="http://0.0.0.0",
            headers={"Authorization": "Bearer " + self.user},
        ) as exposed:
            self.assertEqual((await exposed.get(self.path + "/status")).status_code, 403)
        self.assertEqual(
            (
                await self.client.get(
                    self.path + "/status", headers={"Authorization": "Bearer wrong"}
                )
            ).status_code,
            401,
        )
        from app.personal_telegram import OSVault

        fake_keyring = SimpleNamespace(get_keyring=lambda: object())
        with patch.dict("sys.modules", {"keyring": fake_keyring}), self.assertRaises(HTTPException):
            OSVault(self.user)

    async def test_minor_or_unknown_profile_cannot_connect(self):
        with db(write=True) as c:
            c.execute(
                "UPDATE runtime_preferences SET age_group='minor' WHERE user_id=?", (self.user,)
            )
        response = await self.client.post(
            self.path + "/login",
            json={
                "api_id": 123,
                "api_hash": "a" * 32,
                "acknowledges_personal_session": True,
                "acknowledges_no_ai_or_cloud_sync": True,
            },
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.clients, [])

    async def test_real_telethon_uses_memory_session_without_connecting(self):
        try:
            from telethon.sessions import StringSession
        except ImportError:
            self.skipTest("telethon is not installed")

        from app.personal_telegram import default_client

        client = default_client(123, "a" * 32, None)
        self.assertIsInstance(client.session, StringSession)
        self.assertFalse(client.session.save_entities)
        self.assertFalse(client.is_connected())

    async def test_qr_matrix_is_local_private_and_does_not_return_login_uri(self):
        try:
            import qrcode  # noqa: F401
        except ImportError:
            self.skipTest("Optional personal Telegram dependency qrcode not installed")
        await self.login()
        result = await self.client.get(self.path + "/qr/matrix")
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertNotIn("synthetic-secret", result.text)
        matrix = result.json()["matrix"]
        self.assertGreaterEqual(len(matrix), 21)
        self.assertTrue(all(len(row) == len(matrix) for row in matrix))
        self.assertTrue(all(type(cell) is bool for row in matrix for cell in row))
        self.manager.sessions[self.user].uri = "https://example.org/?token=not-telegram"
        self.assertEqual((await self.client.get(self.path + "/qr/matrix")).status_code, 502)
        self.manager.sessions[self.user].expires = 0
        self.assertEqual((await self.client.get(self.path + "/qr/matrix")).status_code, 409)

    async def test_qr_selection_filter_pause_and_delete(self):
        qr = await self.login()
        self.assertNotIn(
            "synthetic-secret", json.dumps((await self.client.get(self.path + "/status")).json())
        )
        qr.result.set_result(self.clients[-1].identity)
        await asyncio.wait_for(self.manager.sessions[self.user].task, 3)
        self.assertEqual(FakeVault.data[self.user]["session"], "synthetic-session")
        chats = await self.client.get(self.path + "/chats")
        self.assertEqual({i["id"] for i in chats.json()["items"]}, {"123", "-456"})
        self.assertEqual(
            (await self.client.put(self.path + "/chats", json={"chat_ids": ["777"]})).status_code,
            422,
        )
        self.assertEqual(
            (await self.client.put(self.path + "/chats", json={"chat_ids": ["123"]})).status_code,
            200,
        )
        self.assertEqual(
            (await self.client.put(self.path + "/monitoring", json={"enabled": True})).status_code,
            422,
        )
        await self.allow_selected_for_test()
        self.assertEqual(
            (
                await self.client.put(
                    self.path + "/monitoring",
                    json={"enabled": True, "acknowledges_rights_and_platform_terms": True},
                )
            ).status_code,
            200,
        )
        session = self.manager.sessions[self.user]

        class Forbidden:
            @property
            def message(self):
                raise AssertionError("Unselected contents must not be inspected")

        await self.manager._event(
            self.user, session, SimpleNamespace(chat_id=-456, message=Forbidden()), False
        )

        source_time = datetime.now(timezone.utc)

        def event(chat, text, ident=9, **kwargs):
            return SimpleNamespace(
                chat_id=chat,
                message=SimpleNamespace(
                    id=ident,
                    message=text,
                    date=source_time,
                    media=kwargs.get("media"),
                    ttl_period=kwargs.get("ttl"),
                    fwd_from=kwargs.get("forward"),
                    edit_date=datetime.now(timezone.utc) if kwargs.get("edited") else None,
                ),
            )

        await self.manager._event(self.user, session, event(123, "selected"), False)
        await self.manager._event(self.user, session, event(123, "selected"), False)
        await self.manager._event(
            self.user, session, event(123, "media", ident=11, media=True), False
        )
        await self.manager._event(self.user, session, event(123, "secret", ident=12, ttl=5), False)
        self.assertEqual(
            [e["text"] for e in (await self.client.get(self.path + "/events")).json()["items"]],
            ["selected"],
        )
        await self.manager._event(self.user, session, event(123, "x" * 2001, ident=10), False)
        self.assertTrue(
            (await self.client.get(self.path + "/events")).json()["items"][-1]["truncated"]
        )
        await self.manager._deleted(
            self.user, session, SimpleNamespace(chat_id=123, deleted_ids=[10])
        )
        await self.manager._event(self.user, session, event(123, "edited", edited=True), True)
        self.assertEqual(
            (await self.client.get(self.path + "/events")).json()["items"][0]["text"], "edited"
        )
        await self.manager._event(
            self.user, session, event(123, "unsupported", media=True, edited=True), True
        )
        self.assertEqual((await self.client.get(self.path + "/events")).json()["items"], [])
        await self.manager._event(self.user, session, event(123, "edited"), False)
        await self.manager._deleted(
            self.user, session, SimpleNamespace(chat_id=None, deleted_ids=[9])
        )
        self.assertEqual((await self.client.get(self.path + "/events")).json()["items"], [])
        await self.manager._event(self.user, session, event(123, "new"), False)
        await self.client.put(self.path + "/monitoring", json={"enabled": False})
        self.assertEqual((await self.client.get(self.path + "/events")).json()["items"], [])
        response = (await self.client.delete(self.path + "/session")).json()
        self.assertTrue(response["local_removed"])
        self.assertTrue(response["provider_revoked"])
        self.assertNotIn(self.user, FakeVault.data)
        self.assertTrue(self.clients[-1].disconnected)

    async def test_restore_is_paused_and_identity_mismatch_fails_closed(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.client.put(self.path + "/chats", json={"chat_ids": ["123"]})
        await self.allow_selected_for_test()
        await self.client.put(
            self.path + "/monitoring",
            json={"enabled": True, "acknowledges_rights_and_platform_terms": True},
        )
        await self.manager.close()
        restored = await self.client.post(self.path + "/restore")
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertFalse(restored.json()["monitoring"])
        self.assertEqual(restored.json()["selected_count"], 1)
        await self.manager.close()
        FakeVault.data[self.user]["telegram_user_id"] = 9999
        self.assertEqual((await self.client.post(self.path + "/restore")).status_code, 409)
        self.assertEqual(self.manager.status(self.user)["state"], "disconnected")
        self.assertIn(self.user, FakeVault.data)

    async def test_per_chat_rules_filter_edits_pause_and_survive_restore(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.client.put(self.path + "/chats", json={"chat_ids": ["123", "-456"]})
        rules = {
            "rules": [
                {
                    "chat_id": "123",
                    "topic": "study",
                    "direction": "incoming",
                    "match_all": False,
                    "review_unmatched": False,
                    "max_age_hours": 24,
                    "include": ["алгебра"],
                    "exclude": ["спойлер"],
                },
                {
                    "chat_id": "-456",
                    "topic": "competitions",
                    "direction": "all",
                    "match_all": False,
                    "review_unmatched": False,
                    "max_age_hours": 24,
                    "include": ["конкурс"],
                    "exclude": [],
                },
            ]
        }
        result = await self.client.put(self.path + "/rules", json=rules)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertEqual(
            (await self.client.get(self.path + "/rules")).json()["rules"], rules["rules"]
        )
        consent = {"enabled": True, "acknowledges_rights_and_platform_terms": True}
        self.assertEqual(
            (await self.client.put(self.path + "/monitoring", json=consent)).status_code, 200
        )
        session = self.manager.sessions[self.user]

        def event(chat, text, ident, outgoing=False):
            return SimpleNamespace(
                chat_id=chat, message=SimpleNamespace(id=ident, message=text, out=outgoing)
            )

        await self.manager._event(self.user, session, event(123, "АлГеБрА: задание", 1), False)
        await self.manager._event(self.user, session, event(123, "алгебра спойлер", 2), False)
        await self.manager._event(self.user, session, event(123, "алгебра", 3, True), False)
        await self.manager._event(self.user, session, event(-456, "Конкурс завтра", 4, True), False)
        items = (await self.client.get(self.path + "/events")).json()["items"]
        self.assertEqual([item["topic"] for item in items], ["study", "competitions"])
        await self.manager._event(
            self.user, session, event(123, "теперь без ключевого слова", 1), True
        )
        self.assertEqual(len((await self.client.get(self.path + "/events")).json()["items"]), 1)
        await self.manager.close()
        restored = await self.client.post(self.path + "/restore")
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertFalse(restored.json()["monitoring"])
        self.assertEqual(
            (await self.client.get(self.path + "/rules")).json()["rules"], rules["rules"]
        )
        await self.client.get(self.path + "/chats")
        await self.client.put(self.path + "/chats", json={"chat_ids": ["123"]})
        self.assertEqual(
            (await self.client.put(self.path + "/monitoring", json=consent)).status_code, 409
        )

    async def test_unmatched_review_is_opt_in_bounded_and_respects_exclusions(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.client.put(self.path + "/chats", json={"chat_ids": ["123"]})
        rule = {"chat_id": "123", "topic": "study", "include": ["алгебра"], "exclude": ["личное"]}
        await self.client.put(self.path + "/rules", json={"rules": [rule]})
        consent = {"enabled": True, "acknowledges_rights_and_platform_terms": True}
        await self.client.put(self.path + "/monitoring", json=consent)
        session = self.manager.sessions[self.user]

        def event(ident, text, outgoing=False):
            return SimpleNamespace(
                chat_id=123, message=SimpleNamespace(id=ident, message=text, out=outgoing)
            )

        await self.manager._event(self.user, session, event(1, "без ключевого слова"), False)
        self.assertEqual(len(session.events), 0)
        rule["review_unmatched"] = True
        await self.client.put(self.path + "/rules", json={"rules": [rule]})
        await self.client.put(self.path + "/monitoring", json=consent)
        await self.manager._event(self.user, session, event(2, "личное сообщение"), False)
        await self.manager._event(self.user, session, event(3, "исходящее", True), False)
        await self.manager._event(self.user, session, event(4, "алгебра задание"), False)
        for ident in range(10, 22):
            await self.manager._event(
                self.user, session, event(ident, f"не совпало {ident}"), False
            )
        data = (await self.client.get(self.path + "/events/index")).json()
        self.assertEqual(len(data["items"]), 11)
        self.assertEqual(sum(e.get("match_category") == "unmatched" for e in data["items"]), 10)
        self.assertEqual(data["dropped"], 2)
        self.assertTrue(all("text" not in item for item in data["items"]))
        unmatched = next(
            item for item in data["items"] if item.get("match_category") == "unmatched"
        )
        selected = {"buffer_id": data["buffer_id"], "sequence": unmatched["sequence"]}
        self.assertEqual(
            (await self.client.post(self.path + "/events/preview", json=selected)).status_code, 200
        )
        await self.manager._deleted(
            self.user, session, SimpleNamespace(chat_id=123, deleted_ids=[12])
        )
        self.assertEqual(
            (await self.client.post(self.path + "/events/preview", json=selected)).status_code, 404
        )
        for ident in range(100, 150):
            await self.manager._event(self.user, session, event(ident, f"алгебра {ident}"), False)
        self.assertEqual(len(session.events), 50)
        self.assertFalse(any(e.get("match_category") == "unmatched" for e in session.events))
        await self.manager._event(self.user, session, event(200, "не совпало"), False)
        self.assertEqual(len(session.events), 50)
        self.assertFalse(any(e.get("match_category") == "unmatched" for e in session.events))
        await self.client.put(self.path + "/monitoring", json={"enabled": False})
        self.assertEqual((await self.client.get(self.path + "/events/index")).json()["items"], [])

    async def test_rules_are_account_scoped_and_failed_vault_write_stops_monitoring(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.client.put(self.path + "/chats", json={"chat_ids": ["123"]})
        await self.allow_selected_for_test()
        consent = {"enabled": True, "acknowledges_rights_and_platform_terms": True}
        await self.client.put(self.path + "/monitoring", json=consent)
        bad = {"rules": [{"chat_id": "-456", "topic": "study", "match_all": True}]}
        self.assertEqual((await self.client.put(self.path + "/rules", json=bad)).status_code, 422)
        self.assertTrue(self.manager.status(self.user)["monitoring"])
        FakeVault.fail_save = True
        valid = {"rules": [{"chat_id": "123", "topic": "study", "match_all": True}]}
        with self.assertRaises(RuntimeError):
            await self.client.put(self.path + "/rules", json=valid)
        self.assertFalse(self.manager.status(self.user)["monitoring"])
        self.assertEqual(
            (await self.client.put(self.path + "/monitoring", json=consent)).status_code, 409
        )

    async def test_qr_refresh_disconnect_and_vault_failure(self):
        first = await self.login()
        response = await self.client.post(self.path + "/qr/refresh")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(first.result.cancelled())
        self.assertTrue(self.clients[-1].qrs[-1].started.is_set())
        self.clients[-1].logout_error = True
        result = (await self.client.delete(self.path + "/session")).json()
        self.assertTrue(result["local_removed"])
        self.assertFalse(result["provider_revoked"])
        qr = await self.login()
        FakeVault.fail_save = True
        qr.result.set_result(self.clients[-1].identity)
        await asyncio.wait_for(self.manager.sessions[self.user].task, 3)
        self.assertEqual(self.manager.status(self.user)["state"], "vault_failed")
        self.assertEqual(self.clients[-1].logout_calls, 1)
        self.assertTrue(self.clients[-1].disconnected)
        self.assertEqual(
            (
                await self.client.put(
                    self.path + "/monitoring",
                    json={"enabled": True, "acknowledges_rights_and_platform_terms": True},
                )
            ).status_code,
            409,
        )

    async def test_switch_to_local_disconnects_and_preserves_vault(self):
        await self.authorized()
        client = self.clients[-1]
        result = await self.client.put(
            "/api/runtime/preferences",
            json={"mode": "local", "age_group": "adult", "country": "KZ"},
        )
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(client.disconnected)
        self.assertEqual(self.manager.status(self.user)["state"], "disconnected")
        self.assertIn(self.user, FakeVault.data)
        self.assertEqual((await self.client.post(self.path + "/restore")).status_code, 403)
        removed = (await self.client.delete(self.path + "/session")).json()
        self.assertTrue(removed["local_removed"])
        self.assertFalse(removed["provider_revoked"])

    async def test_switch_to_minor_suspends_live_session(self):
        await self.authorized()
        client = self.clients[-1]
        result = await self.client.put(
            "/api/runtime/preferences",
            json={"mode": "cloud", "age_group": "minor", "country": "KZ"},
        )
        self.assertEqual(result.status_code, 200)
        self.assertTrue(client.disconnected)
        self.assertEqual(self.manager.status(self.user)["state"], "disconnected")
        self.assertEqual((await self.client.post(self.path + "/restore")).status_code, 403)

    async def test_account_erasure_revokes_personal_session(self):
        await self.authorized()
        response = await self.client.post(
            "/api/privacy/erase", json={"confirmation": "DELETE MY KNOWLY DATA"}
        )
        self.assertEqual(response.status_code, 202, response.text)
        self.assertTrue(response.json()["personal_session"]["local_removed"])
        self.assertTrue(response.json()["personal_session"]["provider_revoked"])
        self.assertNotIn(self.user, FakeVault.data)

    async def test_account_erasure_removes_saved_session_even_when_feature_disabled(self):
        await self.authorized()
        await self.manager.close()
        with patch.dict(os.environ, {"KNOWLY_PERSONAL_QR_EXPERIMENT": "0"}):
            response = await self.client.post(
                "/api/privacy/erase", json={"confirmation": "DELETE MY KNOWLY DATA"}
            )
        self.assertEqual(response.status_code, 202)
        self.assertTrue(response.json()["personal_session"]["local_removed"])
        self.assertFalse(response.json()["personal_session"]["provider_revoked"])
        self.assertNotIn(self.user, FakeVault.data)

    async def test_connection_loss_clears_buffer_and_requires_explicit_resume(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.client.put(self.path + "/chats", json={"chat_ids": ["123"]})
        await self.allow_selected_for_test()
        consent = {"enabled": True, "acknowledges_rights_and_platform_terms": True}
        await self.client.put(self.path + "/monitoring", json=consent)
        session = self.manager.sessions[self.user]
        event = SimpleNamespace(
            chat_id=123,
            message=SimpleNamespace(
                id=1, message="private", media=None, ttl_period=None, fwd_from=None
            ),
        )
        await self.manager._event(self.user, session, event, False)
        self.clients[-1].disconnected = True
        status = (await self.client.get(self.path + "/status")).json()
        self.assertFalse(status["monitoring"])
        self.assertEqual(status["error"], "connection_lost")
        self.assertEqual((await self.client.get(self.path + "/events")).json()["items"], [])
        self.clients[-1].disconnected = False
        await self.manager._event(self.user, session, event, False)
        self.assertEqual((await self.client.get(self.path + "/events")).json()["items"], [])
        self.assertEqual(
            (await self.client.put(self.path + "/monitoring", json=consent)).status_code, 200
        )
        await self.manager._event(self.user, session, event, False)
        self.assertEqual(len((await self.client.get(self.path + "/events")).json()["items"]), 1)

    async def test_policy_revocation_clears_buffer_before_read_and_requires_resume(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.allow_selected_for_test()
        await self.manager.monitoring(self.user, True)
        session = self.manager.sessions[self.user]
        event = SimpleNamespace(
            chat_id=123,
            message=SimpleNamespace(
                id=1, message="private", media=None, ttl_period=None, fwd_from=None
            ),
        )
        await self.manager._event(self.user, session, event, False)
        with db(write=True) as c:
            c.execute(
                "UPDATE runtime_preferences SET age_group='minor' WHERE user_id=?", (self.user,)
            )
        response = await self.client.get(self.path + "/events")
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("private", response.text)
        self.assertFalse(session.monitoring)
        self.assertEqual(list(session.events), [])
        self.assertEqual(session.error, "policy_unavailable")
        with db(write=True) as c:
            c.execute(
                "UPDATE runtime_preferences SET age_group='adult' WHERE user_id=?", (self.user,)
            )
        await self.manager._event(self.user, session, event, False)
        self.assertEqual(list(session.events), [])
        await self.manager.monitoring(self.user, True)
        await self.manager._event(self.user, session, event, False)
        self.assertEqual(len(session.events), 1)

    async def test_background_policy_failure_pauses_without_an_event(self):
        self.manager.monitor_interval = 0.01
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.allow_selected_for_test()
        await self.manager.monitoring(self.user, True)
        session = self.manager.sessions[self.user]
        with db(write=True) as c:
            c.execute(
                "UPDATE runtime_preferences SET age_group='minor' WHERE user_id=?", (self.user,)
            )
        await asyncio.wait_for(session.health_task, timeout=2)
        self.assertFalse(session.monitoring)
        self.assertEqual(session.error, "policy_unavailable")

    async def test_policy_failure_during_event_clears_earlier_messages(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.allow_selected_for_test()
        await self.manager.monitoring(self.user, True)
        session = self.manager.sessions[self.user]
        event = SimpleNamespace(
            chat_id=123,
            message=SimpleNamespace(
                id=1, message="private", media=None, ttl_period=None, fwd_from=None
            ),
        )
        await self.manager._event(self.user, session, event, False)
        with patch("app.personal_telegram.check_network", side_effect=HTTPException(403)):
            await self.manager._event(self.user, session, event, False)
        self.assertFalse(session.monitoring)
        self.assertEqual(list(session.events), [])
        self.assertEqual(session.error, "policy_unavailable")

    async def test_enabling_with_revoked_policy_clears_active_buffer(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.allow_selected_for_test()
        await self.manager.monitoring(self.user, True)
        session = self.manager.sessions[self.user]
        event = SimpleNamespace(
            chat_id=123,
            message=SimpleNamespace(
                id=1, message="private", media=None, ttl_period=None, fwd_from=None
            ),
        )
        await self.manager._event(self.user, session, event, False)
        with db(write=True) as c:
            c.execute(
                "UPDATE runtime_preferences SET age_group='minor' WHERE user_id=?", (self.user,)
            )
        response = await self.client.put(
            self.path + "/monitoring",
            json={"enabled": True, "acknowledges_rights_and_platform_terms": True},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(session.monitoring)
        self.assertEqual(list(session.events), [])
        self.assertEqual(session.error, "policy_unavailable")

    async def test_dialogs_recheck_policy_after_slow_provider_read(self):
        await self.authorized()
        entered, release = asyncio.Event(), asyncio.Event()

        async def slow_dialogs(limit):
            yield SimpleNamespace(id=123, name="Private class")
            entered.set()
            await release.wait()

        with patch.object(self.clients[-1], "iter_dialogs", side_effect=slow_dialogs):
            task = asyncio.create_task(self.manager.dialogs(self.user))
            await asyncio.wait_for(entered.wait(), 2)
            with db(write=True) as c:
                c.execute(
                    "UPDATE runtime_preferences SET age_group='minor' WHERE user_id=?", (self.user,)
                )
            release.set()
            with self.assertRaises(HTTPException) as error:
                await task
        self.assertEqual(error.exception.status_code, 403)
        self.assertEqual(self.manager.sessions[self.user].dialogs, set())

    async def test_background_connection_watch_and_resume(self):
        self.manager.monitor_interval = 0.01
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.client.put(self.path + "/chats", json={"chat_ids": ["123"]})
        await self.allow_selected_for_test()
        consent = {"enabled": True, "acknowledges_rights_and_platform_terms": True}
        await self.client.put(self.path + "/monitoring", json=consent)
        session = self.manager.sessions[self.user]
        event = SimpleNamespace(
            chat_id=123,
            message=SimpleNamespace(
                id=1, message="private", media=None, ttl_period=None, fwd_from=None
            ),
        )
        await self.manager._event(self.user, session, event, False)
        self.clients[-1].disconnected = True
        await asyncio.wait_for(session.health_task, timeout=1)
        self.assertFalse(session.monitoring)
        self.assertEqual(list(session.events), [])
        self.assertEqual(session.error, "connection_lost")
        self.clients[-1].disconnected = False
        await self.client.put(self.path + "/monitoring", json=consent)
        self.assertFalse(session.health_task.done())
        await self.client.put(self.path + "/monitoring", json={"enabled": False})
        await self.client.put(self.path + "/monitoring", json=consent)
        self.assertFalse(session.health_task.done())

    async def test_two_factor_password_and_bounded_buffer(self):
        qr = await self.login()
        with patch("app.personal_telegram.password_needed", return_value=True):
            qr.result.set_exception(RuntimeError("2fa"))
            await asyncio.wait_for(self.manager.sessions[self.user].task, 3)
        self.assertEqual(self.manager.status(self.user)["state"], "password_required")
        self.assertEqual(
            (
                await self.client.post(self.path + "/password", json={"password": "wrong"})
            ).status_code,
            403,
        )
        self.assertEqual(
            (
                await self.client.post(self.path + "/password", json={"password": "test-password"})
            ).status_code,
            200,
        )
        await self.client.get(self.path + "/chats")
        await self.client.put(self.path + "/chats", json={"chat_ids": ["123"]})
        await self.allow_selected_for_test()
        await self.client.put(
            self.path + "/monitoring",
            json={"enabled": True, "acknowledges_rights_and_platform_terms": True},
        )
        session = self.manager.sessions[self.user]
        for ident in range(1, 56):
            msg = SimpleNamespace(
                id=ident, message=f"item-{ident}", media=None, ttl_period=None, fwd_from=None
            )
            await self.manager._event(
                self.user, session, SimpleNamespace(chat_id=123, message=msg), False
            )
        data = (await self.client.get(self.path + "/events")).json()
        self.assertEqual(len(data["items"]), 50)
        self.assertEqual(data["dropped"], 5)

    async def test_personal_events_never_reach_database_or_ai(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.client.put(self.path + "/chats", json={"chat_ids": ["123"]})
        await self.allow_selected_for_test()
        await self.client.put(
            self.path + "/monitoring",
            json={"enabled": True, "acknowledges_rights_and_platform_terms": True},
        )
        msg = SimpleNamespace(
            id=1, message="exclusive-personal-content", media=None, ttl_period=None, fwd_from=None
        )
        with patch("app.agent.ai.generate", side_effect=AssertionError("No AI call")):
            await self.manager._event(
                self.user,
                self.manager.sessions[self.user],
                SimpleNamespace(chat_id=123, message=msg),
                False,
            )
        with db(read_only=True) as c:
            for table in ("messages", "documents", "chunks", "jobs", "conversations"):
                self.assertEqual(c.execute("SELECT count(*) AS n FROM " + table).fetchone()["n"], 0)

    async def test_cancelled_vault_write_cannot_recreate_revoked_session(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        session = self.manager.sessions[self.user]
        entered, release = threading.Event(), threading.Event()
        original = session.vault.save

        def slow_save(data):
            entered.set()
            if not release.wait(3):
                raise TimeoutError("fixture")
            original(data)

        with patch.object(session.vault, "save", side_effect=slow_save):
            selection = asyncio.create_task(self.manager.select(self.user, ["123"]))
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            selection.cancel()
            removal = asyncio.create_task(self.manager.disconnect(self.user))
            release.set()
            await asyncio.gather(selection, return_exceptions=True)
            self.assertTrue((await removal)["local_removed"])
        self.assertNotIn(self.user, FakeVault.data)

    async def test_cancelled_disconnect_finishes_vault_cleanup_before_unlocking(self):
        await self.authorized()
        session = self.manager.sessions[self.user]
        entered, release = threading.Event(), threading.Event()
        original = session.vault.delete

        def slow_delete():
            entered.set()
            if not release.wait(3):
                raise TimeoutError("fixture")
            return original()

        with patch.object(session.vault, "delete", side_effect=slow_delete):
            removal = asyncio.create_task(self.manager.disconnect(self.user))
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            removal.cancel()
            with self.assertRaises(HTTPException) as error:
                await self.manager.begin(self.user, 123, "a" * 32)
            self.assertEqual(error.exception.status_code, 409)
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await removal
        self.assertNotIn(self.user, FakeVault.data)
        self.assertTrue(session.client.disconnected)
        self.assertNotIn(self.user, self.manager.closing)

    async def test_selection_save_failure_pauses_and_clears_previous_chat(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.allow_selected_for_test()
        await self.manager.monitoring(self.user, True)
        session = self.manager.sessions[self.user]
        event = SimpleNamespace(
            chat_id=123,
            message=SimpleNamespace(
                id=1, message="private", media=None, ttl_period=None, fwd_from=None
            ),
        )
        await self.manager._event(self.user, session, event, False)
        self.assertEqual(len(session.events), 1)
        with patch.object(session.vault, "save", side_effect=RuntimeError("unavailable")):
            with self.assertRaises(RuntimeError):
                await self.manager.select(self.user, ["-456"])
        self.assertFalse(session.monitoring)
        self.assertEqual(list(session.events), [])
        self.assertEqual(session.selected, set())
        self.assertEqual(session.error, "selection_unconfirmed")
        with self.assertRaises(HTTPException):
            await self.manager.monitoring(self.user, True)
        await self.manager._event(self.user, session, event, False)
        self.assertEqual(list(session.events), [])
        await self.manager.select(self.user, ["-456"])
        self.assertEqual(session.selected, {"-456"})
        self.assertIsNone(session.error)

    async def test_cancelled_selection_save_leaves_monitoring_paused(self):
        await self.authorized()
        await self.client.get(self.path + "/chats")
        await self.manager.select(self.user, ["123"])
        await self.allow_selected_for_test()
        await self.manager.monitoring(self.user, True)
        session = self.manager.sessions[self.user]
        entered, release = threading.Event(), threading.Event()
        original = session.vault.save

        def slow_save(data):
            entered.set()
            if not release.wait(3):
                raise TimeoutError("fixture")
            original(data)

        with patch.object(session.vault, "save", side_effect=slow_save):
            task = asyncio.create_task(self.manager.select(self.user, ["-456"]))
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            task.cancel()
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertFalse(session.monitoring)
        self.assertEqual(session.selected, set())
        self.assertEqual(session.error, "selection_unconfirmed")
        self.assertEqual(FakeVault.data[self.user]["selected"], ["-456"])
        with self.assertRaises(HTTPException):
            await self.manager.monitoring(self.user, True)

    async def test_cancelled_login_disconnects_and_allows_retry(self):
        entered = asyncio.Event()

        async def blocking_connect(client):
            entered.set()
            await asyncio.Event().wait()

        with patch.object(FakeClient, "connect", blocking_connect):
            task = asyncio.create_task(self.manager.begin(self.user, 123, "a" * 32))
            await asyncio.wait_for(entered.wait(), 2)
            client = self.clients[-1]
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertTrue(client.disconnected)
        self.assertNotIn(self.user, self.manager.sessions)
        qr = await self.login()
        self.assertTrue(qr.started.is_set())

    async def test_cancelled_login_blocks_new_login_until_cleanup_finishes(self):
        entered, disconnecting, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def blocking_connect(client):
            entered.set()
            await asyncio.Event().wait()

        async def blocking_disconnect(client):
            disconnecting.set()
            await release.wait()
            client.disconnected = True

        with (
            patch.object(FakeClient, "connect", blocking_connect),
            patch.object(FakeClient, "disconnect", blocking_disconnect),
        ):
            task = asyncio.create_task(self.manager.begin(self.user, 123, "a" * 32))
            await asyncio.wait_for(entered.wait(), 2)
            task.cancel()
            await asyncio.wait_for(disconnecting.wait(), 2)
            with self.assertRaises(HTTPException) as error:
                await self.manager.begin(self.user, 123, "a" * 32)
            self.assertEqual(error.exception.status_code, 409)
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertNotIn(self.user, self.manager.closing)

    async def test_cancelled_qr_refresh_disconnects_and_cancels_old_waiter(self):
        first = await self.login()
        client = self.clients[-1]
        entered = asyncio.Event()

        async def blocking_qr():
            entered.set()
            await asyncio.Event().wait()

        with patch.object(client, "qr_login", side_effect=blocking_qr):
            task = asyncio.create_task(self.manager.refresh(self.user))
            await asyncio.wait_for(entered.wait(), 2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertTrue(first.result.cancelled())
        self.assertTrue(client.disconnected)
        self.assertNotIn(self.user, self.manager.sessions)
        self.assertTrue((await self.login()).started.is_set())

    async def test_cancelled_two_factor_disconnects_and_allows_fresh_login(self):
        qr = await self.login()
        with patch("app.personal_telegram.password_needed", return_value=True):
            qr.result.set_exception(RuntimeError("2fa"))
            await self.manager.sessions[self.user].task
        client = self.clients[-1]
        entered = asyncio.Event()

        async def blocking_sign_in(**kwargs):
            entered.set()
            await asyncio.Event().wait()

        with patch.object(client, "sign_in", side_effect=blocking_sign_in):
            task = asyncio.create_task(self.manager.password(self.user, "test-password"))
            await asyncio.wait_for(entered.wait(), 2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertTrue(client.disconnected)
        self.assertNotIn(self.user, self.manager.sessions)
        self.assertTrue((await self.login()).started.is_set())

    async def test_cancelled_two_factor_vault_write_can_only_restore_paused(self):
        qr = await self.login()
        with patch("app.personal_telegram.password_needed", return_value=True):
            qr.result.set_exception(RuntimeError("2fa"))
            await self.manager.sessions[self.user].task
        session = self.manager.sessions[self.user]
        entered, release = threading.Event(), threading.Event()
        original = session.vault.save

        def slow_save(data):
            entered.set()
            if not release.wait(3):
                raise TimeoutError("fixture")
            original(data)

        with patch.object(session.vault, "save", side_effect=slow_save):
            task = asyncio.create_task(self.manager.password(self.user, "test-password"))
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            task.cancel()
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertNotIn(self.user, self.manager.sessions)
        self.assertTrue(session.client.disconnected)
        self.assertIn(self.user, FakeVault.data)
        restored = await self.manager.restore(self.user)
        self.assertEqual(restored["state"], "ready")
        self.assertFalse(restored["monitoring"])

    async def test_cancelled_restore_disconnects_and_preserves_saved_session(self):
        await self.authorized()
        await self.manager.close()
        entered = asyncio.Event()

        async def blocking_connect(client):
            entered.set()
            await asyncio.Event().wait()

        with patch.object(FakeClient, "connect", blocking_connect):
            task = asyncio.create_task(self.manager.restore(self.user))
            await asyncio.wait_for(entered.wait(), 2)
            client = self.clients[-1]
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertTrue(client.disconnected)
        self.assertNotIn(self.user, self.manager.sessions)
        self.assertIn(self.user, FakeVault.data)
        restored = await self.manager.restore(self.user)
        self.assertEqual(restored["state"], "ready")
        self.assertFalse(restored["monitoring"])
