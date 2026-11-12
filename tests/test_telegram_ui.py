import asyncio
import hashlib
import json
import os
import tempfile
import threading
import time
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app.connectors import edit_telegram_message, send_reply
from app.db import db, revision
from app.main import app
from app.telegram_ui import MENU, parse_action, proposal_buttons
from app.worker import run_once


class TelegramUI(unittest.IsolatedAsyncioTestCase):
    async def test_task_source_evidence_reads_only_on_live_connection(self):
        from app.models import Task
        from app.service import add_task
        from app.source_evidence import save
        from app.telegram_navigation import screen
        from app.telegram_ui import delivery_allowed, render

        message_id = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "UPDATE sources SET channels=? WHERE id=? AND user_id=?",
                (json.dumps(["77", "88"]), self.source, self.user),
            )
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (message_id, self.user, self.source, "evidence-test", "Решить задачи 1–5"),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (
                    message_id,
                    self.user,
                    "88",
                    "evidence-test",
                    "2026-10-27T10:00:00+00:00",
                    "source",
                ),
            )
            task_id = add_task(
                c,
                self.user,
                Task(title="Алгебра", deadline="2030-01-01T12:00:00Z", duration_minutes=30),
            )
            save(c, self.user, task_id, message_id, "Решить задачи 1–5")
        action = "t:" + task_id
        direct = render(self.user, action)
        batched = screen(self.user, self.source, "77", action)
        self.assertIsNotNone(batched)
        self.assertIn("Решить задачи 1–5", direct[0])
        self.assertIn("Решить задачи 1–5", batched[0])
        self.assertTrue(delivery_allowed(self.user, direct))
        self.assertTrue(delivery_allowed(self.user, batched))
        with db(write=True) as c:
            c.execute("UPDATE sources SET channels=? WHERE id=?", (json.dumps(["77"]), self.source))
        self.assertFalse(delivery_allowed(self.user, direct))
        self.assertFalse(delivery_allowed(self.user, batched))
        fresh = screen(self.user, self.source, "77", action)
        self.assertNotIn("Решить задачи 1–5", fresh[0])
        with self.assertRaises(HTTPException) as error:
            render(self.user, action)
        self.assertEqual(error.exception.status_code, 403)

    async def test_fast_task_document_evidence_obeys_revocation(self):
        from app.models import Task
        from app.service import add_task
        from app.telegram_navigation import screen
        from app.telegram_ui import delivery_allowed

        document, proposal = str(uuid4()), str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (document, self.user, "Учебник.txt", "txt", "{}", "Цитата задания"),
            )
            c.execute(
                "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,1)",
                (self.user, document),
            )
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)", (proposal, self.user, 0, "[]", "applied")
            )
            task_id = add_task(
                c,
                self.user,
                Task(title="Задача", duration_minutes=30, deadline="2030-01-01T12:00:00Z"),
            )
            c.execute(
                "INSERT INTO task_evidence VALUES(?,?,?,?,?,?,?)",
                (task_id, self.user, document, proposal, "Цитата задания", "стр. 1", "[]"),
            )
        view = screen(self.user, self.source, "77", "t:" + task_id)
        self.assertIn("Цитата задания", view[0])
        self.assertTrue(delivery_allowed(self.user, view))
        with db(write=True) as c:
            c.execute("UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (document,))
        self.assertFalse(delivery_allowed(self.user, view))
        fresh = screen(self.user, self.source, "77", "t:" + task_id)
        self.assertNotIn("Цитата задания", fresh[0])

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user, self.other = str(uuid4()), str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "DATABASE_URL": "",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_NODE_ROLE": "device",
            },
            clear=True,
        )
        self.env.start()
        with db() as c:
            for user in (self.user, self.other):
                c.execute(
                    "INSERT INTO users VALUES(?,?)",
                    (user, hashlib.sha256(user.encode()).hexdigest()),
                )
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
        self.client = httpx.AsyncClient(
            # Each scenario has its own peer. The shared application middleware
            # retains per-process ingress counters across isolated test cases.
            transport=httpx.ASGITransport(app=app, client=("test-" + self.user, 12345)),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        )
        self.source = (
            await self.client.post(
                "/api/sources", json={"platform": "telegram", "allowed_channels": []}
            )
        ).json()["id"]
        self.secret = "s" * 32
        await self.client.put(
            f"/api/sources/{self.source}/credentials",
            json={"bot_token": "123:test-token", "webhook_secret": self.secret},
        )
        self.sent = AsyncMock(return_value={"status": "sent"})
        self.send_patch = patch("app.connectors.send_reply", self.sent)
        self.send_patch.start()

        async def edit(source, credentials, channel, message_id, text, reply_markup):
            return await self.sent(source, credentials, channel, text, reply_markup=reply_markup)

        self.edited = AsyncMock(side_effect=edit)
        self.edit_patch = patch("app.connectors.edit_telegram_message", self.edited)
        self.edit_patch.start()
        self.ack = AsyncMock(return_value={"ok": True})
        self.ack_patch = patch("app.connectors.request_json", self.ack)
        self.ack_patch.start()
        self.clear = AsyncMock(return_value={"status": "cleared"})
        self.clear_patch = patch("app.connectors.clear_telegram_buttons", self.clear)
        self.clear_patch.start()
        link = (await self.client.post(f"/api/sources/{self.source}/link-code")).json()["command"]
        self.event = 0
        await self.message(link)
        await self.drain()
        self.sent.reset_mock()

    async def asyncTearDown(self):
        self.edit_patch.stop()
        self.clear_patch.stop()
        self.ack_patch.stop()
        self.send_patch.stop()
        await self.client.aclose()
        self.env.stop()
        self.tmp.cleanup()

    async def post(self, payload):
        return await self.client.post(
            f"/hooks/telegram/{self.source}",
            headers={"X-Telegram-Bot-Api-Secret-Token": self.secret},
            json=payload,
        )

    async def message(self, text):
        self.event += 1
        response = await self.post(
            {
                "update_id": self.event,
                "message": {
                    "message_id": self.event,
                    "date": int(time.time()),
                    "from": {"id": 77},
                    "chat": {"id": 77, "type": "private"},
                    "text": text,
                },
            }
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def callback(self, action, query_id=None, actor=77, channel=77, chat_type="private"):
        response = await self.post(
            {
                "update_id": 100,
                "callback_query": {
                    "id": query_id or str(uuid4()),
                    "from": {"id": actor},
                    "message": {"message_id": 200, "chat": {"id": channel, "type": chat_type}},
                    "data": "k:" + action,
                },
            }
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["results"][0]

    async def drain(self):
        for _ in range(20):
            if not await run_once():
                return
        self.fail("Queue not drained")

    def proposal(self, user=None):
        user = user or self.user
        ident = str(uuid4())
        action = {
            "tool": "create_task",
            "task": {
                "title": "Алгебра",
                "duration_minutes": 30,
                "deadline": "2026-10-27T13:00:00+00:00",
            },
        }
        with db(write=True) as c:
            base = revision(c, user)
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                (
                    ident,
                    user,
                    base,
                    json.dumps(
                        {"actions": [action], "context_documents": [], "context_origins": []}
                    ),
                    "pending",
                ),
            )
        return ident

    async def test_correct_draft_in_private_chat_without_ai(self):
        ident = self.proposal()
        await self.callback(f"d:0:{ident}")
        await self.drain()
        self.assertIn("ГГГГ-ММ-ДД", self.sent.call_args_list[-1].args[3])
        await self.message("2030-01-10 18:00")
        await self.drain()
        await self.callback(f"m:0:{ident}")
        await self.drain()
        await self.message("55")
        await self.drain()
        await self.callback("a:" + ident)
        await self.drain()
        tasks = (await self.client.get("/api/tasks")).json()
        self.assertEqual(tasks[0]["minutes"], 55)
        self.assertEqual(tasks[0]["deadline"], "2030-01-10T13:00:00+00:00")

    async def test_review_reminders_can_be_enabled_and_revoked(self):
        await self.callback("rn")
        self.assertIn("выключены", self.sent.call_args_list[-1].args[3])
        await self.callback("re:on:0")
        await self.drain()
        value = (await self.client.get("/api/learning/reminders")).json()
        self.assertEqual(
            (value["enabled"], value["reminder_time"], value["quiet_start"], value["quiet_end"]),
            (1, "09:00", "22:00", "08:00"),
        )
        await self.callback("re:off:1")
        await self.drain()
        self.assertFalse((await self.client.get("/api/learning/reminders")).json()["enabled"])

    async def test_review_card_in_private_chat_is_idempotent(self):
        subject = (
            await self.client.post("/api/learning/subjects", json={"name": "Математика"})
        ).json()["id"]
        topic = (
            await self.client.post(
                f"/api/learning/subjects/{subject}/topics", json={"name": "Счёт"}
            )
        ).json()["id"]
        card = (
            await self.client.post(
                "/api/learning/cards",
                json={"topic_id": topic, "kind": "mistake", "prompt": "2 + 2?", "answer": "4"},
            )
        ).json()["id"]
        await self.callback("review")
        self.assertIn("2 + 2?", self.sent.call_args_list[-1].args[3])
        self.assertNotIn("Ответ:", self.sent.call_args_list[-1].args[3])
        await self.callback(f"la:1:{card}")
        self.assertIn("Ответ: 4", self.sent.call_args_list[-1].args[3])
        for _ in range(2):
            await self.callback(f"lg:g:1:{card}")
            await self.drain()
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM learning_reviews WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                1,
            )
            self.assertEqual(
                c.execute(
                    "SELECT version FROM learning_cards WHERE user_id=? AND id=?", (self.user, card)
                ).fetchone()["version"],
                2,
            )

    async def test_create_card_from_private_telegram_command(self):
        await self.callback("reviewhelp")
        self.assertIn("/card", self.sent.call_args_list[-1].args[3])
        await self.message("/card Математика | Счёт | 2 + 2? | 4")
        await self.drain()
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM learning_cards WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                1,
            )
        await self.callback("review")
        self.assertIn("2 + 2?", self.sent.call_args_list[-1].args[3])

    async def test_calendar_screen_and_revoked_source(self):
        from app.calendar_sources import screen_allowed

        calendar, event = str(uuid4()), str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO calendar_sources VALUES(?,?,?,?,0,1,?)",
                (calendar, self.user, "School", "UTC", time.time()),
            )
            c.execute(
                "INSERT INTO calendar_events VALUES(?,?,?,?,?,?,?)",
                (
                    event,
                    self.user,
                    calendar,
                    time.time() + 3600,
                    time.time() + 7200,
                    "Physics",
                    "fingerprint",
                ),
            )
        await self.callback("calendar")
        self.assertIn("Physics", self.sent.call_args_list[-1].args[3])
        snapshot = [{"id": event, "source_id": calendar, "fingerprint": "fingerprint"}]
        with db(write=True) as c:
            self.assertTrue(screen_allowed(c, self.user, snapshot))
            c.execute("UPDATE calendar_sources SET enabled=0 WHERE id=?", (calendar,))
            self.assertFalse(screen_allowed(c, self.user, snapshot))

    async def test_menu_commands_do_not_call_ai(self):
        with patch(
            "app.agent.ai.generate", AsyncMock(side_effect=AssertionError("No AI for menus"))
        ):
            for command in (
                "/menu",
                "📋 Задачи",
                "/today",
                "/week",
                "/documents",
                "/settings",
                "/help",
            ):
                await self.message(command)
                await self.drain()
        self.assertEqual(len(self.sent.call_args_list), 7)
        self.assertEqual(self.sent.call_args_list[0].kwargs["reply_markup"], MENU)
        self.assertTrue(all("reply_markup" in call.kwargs for call in self.sent.call_args_list))

    async def test_confirmed_message_draft_only_sends_after_button(self):
        with db(write=True) as c:
            c.execute(
                "UPDATE sources SET channels=? WHERE id=? AND user_id=?",
                (json.dumps(["77", "-100100"]), self.source, self.user),
            )
        await self.message("/draft -100100 Синтетическое сообщение")
        await self.drain()
        preview = self.sent.call_args_list[-1]
        self.assertEqual(preview.args[2], "77")
        self.assertIn("-100100", preview.args[3])
        self.assertIn("Синтетическое сообщение", preview.args[3])
        callback = preview.kwargs["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        self.assertTrue(callback.startswith("k:md:"))
        self.assertFalse(any(call.args[2] == "-100100" for call in self.sent.call_args_list))
        await self.callback(callback[2:])
        await self.drain()
        sent = [call for call in self.sent.call_args_list if call.args[2] == "-100100"]
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].args[3], "Синтетическое сообщение")
        await self.callback(callback[2:])
        await self.drain()
        self.assertEqual(
            len([call for call in self.sent.call_args_list if call.args[2] == "-100100"]), 1
        )

    async def test_cancel_draft_command_cancels_pending_draft(self):
        with db(write=True) as c:
            c.execute(
                "UPDATE sources SET channels=? WHERE id=? AND user_id=?",
                (json.dumps(["77", "-100100"]), self.source, self.user),
            )
        await self.message("/draft -100100 Сообщение для отмены")
        await self.drain()
        preview = self.sent.call_args_list[-1]
        self.assertIn("Сообщение для отмены", preview.args[3])
        await self.message("/cancel")
        await self.drain()
        cancel_reply = self.sent.call_args_list[-1]
        self.assertIn("Черновик отменён", cancel_reply.args[3])
        self.assertFalse(any(call.args[2] == "-100100" for call in self.sent.call_args_list))
        await self.message("/cancel")
        await self.drain()
        none_reply = self.sent.call_args_list[-1]
        self.assertIn("Нет активного черновика для отмены", none_reply.args[3])

    async def test_explicit_search_command_includes_visible_citations(self):
        from app.models import AgentReply

        document, chunk = str(uuid4()), str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (document, self.user, "Учебник.txt", "txt", "{}", "формула алгебра"),
            )
            c.execute("INSERT INTO document_policy VALUES(?,?,1,NULL,NULL)", (self.user, document))
            c.execute(
                "INSERT INTO chunks VALUES(?,?,?,?,?)",
                (chunk, self.user, document, 0, "формула алгебра"),
            )
        model = AsyncMock(return_value=AgentReply(reply="Найдена формула."))
        with patch("app.agent.ai.generate", model):
            await self.message("/find алгебра")
            await self.drain()
        self.assertEqual(model.await_args.args[4]["search_excerpts"][0]["document_id"], document)
        self.assertIn("Учебник.txt · фрагмент 1", self.sent.call_args_list[-1].args[3])
        self.assertIn(
            "Полнота разбора некоторых документов неизвестна", self.sent.call_args_list[-1].args[3]
        )

    async def test_search_warns_about_partial_and_missing_sources(self):
        from app.models import AgentReply

        document, chunk = str(uuid4()), str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (document, self.user, "Часть.txt", "txt", '{"partial":true}', "алгебра"),
            )
            c.execute("INSERT INTO document_policy VALUES(?,?,1,NULL,NULL)", (self.user, document))
            c.execute(
                "INSERT INTO chunks VALUES(?,?,?,?,?)", (chunk, self.user, document, 0, "алгебра")
            )
        with patch("app.agent.ai.generate", AsyncMock(return_value=AgentReply(reply="Ответ"))):
            await self.message("/find алгебра")
            await self.drain()
            self.assertIn("документы прочитаны не полностью", self.sent.call_args_list[-1].args[3])
            await self.message("/find телепортация")
            await self.drain()
            self.assertIn("Совпадающие фрагменты не найдены", self.sent.call_args_list[-1].args[3])

    async def test_draft_last_agent_reply_obeys_document_revocation(self):
        from app.models import AgentReply

        document, chunk = str(uuid4()), str(uuid4())
        with db(write=True) as c:
            c.execute(
                "UPDATE sources SET channels=? WHERE id=?",
                (json.dumps(["77", "-100100"]), self.source),
            )
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (document, self.user, "Учебник.txt", "txt", "{}", "алгебра"),
            )
            c.execute("INSERT INTO document_policy VALUES(?,?,1,NULL,NULL)", (self.user, document))
            c.execute(
                "INSERT INTO chunks VALUES(?,?,?,?,?)", (chunk, self.user, document, 0, "алгебра")
            )
        with patch(
            "app.agent.ai.generate",
            AsyncMock(return_value=AgentReply(reply="Объяснение из материала")),
        ):
            await self.message("/find алгебра")
            await self.drain()
        await self.message("/draftreply -100100")
        await self.drain()
        preview = self.sent.call_args_list[-1]
        self.assertIn("Объяснение из материала", preview.args[3])
        callback = preview.kwargs["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        with db(write=True) as c:
            c.execute("UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (document,))
        await self.callback(callback[2:])
        await self.drain()
        self.assertFalse(any(call.args[2] == "-100100" for call in self.sent.call_args_list))

    async def test_navigation_opens_without_worker_jobs_or_ai(self):
        with db() as c:
            before = c.execute("SELECT count(*) AS n FROM jobs").fetchone()["n"]
        self.assertNotIn("keyboard", MENU)
        with patch("app.agent.ai.generate", side_effect=AssertionError("No AI for navigation")):
            for row in MENU["inline_keyboard"]:
                for item in row:
                    action = parse_action(item["callback_data"])
                    result = await self.callback(action)
                    self.assertEqual(result["status"], "sent")  # Mocked in-place delivery.
        with db() as c:
            self.assertEqual(c.execute("SELECT count(*) AS n FROM jobs").fetchone()["n"], before)
        self.assertEqual(self.edited.await_count, sum(len(row) for row in MENU["inline_keyboard"]))
        self.assertTrue(all(call.args[3] == 200 for call in self.edited.call_args_list))

    async def test_slow_ack_does_not_delay_screen_delivery(self):
        delivered, release = asyncio.Event(), asyncio.Event()

        async def ack(*args, **kwargs):
            await release.wait()
            return {"ok": True}

        async def edit(*args):
            delivered.set()
            return {"status": "updated"}

        with (
            patch("app.connectors.request_json", side_effect=ack),
            patch("app.connectors.edit_telegram_message", side_effect=edit),
        ):
            pending = asyncio.create_task(self.callback("tasks"))
            try:
                await asyncio.wait_for(delivered.wait(), 2)
                self.assertFalse(pending.done())
            finally:
                release.set()
                await pending

    async def test_screen_retries_short_unsent_contention_but_not_provider_rejection(self):
        from app.outbound import OutboundDeferred

        with patch(
            "app.connectors.edit_telegram_message",
            AsyncMock(side_effect=[OutboundDeferred(0.05), {"status": "updated"}]),
        ) as edit:
            result = await self.callback("tasks")
        self.assertEqual(result["status"], "updated")
        self.assertEqual(edit.await_count, 2)

        with patch(
            "app.connectors.edit_telegram_message",
            AsyncMock(side_effect=OutboundDeferred(0.05, charge_attempt=True)),
        ) as edit:
            result = await self.callback("tasks")
        self.assertEqual(result["status"], "rate_limited")
        self.assertEqual(edit.await_count, 1)

    async def test_new_screen_supersedes_old_screen_waiting_to_retry(self):
        from app import telegram_navigation as navigation
        from app.outbound import OutboundDeferred

        entered = asyncio.Event()
        release_retry = asyncio.Event()
        original_run = navigation.run

        async def synchronized_run(function, *args, **kwargs):
            # open_screen increments the newer version before it renders.
            if function is navigation.screen and args[-1] == "settings":
                release_retry.set()
            return await original_run(function, *args, **kwargs)

        async def wait_for_new_screen(_delay):
            await release_retry.wait()

        navigation_asyncio = SimpleNamespace(
            get_running_loop=asyncio.get_running_loop, Lock=asyncio.Lock, sleep=wait_for_new_screen
        )

        async def edit(*args):
            if "Настройки ИИ" not in args[4]:
                entered.set()
                raise OutboundDeferred(0.1)
            return {"status": "updated"}

        with (
            patch("app.connectors.edit_telegram_message", side_effect=edit) as edit_mock,
            patch.object(navigation, "asyncio", navigation_asyncio),
            patch.object(navigation, "run", side_effect=synchronized_run),
        ):
            first = asyncio.create_task(self.callback("tasks"))
            try:
                await asyncio.wait_for(entered.wait(), 2)
                second = asyncio.create_task(self.callback("settings"))
                result, later = await asyncio.wait_for(asyncio.gather(first, second), 5)
            finally:
                release_retry.set()
        self.assertEqual(result["status"], "superseded")
        self.assertEqual(later["status"], "updated")
        self.assertEqual(edit_mock.await_count, 2)

    async def test_slow_old_screen_cannot_overwrite_new_navigation(self):
        from app.telegram_navigation import _screens, screen

        started, release = threading.Event(), threading.Event()

        def delayed(*args):
            if args[-1] == "tasks":
                started.set()
                if not release.wait(5):
                    raise RuntimeError("Test did not release rendering")
            return screen(*args)

        with patch("app.telegram_navigation.screen", side_effect=delayed):
            first = asyncio.create_task(self.callback("tasks"))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                await self.callback("settings")
            finally:
                release.set()
            self.assertEqual((await first)["status"], "superseded")
        self.assertEqual(self.edited.await_count, 1)
        self.assertIn("Настройки ИИ", self.edited.call_args.args[4])
        self.assertFalse(_screens)

    async def test_revocation_during_render_prevents_delivery(self):
        from app.telegram_navigation import screen

        def revoke(*args):
            view = screen(*args)
            with db(write=True) as c:
                c.execute("UPDATE source_options SET enabled=0 WHERE source_id=?", (self.source,))
            return view

        with patch("app.telegram_navigation.screen", side_effect=revoke):
            self.assertEqual((await self.callback("tasks"))["status"], "discarded")
        self.edited.assert_not_called()

    async def test_disabled_erasing_or_foreign_chat_cannot_open_screens(self):
        for kwargs in ({"actor": 88}, {"channel": 88, "actor": 88}, {"chat_type": "group"}):
            self.assertEqual((await self.callback("tasks", **kwargs))["status"], "discarded")
        with db(write=True) as c:
            c.execute(
                "INSERT INTO account_erasure VALUES(?,?,?,NULL)", (self.user, "pending", "now")
            )
        self.assertEqual((await self.callback("tasks"))["status"], "discarded")
        self.edited.assert_not_called()

    async def test_foreign_task_card_does_not_expose_content(self):
        response = await self.client.post(
            "/api/tasks",
            headers={"Authorization": "Bearer " + self.other},
            json={
                "title": "private foreign title",
                "duration_minutes": 20,
                "deadline": "2030-01-10T18:00:00+05:00",
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        await self.callback("t:" + response.json()["id"])
        self.assertNotIn("private foreign title", self.edited.call_args.args[4])

    async def test_incomplete_apply_keeps_correction_buttons(self):
        ident = self.proposal()
        with db(write=True) as c:
            actions = [{"tool": "create_task", "task": {"title": "Incomplete"}}]
            c.execute(
                "UPDATE proposals SET actions=? WHERE id=?",
                (
                    json.dumps(
                        {"actions": actions, "context_documents": [], "context_origins": []}
                    ),
                    ident,
                ),
            )
        accepted = await self.callback("a:" + ident)
        self.assertEqual(accepted["status"], "accepted")
        self.edited.assert_not_called()
        await self.drain()
        self.assertIn("уточните", self.edited.call_args.args[4])
        markup = self.edited.call_args.args[5]
        self.assertTrue(
            any(
                item["callback_data"] == f"k:e:0:{ident}"
                for row in markup["inline_keyboard"]
                for item in row
            )
        )
        self.assertEqual((await self.client.get("/api/tasks")).json(), [])

    async def test_batched_screens_preserve_content_and_read_fresh_changes(self):
        from app.telegram_navigation import screen
        from app.telegram_ui import render

        ident = self.proposal()
        await self.callback("a:" + ident)
        await self.drain()
        task = (await self.client.get("/api/tasks")).json()[0]["id"]
        with db(write=True) as c:
            c.execute("INSERT INTO schedules VALUES(?,?,?)", (self.user, "Asia/Qyzylorda", "[]"))
        for action in (
            "menu",
            "tasks",
            "tasks:1",
            "t:" + task,
            "settings",
            "documents",
            "help",
            "consent",
        ):
            self.assertEqual(
                screen(self.user, self.source, "77", action), render(self.user, action)
            )
        await self.callback("done:" + task)
        await self.drain()
        self.assertIn("✅ Выполнено", screen(self.user, self.source, "77", "t:" + task)[0])

    async def test_select_only_connections_cannot_commit_accidental_writes(self):
        with db(read_only=True) as c:
            self.assertIsNotNone(
                c.execute("SELECT id FROM users WHERE id=?", (self.user,)).fetchone()
            )
            with self.assertRaises(ValueError):
                c.execute("DELETE FROM users WHERE id=?", (self.user,))
            with self.assertRaises(ValueError):
                c.executescript("DELETE FROM users")
        with self.assertRaises(ValueError):
            with db(write=True, read_only=True):
                pass

    async def test_navigation_timings_are_account_scoped_and_content_free(self):
        await self.callback("tasks")
        mine = (await self.client.get("/api/runtime/telegram-latency")).json()
        self.assertTrue(mine["samples"])
        sample = mine["samples"][-1]
        self.assertEqual(sample["view"], "tasks")
        self.assertEqual(
            set(sample),
            {"view", "source_ms", "render_ms", "access_ms", "delivery_ms", "ack_ms", "total_ms"},
        )
        foreign = await self.client.get(
            "/api/runtime/telegram-latency", headers={"Authorization": "Bearer " + self.other}
        )
        self.assertEqual(foreign.json()["samples"], [])
        for private in (self.user, self.source, "test-token"):
            self.assertNotIn(private, json.dumps(mine))

    async def test_callback_apply_is_idempotent_and_updates_message(self):
        proposal = self.proposal()
        query = str(uuid4())
        await self.callback("a:" + proposal, query)
        await self.callback("a:" + proposal, query)
        await self.drain()
        await self.callback("a:" + proposal)
        await self.drain()
        with db() as c:
            self.assertEqual(c.execute("SELECT count(*) AS n FROM tasks").fetchone()["n"], 1)
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM jobs WHERE kind='telegram_ui' AND dedupe_key LIKE ?",
                    ("%" + query,),
                ).fetchone()["n"],
                1,
            )
        self.assertTrue(self.edited.called)
        self.clear.assert_not_called()
        self.assertTrue(self.ack.called)

    async def test_cancel_blocks_later_apply(self):
        proposal = self.proposal()
        await self.callback("c:" + proposal)
        await self.drain()
        await self.callback("a:" + proposal)
        await self.drain()
        with db() as c:
            self.assertEqual(
                c.execute("SELECT status FROM proposals WHERE id=?", (proposal,)).fetchone()[
                    "status"
                ],
                "cancelled",
            )
            self.assertIsNone(c.execute("SELECT id FROM tasks").fetchone())

    async def test_foreign_proposal_and_invalid_origins_cannot_write(self):
        proposal = self.proposal(self.other)
        for kwargs in ({"actor": 88}, {"channel": 88, "actor": 88}, {"chat_type": "group"}):
            result = await self.callback("a:" + proposal, **kwargs)
            self.assertEqual(result["status"], "discarded")
        await self.callback("a:" + proposal)
        await self.drain()
        with db() as c:
            self.assertEqual(
                c.execute("SELECT status FROM proposals WHERE id=?", (proposal,)).fetchone()[
                    "status"
                ],
                "pending",
            )
            self.assertIsNone(c.execute("SELECT id FROM tasks").fetchone())

    async def test_binding_revoked_after_click_prevents_action(self):
        proposal = self.proposal()
        await self.callback("a:" + proposal)
        with db(write=True) as c:
            c.execute(
                "UPDATE source_options SET agent_channels='[]' WHERE source_id=?", (self.source,)
            )
        await self.drain()
        self.sent.assert_not_called()
        with db() as c:
            self.assertIsNone(c.execute("SELECT id FROM tasks").fetchone())

    async def test_task_complete_restore_and_local_deadline(self):
        proposal = self.proposal()
        await self.callback("a:" + proposal)
        await self.drain()
        task = (await self.client.get("/api/tasks")).json()[0]["id"]
        await self.callback("t:" + task)
        await self.drain()
        self.assertIn("27.10.2026 18:00", self.sent.call_args_list[-1].args[3])
        await self.callback("done:" + task)
        await self.drain()
        with db() as c:
            completed_revision = revision(c, self.user)
        await self.callback("done:" + task)
        await self.drain()
        with db() as c:
            self.assertEqual(revision(c, self.user), completed_revision)
        await self.callback("restore:" + task)
        await self.drain()
        self.assertEqual((await self.client.get("/api/tasks")).json()[0]["status"], "scheduled")

    async def test_consent_preview_does_not_grant_and_explicit_grant_can_be_revoked(self):
        await self.callback("consent")
        await self.drain()
        with db() as c:
            self.assertIsNone(c.execute("SELECT purpose FROM cloud_grants").fetchone())
        query = str(uuid4())
        await self.callback("grant", query)
        await self.drain()
        with db() as c:
            rows = c.execute("SELECT purpose,expires_at FROM cloud_grants").fetchall()
            self.assertEqual({r["purpose"] for r in rows}, {"chat", "extraction"})
            self.assertTrue(all(3500 < r["expires_at"] - time.time() <= 3600 for r in rows))
            expiry = rows[0]["expires_at"]
        await self.callback("grant", query)
        await self.drain()
        with db() as c:
            self.assertEqual(
                c.execute("SELECT expires_at FROM cloud_grants").fetchone()["expires_at"], expiry
            )
        await self.callback("revoke")
        await self.drain()
        with db() as c:
            self.assertIsNone(c.execute("SELECT purpose FROM cloud_grants").fetchone())

    async def test_unknown_age_cannot_grant(self):
        with db(write=True) as c:
            c.execute(
                "UPDATE runtime_preferences SET age_group='unknown' WHERE user_id=?", (self.user,)
            )
        await self.callback("grant")
        await self.drain()
        with db() as c:
            self.assertIsNone(c.execute("SELECT purpose FROM cloud_grants").fetchone())

    async def test_retry_after_revoke_does_not_restore_an_old_grant(self):
        query = str(uuid4())
        accepted = await self.callback("grant", query)
        with patch("app.telegram_ui.enqueue", side_effect=RuntimeError("crash after grant commit")):
            self.assertTrue(await run_once())
        with db() as c:
            self.assertIsNotNone(c.execute("SELECT purpose FROM cloud_grants").fetchone())
        await self.callback("revoke")
        await self.drain()
        with db(write=True) as c:
            self.assertIsNone(c.execute("SELECT purpose FROM cloud_grants").fetchone())
            c.execute("UPDATE jobs SET available_at=0 WHERE id=?", (accepted["job_id"],))
        await self.drain()
        with db() as c:
            self.assertIsNone(c.execute("SELECT purpose FROM cloud_grants").fetchone())

    async def test_stale_proposal_cannot_be_applied_with_a_button(self):
        proposal = self.proposal()
        await self.client.post(
            "/api/tasks",
            json={
                "title": "Changed plan",
                "duration_minutes": 20,
                "deadline": "2026-10-30T18:00:00+05:00",
            },
        )
        await self.callback("a:" + proposal)
        await self.drain()
        self.assertEqual(len((await self.client.get("/api/tasks")).json()), 1)
        self.assertIn("план изменился", self.sent.call_args_list[-1].args[3])

    async def test_wire_reply_markup_and_callback_limits(self):
        with patch("app.connectors.request_json", AsyncMock(return_value={"ok": True})) as remote:
            await send_reply(
                {"platform": "telegram", "user_id": self.user},
                {"bot_token": "123:test"},
                "77",
                "Menu",
            )
            self.assertNotIn("reply_markup", remote.call_args.kwargs["json"])
            markup = proposal_buttons(str(uuid4()))
            await send_reply(
                {"platform": "telegram", "user_id": self.user},
                {"bot_token": "123:test"},
                "77",
                "Apply?",
                reply_markup=markup,
            )
            self.assertEqual(remote.call_args.kwargs["json"]["reply_markup"], markup)
            await send_reply(
                {"platform": "telegram", "user_id": self.user},
                {"bot_token": "123:test"},
                "77",
                "Привет",
                entities=[{"type": "bold", "offset": 0, "length": 6}],
            )
            self.assertEqual(remote.call_args.kwargs["json"]["entities"][0]["type"], "bold")
        for row in markup["inline_keyboard"]:
            for button in row:
                self.assertLessEqual(len(button["callback_data"].encode()), 64)
                self.assertIsNotNone(parse_action(button["callback_data"]))
        for invalid in (None, "k:grant:extra", "k:a:not-uuid", "k:tasks:-1", "x" * 100):
            self.assertIsNone(parse_action(invalid))

    async def test_proposed_task_is_visible_with_only_confirm_and_cancel(self):
        from app.models import Action, AgentReply, TaskDraft

        model = AgentReply(
            reply="Предлагаю добавить задачу.",
            actions=[
                Action(
                    tool="create_task",
                    task=TaskDraft(
                        title="Алгебра", duration_minutes=30, deadline="2030-01-10T18:00:00Z"
                    ),
                )
            ],
        )
        with patch("app.agent.ai.generate", AsyncMock(return_value=model)):
            await self.message("Добавь задачу по алгебре")
            await self.drain()
        reply = self.sent.call_args_list[-1]
        self.assertIn("Алгебра", reply.args[3])
        buttons = reply.kwargs["reply_markup"]["inline_keyboard"]
        self.assertEqual(len(buttons), 1)
        self.assertEqual(len(buttons[0]), 2)
        self.assertTrue(buttons[0][0]["callback_data"].startswith("k:a:"))
        self.assertTrue(buttons[0][1]["callback_data"].startswith("k:c:"))

    async def test_agent_math_is_clean_and_formatted_without_buttons(self):
        from app.models import AgentReply

        model = AgentReply(reply="⚡ **Закон Кулона**\n\\[F = k \\frac{|q_1 q_2|}{r^2}\\]")
        with patch("app.agent.ai.generate", AsyncMock(return_value=model)):
            await self.message("Объясни закон Кулона")
            await self.drain()
        reply = self.sent.call_args_list[-1]
        self.assertEqual(reply.args[3], "⚡ Закон Кулона\nF = k (|q₁ q₂|)/(r²)")
        self.assertNotIn("reply_markup", reply.kwargs)
        self.assertEqual(reply.kwargs["entities"], [{"type": "bold", "offset": 2, "length": 12}])

    async def test_incomplete_task_cannot_be_confirmed(self):
        from app.models import Action, AgentReply, TaskDraft

        model = AgentReply(
            reply="Предлагаю задачу.",
            actions=[Action(tool="create_task", task=TaskDraft(title="Алгебра"))],
        )
        with patch("app.agent.ai.generate", AsyncMock(return_value=model)):
            await self.message("Добавь задачу по алгебре")
            await self.drain()
        reply = self.sent.call_args_list[-1]
        self.assertIn("уточните срок", reply.args[3])
        buttons = reply.kwargs["reply_markup"]["inline_keyboard"]
        self.assertEqual(len(buttons), 1)
        self.assertEqual(len(buttons[0]), 1)
        self.assertTrue(buttons[0][0]["callback_data"].startswith("k:c:"))

    async def test_welcome_removes_old_keyboard_without_navigation_menu(self):
        await self.message("/start")
        await self.drain()
        reply = self.sent.call_args_list[-1]
        self.assertIsNone(reply.kwargs.get("reply_markup"))
        self.assertTrue(reply.kwargs.get("reset_keyboard"))
        with patch("app.connectors.request_json", AsyncMock(return_value={"ok": True})) as remote:
            await send_reply(
                {"platform": "telegram", "user_id": self.user},
                {"bot_token": "123:test"},
                "77",
                "Привет",
                reset_keyboard=True,
            )
        self.assertEqual(remote.await_count, 1)
        self.assertEqual(remote.call_args.kwargs["json"]["reply_markup"], {"remove_keyboard": True})

    async def test_legacy_keyboard_removal_and_inline_menu_wire_format(self):
        with patch("app.connectors.request_json", AsyncMock(return_value={"ok": True})) as remote:
            await send_reply(
                {"platform": "telegram", "user_id": self.user},
                {"bot_token": "123:test"},
                "77",
                "Knowly",
                reply_markup=MENU,
                reset_keyboard=True,
            )
        self.assertEqual(
            remote.call_args_list[0].kwargs["json"]["reply_markup"], {"remove_keyboard": True}
        )
        self.assertEqual(remote.call_args_list[1].kwargs["json"]["reply_markup"], MENU)

    async def test_edit_protocol_and_safe_fallback(self):
        response = httpx.Response(200, json={"ok": True})

        def transport(request):
            self.assertTrue(request.url.path.endswith("/editMessageText"))
            body = json.loads(request.content)
            self.assertEqual(body["message_id"], 200)
            self.assertEqual(body["reply_markup"], MENU)
            return response

        @asynccontextmanager
        async def client():
            async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as connection:
                yield connection

        async def edit():
            return await edit_telegram_message(
                {"platform": "telegram", "user_id": self.user},
                {"bot_token": "123:test"},
                "77",
                200,
                "Knowly",
                MENU,
            )

        with (
            patch("app.connectors.http_client", client),
            patch("app.outbound.reserve", return_value=None),
        ):
            self.assertEqual((await edit())["status"], "updated")
            response = httpx.Response(
                400, json={"ok": False, "description": "Bad Request: message is not modified"}
            )
            self.assertEqual((await edit())["status"], "unchanged")
            self.sent.assert_not_called()
            for status in (403, 429, 502):
                response = httpx.Response(status, json={"ok": False})
                with self.assertRaises(HTTPException):
                    await edit()
                self.sent.assert_not_called()
            response = httpx.Response(
                400, json={"ok": False, "description": "Bad Request: message to edit not found"}
            )
            self.assertEqual((await edit())["status"], "sent")
            self.sent.assert_awaited_once()
            self.sent.reset_mock()

            def timeout(request):
                raise httpx.ReadTimeout("ambiguous delivery", request=request)

            with patch("httpx.MockTransport", return_value=httpx.MockTransport(timeout)):
                with self.assertRaises(HTTPException):
                    await edit()
            self.sent.assert_not_called()
