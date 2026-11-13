import json
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.db import db
from app.document_qa import DocumentAnswerDraft, SupportedFinding
from tests import test_connector_regressions as fixtures
from tests.test_miniapp import signed


class SourceMessageQATests(unittest.IsolatedAsyncioTestCase):
    asyncTearDown = fixtures.ConnectorRegressions.asyncTearDown
    source = fixtures.ConnectorRegressions.source

    async def asyncSetUp(self):
        await fixtures.ConnectorRegressions.asyncSetUp(self)
        self.bot, creds = await self.source("telegram", ["77", "-456"])
        self.init = signed(creds["bot_token"])
        self.base = f"/mini/{self.bot}"
        self.text = "Преподаватель: сдать алгебру в пятницу до шести."
        self.message = self.insert(self.text)
        with db(write=True) as c:
            # The bot's private agent chat and the group source are distinct.
            c.execute(
                "UPDATE source_options SET agent_channels=? WHERE source_id=?",
                (json.dumps(["77"]), self.bot),
            )
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                (self.user, "groq", "chat", time.time() + 3600),
            )

    def insert(self, text, mode="source", date=None):
        ident = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (ident, self.user, self.bot, str(uuid4()), text),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (
                    ident,
                    self.user,
                    "-456",
                    str(uuid4()),
                    (date or datetime.now(timezone.utc)).isoformat(),
                    mode,
                ),
            )
        return ident

    async def preview(self, ident=None, init=None):
        return await self.client.post(
            self.base + "/source-message",
            json={"init_data": init or self.init, "message_id": ident or self.message},
        )

    def draft(self, quote="сдать алгебру в пятницу"):
        return DocumentAnswerDraft(
            findings=[SupportedFinding(statement="Срок — пятница.", quote=quote, fragment=1)]
        )

    async def ask(self, token, ident=None, rights=True):
        return await self.client.post(
            self.base + "/source-message/ask",
            json={
                "init_data": self.init,
                "message_id": ident or self.message,
                "question": "Когда сдавать?",
                "review_token": token,
                "confirms_rights": rights,
            },
        )

    async def ask_selected(self, messages, rights=True):
        return await self.client.post(
            self.base + "/source-messages/ask",
            json={
                "init_data": self.init,
                "messages": messages,
                "question": "Что задали?",
                "confirms_rights": rights,
            },
        )

    async def reviewed(self, ident):
        response = await self.preview(ident)
        self.assertEqual(response.status_code, 200, response.text)
        return {"message_id": ident, "review_token": response.json()["review_token"]}

    async def test_recent_metadata_preview_and_explicit_read_only_question(self):
        self.insert("Старое сообщение", date=datetime.now(timezone.utc) - timedelta(days=2))
        self.insert("Личная сессия", mode="personal")
        self.insert("Business сообщение", mode="business")
        listed = await self.client.post(
            self.base + "/source-messages", json={"init_data": self.init}
        )
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual([i["id"] for i in listed.json()["items"]], [self.message])
        self.assertNotIn(self.text, listed.text)
        self.assertEqual(listed.headers["cache-control"], "private, no-store")
        preview = await self.preview()
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()["text"], self.text)
        token = preview.json()["review_token"]
        mock = AsyncMock(return_value=self.draft())
        with patch("app.source_message_qa.ai.generate", mock):
            no_rights = await self.ask(token, rights=False)
            self.assertEqual(no_rights.status_code, 422, no_rights.text)
            self.assertEqual((await self.ask(token, rights=1)).status_code, 422)
            mock.assert_not_awaited()
            result = await self.ask(token)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["findings"][0]["quote"], "сдать алгебру в пятницу")
        self.assertFalse(result.json()["semantic_support_verified"])
        payload = mock.await_args.args[4]
        self.assertEqual(set(payload), {"question", "fragments"})
        self.assertEqual(payload["fragments"][0]["text"], self.text)
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM conversations WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )

    async def test_search_is_bounded_case_insensitive_and_respects_source_access(self):
        second = self.insert("Урок: АЛГЕБРА\n домашнее задание.")
        self.insert("алгебра два дня назад", date=datetime.now(timezone.utc) - timedelta(days=2))
        self.insert("алгебра личная сессия", mode="personal")
        self.insert("алгебра агент", mode="agent")
        with patch("app.source_message_qa.ai.generate", AsyncMock()) as model:
            response = await self.client.post(
                self.base + "/source-messages",
                json={"init_data": self.init, "query": "  алгебра   ДОМАШНЕЕ "},
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual([item["id"] for item in response.json()["items"]], [second])
            self.assertNotIn("домашнее задание", response.text)
            self.assertEqual(response.headers["cache-control"], "private, no-store")
            model.assert_not_awaited()
        for query in (" ", "a", "x" * 121):
            response = await self.client.post(
                self.base + "/source-messages", json={"init_data": self.init, "query": query}
            )
            self.assertEqual(response.status_code, 422, response.text)
        with db(write=True) as c:
            c.execute("UPDATE sources SET channels=? WHERE id=?", (json.dumps(["77"]), self.bot))
        response = await self.client.post(
            self.base + "/source-messages", json={"init_data": self.init, "query": "алгебра"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["items"], [])

    async def test_search_does_not_scan_older_than_100_records(self):
        for _ in range(100):
            self.insert("Другое сообщение")
        response = await self.client.post(
            self.base + "/source-messages", json={"init_data": self.init, "query": "алгебру"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["items"], [])
        self.assertEqual(response.json()["scan_limit"], 100)

    async def test_recent_chat_and_time_filters_exclude_unavailable_sources(self):
        with db(write=True) as c:
            c.execute(
                "UPDATE sources SET channels=? WHERE id=?",
                (json.dumps(["77", "-456", "-789"]), self.bot),
            )
        other_chat = self.insert("Алгебра в другом чате")
        old = self.insert(
            "Алгебра восемь часов назад", date=datetime.now(timezone.utc) - timedelta(hours=8)
        )
        forbidden = self.insert("Алгебра приватная")
        personal = self.insert("Алгебра личная", mode="personal")
        with db(write=True) as c:
            c.execute(
                "UPDATE message_details SET channel_id='-789' WHERE message_id=?", (other_chat,)
            )
            c.execute(
                "UPDATE message_details SET channel_id='-999' WHERE message_id=?", (forbidden,)
            )
        response = await self.client.post(
            self.base + "/source-messages",
            json={"init_data": self.init, "hours": 6, "chat_id": "-456", "query": "алгебр"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual([item["id"] for item in payload["items"]], [self.message])
        self.assertEqual(payload["hours"], 6)
        self.assertEqual(payload["channels"], ["-456", "-789"])
        self.assertNotIn(forbidden, response.text)
        self.assertNotIn(personal, response.text)
        self.assertNotIn(old, response.text)
        for extra in ({"hours": 25}, {"hours": "6"}, {"hours": 0}, {"chat_id": "-789 or 1=1"}):
            bad = await self.client.post(
                self.base + "/source-messages", json={"init_data": self.init, **extra}
            )
            self.assertEqual(bad.status_code, 422, bad.text)
        other = await self.client.post(
            self.base + "/source-messages",
            json={"init_data": self.init, "hours": 1, "chat_id": "-789"},
        )
        self.assertEqual([item["id"] for item in other.json()["items"]], [other_chat])
        with db(write=True) as c:
            c.execute(
                "UPDATE sources SET channels=? WHERE id=?", (json.dumps(["77", "-456"]), self.bot)
            )
        revoked = await self.client.post(
            self.base + "/source-messages", json={"init_data": self.init, "chat_id": "-789"}
        )
        self.assertEqual(revoked.json()["items"], [])
        self.assertNotIn("-789", revoked.json()["channels"])

    async def test_optional_noise_filter_counts_only_authorized_in_scope_messages(self):
        with db(write=True) as c:
            c.execute(
                "UPDATE sources SET channels=? WHERE id=?",
                (json.dumps(["77", "-456", "-789"]), self.bot),
            )
        now = datetime.now(timezone.utc)
        older = self.insert("Задание: решить номер 8", date=now - timedelta(seconds=10))
        latest = self.insert("Задание: решить номер 8", date=now)
        different_chat = self.insert("Задание: решить номер 8")
        short = self.insert("нет")
        forbidden = self.insert("ок")
        expired = self.insert("ок", date=datetime.now(timezone.utc) - timedelta(hours=30))
        with db(write=True) as c:
            c.execute(
                "UPDATE message_details SET channel_id='-789' WHERE message_id=?", (different_chat,)
            )
            c.execute(
                "UPDATE message_details SET channel_id='-999' WHERE message_id=?", (forbidden,)
            )
        all_results = await self.client.post(
            self.base + "/source-messages", json={"init_data": self.init}
        )
        self.assertEqual(all_results.status_code, 200)
        self.assertEqual(all_results.json()["hidden_low_signal"], 0)
        self.assertIn(older, [item["id"] for item in all_results.json()["items"]])
        self.assertIn(short, [item["id"] for item in all_results.json()["items"]])
        filtered = await self.client.post(
            self.base + "/source-messages", json={"init_data": self.init, "hide_low_signal": True}
        )
        self.assertEqual(filtered.status_code, 200, filtered.text)
        ids = [item["id"] for item in filtered.json()["items"]]
        self.assertEqual(filtered.json()["hidden_low_signal"], 2)
        self.assertIn(latest, ids)
        self.assertIn(different_chat, ids)
        for ident in (older, short, forbidden, expired):
            self.assertNotIn(ident, ids)
        by_query = await self.client.post(
            self.base + "/source-messages",
            json={"init_data": self.init, "hide_low_signal": True, "query": "Задание"},
        )
        self.assertEqual(by_query.json()["hidden_low_signal"], 1)
        invalid = await self.client.post(
            self.base + "/source-messages", json={"init_data": self.init, "hide_low_signal": "true"}
        )
        self.assertEqual(invalid.status_code, 422)

    async def test_selected_messages_answer_cites_each_reviewed_source(self):
        second = self.insert("Преподаватель: решить задачи по физике к среде.")
        messages = [await self.reviewed(self.message), await self.reviewed(second)]
        draft = DocumentAnswerDraft(
            findings=[
                SupportedFinding(
                    statement="Алгебра — в пятницу.",
                    quote="сдать алгебру в пятницу",
                    fragment=1,
                ),
                SupportedFinding(
                    statement="Физика — к среде.",
                    quote="решить задачи по физике к среде",
                    fragment=2,
                ),
            ]
        )
        with patch("app.source_message_qa.ai.generate", AsyncMock(return_value=draft)) as model:
            self.assertEqual((await self.ask_selected(messages, rights=False)).status_code, 422)
            self.assertEqual((await self.ask_selected([messages[0], messages[0]])).status_code, 422)
            self.assertEqual((await self.ask_selected(messages * 2)).status_code, 422)
            model.assert_not_awaited()
            response = await self.ask_selected(messages)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        findings = response.json()["findings"]
        self.assertEqual([item["message_id"] for item in findings], [self.message, second])
        self.assertEqual([item["channel_id"] for item in findings], ["-456", "-456"])
        self.assertFalse(response.json()["semantic_support_verified"])
        self.assertEqual(
            [item["text"] for item in model.await_args.args[4]["fragments"]],
            [self.text, "Преподаватель: решить задачи по физике к среде."],
        )

    async def test_selected_messages_reject_wrong_citation_and_stale_review(self):
        second = self.insert("Преподаватель: решить задачи по физике к среде.")
        messages = [await self.reviewed(self.message), await self.reviewed(second)]
        invalid = DocumentAnswerDraft(
            findings=[
                SupportedFinding(
                    statement="Алгебра — в пятницу.",
                    quote="сдать алгебру в пятницу",
                    fragment=2,
                )
            ]
        )
        with patch("app.source_message_qa.ai.generate", AsyncMock(return_value=invalid)):
            self.assertEqual((await self.ask_selected(messages)).status_code, 502)
        with db(write=True) as c:
            c.execute("UPDATE messages SET text=? WHERE id=?", ("Новое сообщение", second))
        with patch("app.source_message_qa.ai.generate", AsyncMock()) as model:
            response = await self.ask_selected(messages)
            self.assertEqual(response.status_code, 409, response.text)
            model.assert_not_awaited()

    async def test_selected_messages_revoke_during_model_discards_answer(self):
        second = self.insert("Преподаватель: решить задачи по физике к среде.")
        messages = [await self.reviewed(self.message), await self.reviewed(second)]

        async def revoke(*args, **kwargs):
            with db(write=True) as c:
                c.execute("UPDATE source_options SET enabled=0 WHERE source_id=?", (self.bot,))
            return self.draft()

        with patch("app.source_message_qa.ai.generate", side_effect=revoke):
            response = await self.ask_selected(messages)
        self.assertEqual(response.status_code, 403, response.text)
        self.assertNotIn("Срок — пятница", response.text)

    async def test_selected_message_edit_immediately_before_provider_is_blocked(self):
        from app.ai import check_pre_wire_guards

        second = self.insert("Преподаватель: решить задачи по физике к среде.")
        messages = [await self.reviewed(self.message), await self.reviewed(second)]

        async def edit_before_wire(*args, **kwargs):
            with db(write=True) as c:
                c.execute("UPDATE messages SET text=? WHERE id=?", ("Срок изменён", second))
            check_pre_wire_guards()
            self.fail("changed message reached the provider")

        with patch("app.source_message_qa.ai.generate", side_effect=edit_before_wire):
            response = await self.ask_selected(messages)
        self.assertEqual(response.status_code, 409, response.text)

    async def test_selected_messages_each_require_current_chat_access(self):
        second = self.insert("Преподаватель: решить задачи по физике к среде.")
        with db(write=True) as c:
            c.execute(
                "UPDATE sources SET channels=? WHERE id=?",
                (json.dumps(["77", "-456", "-457"]), self.bot),
            )
            c.execute(
                "UPDATE message_details SET channel_id=? WHERE message_id=?", ("-457", second)
            )
        messages = [await self.reviewed(self.message), await self.reviewed(second)]
        with db(write=True) as c:
            c.execute(
                "UPDATE sources SET channels=? WHERE id=?", (json.dumps(["77", "-456"]), self.bot)
            )
        with patch("app.source_message_qa.ai.generate", AsyncMock()) as model:
            response = await self.ask_selected(messages)
            self.assertEqual(response.status_code, 403, response.text)
            model.assert_not_awaited()

    async def test_wrong_binding_forbidden_modes_and_changed_preview(self):
        for mode in ("personal", "business", "agent"):
            ident = self.insert("Не нужно передавать модели", mode=mode)
            self.assertEqual((await self.preview(ident)).status_code, 404)
            self.assertEqual((await self.ask("0" * 64, ident)).status_code, 404)
        wrong = await self.preview(init=signed("123:test-token", uid=88))
        self.assertEqual(wrong.status_code, 403, wrong.text)
        token = (await self.preview()).json()["review_token"]
        with db(write=True) as c:
            c.execute(
                "UPDATE messages SET text=? WHERE id=?", ("Срок изменён на среду", self.message)
            )
        with patch("app.source_message_qa.ai.generate", AsyncMock()) as mock:
            result = await self.ask(token)
        self.assertEqual(result.status_code, 409, result.text)
        mock.assert_not_awaited()

    async def test_model_rechecks_source_and_consent_after_await_and_quotes(self):
        token = (await self.preview()).json()["review_token"]
        with patch(
            "app.source_message_qa.ai.generate",
            AsyncMock(return_value=self.draft("выдуманная цитата")),
        ):
            result = await self.ask(token)
        self.assertEqual(result.status_code, 502, result.text)

        async def revoke(*args, **kwargs):
            with db(write=True) as c:
                c.execute("UPDATE source_options SET enabled=0 WHERE source_id=?", (self.bot,))
            return self.draft()

        with patch("app.source_message_qa.ai.generate", side_effect=revoke):
            result = await self.ask(token)
        self.assertEqual(result.status_code, 403, result.text)

    async def test_warns_when_quote_and_claim_disagree_on_number(self):
        token = (await self.preview()).json()["review_token"]
        draft = DocumentAnswerDraft(
            findings=[
                SupportedFinding(
                    statement="Сдать 20 числа.", quote="сдать алгебру в пятницу", fragment=1
                )
            ]
        )
        with patch("app.source_message_qa.ai.generate", AsyncMock(return_value=draft)):
            result = await self.ask(token)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertIn("numbers_not_in_quote", result.json()["findings"][0]["comparison_warnings"])
        self.assertFalse(result.json()["semantic_support_verified"])

    async def test_missing_or_revoked_cloud_consent(self):
        token = (await self.preview()).json()["review_token"]
        with db(write=True) as c:
            c.execute("DELETE FROM cloud_grants WHERE user_id=?", (self.user,))
        with patch("app.source_message_qa.ai.generate", AsyncMock()) as mock:
            result = await self.ask(token)
        self.assertEqual(result.status_code, 403, result.text)
        mock.assert_not_awaited()

    async def test_new_revision_and_revoked_consent_block_response(self):
        token = (await self.preview()).json()["review_token"]
        with db(write=True) as c:
            old = c.execute(
                "SELECT external_id,occurred_at FROM message_details WHERE message_id=?",
                (self.message,),
            ).fetchone()
            newer = str(uuid4())
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (newer, self.user, self.bot, str(uuid4()), "Перенесли на среду"),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (
                    newer,
                    self.user,
                    "-456",
                    old["external_id"],
                    (datetime.fromisoformat(old["occurred_at"]) + timedelta(seconds=1)).isoformat(),
                    "source",
                ),
            )
        with patch("app.source_message_qa.ai.generate", AsyncMock()) as mock:
            result = await self.ask(token)
        self.assertEqual(result.status_code, 409, result.text)
        mock.assert_not_awaited()
        with db(write=True) as c:
            c.execute("DELETE FROM message_details WHERE message_id=?", (newer,))
            c.execute("DELETE FROM messages WHERE id=?", (newer,))

        async def revoke(*args, **kwargs):
            with db(write=True) as c:
                c.execute("DELETE FROM cloud_grants WHERE user_id=?", (self.user,))
            return self.draft()

        with patch("app.source_message_qa.ai.generate", side_effect=revoke):
            result = await self.ask(token)
        self.assertEqual(result.status_code, 403, result.text)

    async def test_access_is_checked_at_pre_wire_guard(self):
        from app.ai import check_pre_wire_guards

        token = (await self.preview()).json()["review_token"]

        async def revoke_before_wire(*args, **kwargs):
            with db(write=True) as c:
                c.execute("UPDATE source_options SET enabled=0 WHERE source_id=?", (self.bot,))
            check_pre_wire_guards()
            self.fail("revoked source reached the provider")

        with patch("app.source_message_qa.ai.generate", side_effect=revoke_before_wire):
            result = await self.ask(token)
        self.assertEqual(result.status_code, 403, result.text)

    async def test_webhook_to_review_and_newer_edit_blocks_queued_extraction(self):
        from app.models import Extraction
        from app.worker import dispatch

        stamp = int(time.time())
        payload = {
            "update_id": 100,
            "message": {
                "message_id": 700,
                "date": stamp,
                "chat": {"id": -456, "type": "group"},
                "from": {"id": 55},
                "text": self.text,
            },
        }

        async def webhook(data):
            return await self.client.post(
                "/hooks/telegram/" + self.bot,
                headers={"x-telegram-bot-api-secret-token": "s" * 32},
                json=data,
            )

        incoming = await webhook(payload)
        self.assertEqual(incoming.status_code, 200, incoming.text)
        received = incoming.json()["results"][0]
        message, job_id = received["id"], received["job_id"]
        with db(read_only=True) as c:
            job = dict(c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())
        self.assertEqual(job["kind"], "extract")
        listing = await self.client.post(
            self.base + "/source-messages", json={"init_data": self.init}
        )
        self.assertIn(message, [item["id"] for item in listing.json()["items"]])
        seen = await self.preview(message)
        self.assertEqual(seen.status_code, 200, seen.text)
        with patch("app.source_message_qa.ai.generate", AsyncMock(return_value=self.draft())):
            result = await self.ask(seen.json()["review_token"], ident=message)
        self.assertEqual(result.status_code, 200, result.text)

        edited = await webhook(
            {
                "update_id": 101,
                "edited_message": {
                    **payload["message"],
                    "edit_date": stamp + 1,
                    "text": "Сдать в среду.",
                },
            }
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual((await self.preview(message)).status_code, 409)
        with patch("app.service.ai.generate", AsyncMock(return_value=Extraction())) as model:
            result = await dispatch(job)
        self.assertEqual(result["status"], "discarded")
        model.assert_not_awaited()

    async def test_source_edit_during_extraction_discards_old_response(self):
        from app.models import Extraction
        from app.service import extract_message

        async def edit_before_response(*args, **kwargs):
            with db(write=True) as c:
                old = c.execute(
                    "SELECT external_id,occurred_at FROM message_details WHERE message_id=?",
                    (self.message,),
                ).fetchone()
                newer = str(uuid4())
                c.execute(
                    "INSERT INTO messages VALUES(?,?,?,?,?)",
                    (newer, self.user, self.bot, str(uuid4()), "Срок изменён"),
                )
                c.execute(
                    "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                    (
                        newer,
                        self.user,
                        "-456",
                        old["external_id"],
                        (
                            datetime.fromisoformat(old["occurred_at"]) + timedelta(seconds=1)
                        ).isoformat(),
                        "source",
                    ),
                )
            return Extraction()

        with patch("app.service.ai.generate", side_effect=edit_before_response):
            result = await extract_message(self.user, self.message)
        self.assertEqual(result["status"], "discarded")

    async def test_source_edit_immediately_before_wire_blocks_old_text(self):
        from app.ai import check_pre_wire_guards
        from app.service import extract_message

        async def edit_before_wire(*args, **kwargs):
            with db(write=True) as c:
                old = c.execute(
                    "SELECT external_id,occurred_at FROM message_details WHERE message_id=?",
                    (self.message,),
                ).fetchone()
                newer = str(uuid4())
                c.execute(
                    "INSERT INTO messages VALUES(?,?,?,?,?)",
                    (newer, self.user, self.bot, str(uuid4()), "Изменение срока"),
                )
                c.execute(
                    "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                    (
                        newer,
                        self.user,
                        "-456",
                        old["external_id"],
                        (
                            datetime.fromisoformat(old["occurred_at"]) + timedelta(seconds=1)
                        ).isoformat(),
                        "source",
                    ),
                )
            check_pre_wire_guards()
            self.fail("stale source text reached the provider")

        with patch("app.service.ai.generate", side_effect=edit_before_wire):
            result = await extract_message(self.user, self.message)
        self.assertEqual(result["status"], "discarded")
