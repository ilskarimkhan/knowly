"""Synthetic business updates must not enter the ordinary bot pipeline."""

import unittest

from app.db import db
from app.telegram_business_events import parse_business_update
from tests import test_connector_regressions as fixture


class BusinessMetadata(unittest.TestCase):
    def test_connection_fields_are_distinct_and_content_is_not_retained(self):
        event = parse_business_update(
            {
                "update_id": 0,
                "business_connection": {
                    "id": "connection-a",
                    "user": {"id": 9001, "first_name": "Private Name"},
                    "user_chat_id": 9001,
                    "is_enabled": True,
                    "rights": {"can_reply": True, "can_read_messages": True},
                },
            }
        )
        self.assertEqual(event.owner_telegram_id, 9001)
        self.assertTrue(event.enabled)
        self.assertTrue(event.can_reply)
        self.assertTrue(event.can_mark_read)
        self.assertNotIn("Private Name", repr(event))
        self.assertFalse(hasattr(event, "text"))

    def test_private_new_edit_and_delete_only_metadata(self):
        for kind in ("business_message", "edited_business_message"):
            event = parse_business_update(
                {
                    "update_id": 1,
                    kind: {
                        "business_connection_id": "connection-a",
                        "chat": {"id": 11, "type": "private"},
                        "message_id": 42,
                        "text": "private synthetic content",
                    },
                }
            )
            self.assertEqual(event.message_ids, (42,))
            self.assertFalse(hasattr(event, "text"))
        deletion = parse_business_update(
            {
                "update_id": 2,
                "deleted_business_messages": {
                    "business_connection_id": "connection-a",
                    "chat": {"id": 11, "type": "private"},
                    "message_ids": [42, 43],
                },
            }
        )
        self.assertEqual(deletion.message_ids, (42, 43))

    def test_rejects_mixed_updates_invalid_identifiers_and_non_private_chats(self):
        message = {
            "business_connection_id": "c",
            "chat": {"id": 11, "type": "private"},
            "message_id": 1,
        }
        bad = [
            {"update_id": 1, "business_message": message, "message": {}},
            {"update_id": True, "business_message": message},
            {"update_id": 1, "business_message": {**message, "chat": {"id": -1, "type": "group"}}},
            {
                "update_id": 1,
                "business_message": {**message, "business_connection_id": "bad\nsecret"},
            },
            {
                "update_id": 1,
                "deleted_business_messages": {
                    "business_connection_id": "c",
                    "chat": {"id": 11, "type": "private"},
                    "message_ids": [[1]],
                },
            },
        ]
        for payload in bad:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                parse_business_update(payload)


class BusinessWebhookIsolation(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.ConnectorRegressions.asyncSetUp
    asyncTearDown = fixture.ConnectorRegressions.asyncTearDown
    source = fixture.ConnectorRegressions.source

    async def test_business_and_mixed_updates_never_enter_ordinary_bot(self):
        source, _ = await self.source("telegram", ["77"])
        ordinary = {
            "message_id": 1,
            "date": 1,
            "from": {"id": 77},
            "chat": {"id": 77, "type": "private"},
            "text": "sensitive",
        }
        for kind in (
            "business_connection",
            "business_message",
            "edited_business_message",
            "deleted_business_messages",
        ):
            response = await self.client.post(
                f"/hooks/telegram/{source}",
                headers={"x-telegram-bot-api-secret-token": "s" * 32},
                json={"update_id": 1, "message": ordinary, kind: {}},
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["results"][0]["status"], "business_not_supported")
        for payload in (
            {"update_id": 2, "message": {**ordinary, "business_connection_id": "connection-a"}},
            {
                "update_id": 3,
                "callback_query": {
                    "message": {**ordinary, "business_connection_id": "connection-a"}
                },
            },
        ):
            response = await self.client.post(
                f"/hooks/telegram/{source}",
                headers={"x-telegram-bot-api-secret-token": "s" * 32},
                json=payload,
            )
            self.assertEqual(response.json()["results"][0]["status"], "business_not_supported")
        response = await self.client.post(
            f"/hooks/telegram/{source}", json={"update_id": 1, "business_message": {}}
        )
        self.assertEqual(response.status_code, 401)
        with db(read_only=True) as c:
            self.assertEqual(c.execute("SELECT count(*) AS n FROM messages").fetchone()["n"], 0)
            self.assertEqual(c.execute("SELECT count(*) AS n FROM jobs").fetchone()["n"], 0)
