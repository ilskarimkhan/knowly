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
