"""Tests for Telegram Business event ingestion, rules filtering, dedup, edits, deletions, and Mini App UI."""

import json
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

from app.db import db
from app.security import encrypt
from tests import test_telegram_business_preview as fixture
from tests.test_miniapp import signed


class BusinessIngestTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await fixture.BusinessPreview.asyncSetUp(self)
        # Collection is disabled in the application until a real per-binding
        # consent mechanism exists. Exercise the dormant processor explicitly.
        self.ingestion_patch = patch(
            "app.telegram_business_ingest._collection_permitted", return_value=True
        )
        self.ingestion_patch.start()
        self.addCleanup(self.ingestion_patch.stop)

    asyncTearDown = fixture.BusinessPreview.asyncTearDown
    source = fixture.BusinessPreview.source
    provider = fixture.BusinessPreview.provider

    async def bind_and_rules(
        self, source, rules=None, conn_id="private-conn-1", expected_version=0
    ):
        provider = self.provider(id=conn_id)
        with (
            patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}),
            patch("app.connectors.request_json", AsyncMock(return_value=provider)),
        ):
            res = await self.client.post(
                "/api/telegram-business/binding",
                json={
                    "source_id": source,
                    "connection_id": conn_id,
                    "expected_version": expected_version,
                    "acknowledges_no_monitoring": True,
                },
            )
            self.assertEqual(res.status_code, 200, res.text)
            new_ver = res.json()["version"]
            if rules is not None:
                res2 = await self.client.put(
                    f"/api/telegram-business/binding/{source}/rules",
                    json={"expected_version": new_ver, "rules": rules},
                )
                self.assertEqual(res2.status_code, 200, res2.text)

    async def post_hook(self, source, creds, payload):
        return await self.client.post(
            f"/hooks/telegram/{source}",
            headers={"x-telegram-bot-api-secret-token": creds["webhook_secret"]},
            json=payload,
        )

    async def test_collection_closed_but_deletion_and_revocation_remain_active(self):
        source, creds = await self.source("telegram", ["77"])
        await self.bind_and_rules(
            source, rules=[{"chat_id": "123", "topic": "study", "match_all": True}]
        )
        original = {
            "business_connection_id": "private-conn-1",
            "chat": {"id": 123, "type": "private"},
            "message_id": 10,
            "text": "sensitive content",
            "from": {"id": 123},
        }
        accepted = await self.post_hook(
            source, creds, {"update_id": 1, "business_message": original}
        )
        ident = accepted.json()["results"][0]["id"]
        with patch("app.telegram_business_ingest._collection_permitted", return_value=False):
            blocked = await self.post_hook(
                source, creds, {"update_id": 2, "business_message": {**original, "message_id": 11}}
            )
            self.assertEqual(blocked.json()["results"][0]["status"], "collection_disabled")
            with db(read_only=True) as c:
                self.assertEqual(
                    c.execute(
                        "SELECT COUNT(*) AS n FROM messages WHERE source_id=?", (source,)
                    ).fetchone()["n"],
                    1,
                )
            deleted = await self.post_hook(
                source,
                creds,
                {
                    "update_id": 3,
                    "deleted_business_messages": {
                        "business_connection_id": "private-conn-1",
                        "chat": {"id": 123, "type": "private"},
                        "message_ids": [10],
                    },
                },
            )
            self.assertEqual(deleted.json()["results"][0]["count"], 1)
            with db(read_only=True) as c:
                self.assertIsNone(
                    c.execute("SELECT id FROM messages WHERE id=?", (ident,)).fetchone()
                )
                self.assertIsNotNone(
                    c.execute(
                        "SELECT 1 FROM origin_tombstones WHERE user_id=? AND origin_kind='message' AND origin_id=?",
                        (self.user, ident),
                    ).fetchone()
                )
            result = await self.post_hook(
                source,
                creds,
                {
                    "update_id": 4,
                    "business_connection": {
                        "id": "private-conn-1",
                        "user": {"id": 77},
                        "user_chat_id": 77,
                        "is_enabled": False,
                    },
                },
            )
            self.assertEqual(result.json()["results"][0]["status"], "connection_disabled")

    async def test_edit_still_retires_existing_content_when_collection_closed(self):
        source, creds = await self.source("telegram", ["77"])
        await self.bind_and_rules(
            source, rules=[{"chat_id": "123", "topic": "study", "match_all": True}]
        )
        original = {
            "business_connection_id": "private-conn-1",
            "chat": {"id": 123, "type": "private"},
            "message_id": 25,
            "text": "old private text",
            "from": {"id": 123},
        }
        accepted = await self.post_hook(
            source, creds, {"update_id": 1, "business_message": original}
        )
        ident = accepted.json()["results"][0]["id"]
        with patch("app.telegram_business_ingest._collection_permitted", return_value=False):
            edited = await self.post_hook(
                source,
                creds,
                {"update_id": 2, "edited_business_message": {**original, "text": "replacement"}},
            )
            self.assertEqual(edited.json()["results"][0]["status"], "revoked_by_edit")
            with db(read_only=True) as c:
                self.assertIsNone(
                    c.execute("SELECT id FROM messages WHERE id=?", (ident,)).fetchone()
                )
                self.assertIsNotNone(
                    c.execute(
                        "SELECT 1 FROM origin_tombstones WHERE user_id=? AND origin_kind='message' AND origin_id=?",
                        (self.user, ident),
                    ).fetchone()
                )
        late = await self.post_hook(source, creds, {"update_id": 3, "business_message": original})
        self.assertEqual(late.json()["results"][0]["status"], "retired")

    def test_collection_is_not_activated_by_setting_a_process_flag(self):
        self.ingestion_patch.stop()
        from app.telegram_business_ingest import _collection_permitted

        with patch.dict(
            os.environ,
            {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1", "KNOWLY_TELEGRAM_BUSINESS_INGEST": "1"},
        ):
            self.assertFalse(_collection_permitted())

    async def test_unsupported_chat_type_rejected(self):
        source, creds = await self.source("telegram", ["77"])
        res = await self.post_hook(
            source,
            creds,
            {
                "update_id": 1,
                "business_message": {
                    "business_connection_id": "c1",
                    "chat": {"id": -100123456, "type": "supergroup"},
                    "message_id": 10,
                    "text": "test",
                },
            },
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["results"][0]["status"], "unsupported_chat_type")

    async def test_binding_not_active_and_disabled_source(self):
        source, creds = await self.source("telegram", ["77"])
        msg = {
            "business_connection_id": "private-conn-1",
            "chat": {"id": 123, "type": "private"},
            "message_id": 10,
            "text": "hello",
        }
        res = await self.post_hook(source, creds, {"update_id": 1, "business_message": msg})
        self.assertEqual(res.json()["results"][0]["status"], "binding_not_active")

        await self.bind_and_rules(
            source,
            rules=[{"chat_id": "123", "topic": "study", "match_all": True}],
        )

        with db(write=True) as c:
            c.execute("UPDATE source_options SET enabled=0 WHERE source_id=?", (source,))
        res_disabled = await self.post_hook(
            source, creds, {"update_id": 2, "business_message": msg}
        )
        self.assertEqual(res_disabled.json()["results"][0]["status"], "discarded")

    async def test_secret_change_revokes_binding(self):
        source, creds = await self.source("telegram", ["77"])
        await self.bind_and_rules(
            source,
            rules=[{"chat_id": "123", "topic": "study", "match_all": True}],
        )
        # Update source secret with valid new token, keeping same webhook secret
        new_secret = {
            "bot_token": "999:new_token",
            "webhook_secret": creds["webhook_secret"],
        }
        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE source_id=?",
                (encrypt(json.dumps(new_secret)), source),
            )
        msg = {
            "business_connection_id": "private-conn-1",
            "chat": {"id": 123, "type": "private"},
            "message_id": 10,
            "text": "hello",
        }
        res = await self.post_hook(source, creds, {"update_id": 1, "business_message": msg})
        self.assertEqual(res.json()["results"][0]["status"], "binding_revoked")
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT revoked FROM telegram_business_bindings WHERE source_id=?", (source,)
            ).fetchone()
            self.assertEqual(row["revoked"], 1)

    async def test_owner_unlink_revokes(self):
        source, creds = await self.source("telegram", ["77"])
        await self.bind_and_rules(
            source,
            rules=[{"chat_id": "123", "topic": "study", "match_all": True}],
        )
        # Remove owner (77) from source_options.agent_channels
        with db(write=True) as c:
            c.execute("UPDATE source_options SET agent_channels='[]' WHERE source_id=?", (source,))
        msg = {
            "business_connection_id": "private-conn-1",
            "chat": {"id": 123, "type": "private"},
            "message_id": 10,
            "text": "hello",
        }
        res = await self.post_hook(source, creds, {"update_id": 1, "business_message": msg})
        self.assertEqual(res.json()["results"][0]["status"], "owner_unlinked")
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT revoked FROM telegram_business_bindings WHERE source_id=?", (source,)
            ).fetchone()
            self.assertEqual(row["revoked"], 1)

    async def test_connection_id_mismatch(self):
        source, creds = await self.source("telegram", ["77"])
        await self.bind_and_rules(
            source,
            rules=[{"chat_id": "123", "topic": "study", "match_all": True}],
            conn_id="private-conn-1",
        )
        msg = {
            "business_connection_id": "wrong-connection-id",
            "chat": {"id": 123, "type": "private"},
            "message_id": 10,
            "text": "hello",
        }
        res = await self.post_hook(source, creds, {"update_id": 1, "business_message": msg})
        self.assertEqual(res.json()["results"][0]["status"], "connection_mismatch")

    async def test_business_connection_events(self):
        source, creds = await self.source("telegram", ["77"])
        await self.bind_and_rules(
            source,
            rules=[{"chat_id": "123", "topic": "study", "match_all": True}],
            conn_id="private-conn-1",
        )
        # Active matching connection event
        res_active = await self.post_hook(
            source,
            creds,
            {
                "update_id": 1,
                "business_connection": {
                    "id": "private-conn-1",
                    "user": {"id": 77},
                    "user_chat_id": 77,
                    "date": int(datetime.now(timezone.utc).timestamp()),
                    "can_reply": True,
                    "is_enabled": True,
                },
            },
        )
        self.assertEqual(res_active.json()["results"][0]["status"], "connection_active")

        # Owner mismatch revokes
        res_mismatch = await self.post_hook(
            source,
            creds,
            {
                "update_id": 2,
                "business_connection": {
                    "id": "private-conn-1",
                    "user": {"id": 999},
                    "user_chat_id": 999,
                    "date": int(datetime.now(timezone.utc).timestamp()),
                    "can_reply": True,
                    "is_enabled": True,
                },
            },
        )
        self.assertEqual(res_mismatch.json()["results"][0]["status"], "owner_mismatch")
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT revoked, version FROM telegram_business_bindings WHERE source_id=?",
                (source,),
            ).fetchone()
            self.assertEqual(row["revoked"], 1)
            current_ver = row["version"]

        # Re-bind with updated expected_version, then test disabled connection event
        await self.bind_and_rules(
            source,
            rules=[{"chat_id": "123", "topic": "study", "match_all": True}],
            conn_id="private-conn-1",
            expected_version=current_ver,
        )
        res_disabled = await self.post_hook(
            source,
            creds,
            {
                "update_id": 3,
                "business_connection": {
                    "id": "private-conn-1",
                    "user": {"id": 77},
                    "user_chat_id": 77,
                    "date": int(datetime.now(timezone.utc).timestamp()),
                    "can_reply": True,
                    "is_enabled": False,
                },
            },
        )
        self.assertEqual(res_disabled.json()["results"][0]["status"], "connection_disabled")
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT revoked FROM telegram_business_bindings WHERE source_id=?", (source,)
            ).fetchone()
            self.assertEqual(row["revoked"], 1)

    async def test_rule_filtering_direction_and_keywords(self):
        source, creds = await self.source("telegram", ["77"])
        rules = [
            {
                "chat_id": "123",
                "topic": "study",
                "direction": "incoming",
                "include": ["алгебра"],
                "exclude": ["спойлер"],
            }
        ]
        await self.bind_and_rules(source, rules=rules, conn_id="private-conn-1")

        # 1. Chat not in rules (chat 456)
        res_not_allowed = await self.post_hook(
            source,
            creds,
            {
                "update_id": 1,
                "business_message": {
                    "business_connection_id": "private-conn-1",
                    "chat": {"id": 456, "type": "private"},
                    "from": {"id": 888},
                    "message_id": 1,
                    "text": "алгебра урок",
                },
            },
        )
        self.assertEqual(res_not_allowed.json()["results"][0]["status"], "chat_not_allowed")

        # 2. Chat 123, but outgoing while rule is incoming
        res_dir_mismatch = await self.post_hook(
            source,
            creds,
            {
                "update_id": 2,
                "business_message": {
                    "business_connection_id": "private-conn-1",
                    "chat": {"id": 123, "type": "private"},
                    "from": {"id": 77},
                    "message_id": 2,
                    "text": "алгебра задание",
                },
            },
        )
        self.assertEqual(res_dir_mismatch.json()["results"][0]["status"], "rule_mismatch")

        # 3. Chat 123, incoming, but contains excluded keyword "спойлер"
        res_excluded = await self.post_hook(
            source,
            creds,
            {
                "update_id": 3,
                "business_message": {
                    "business_connection_id": "private-conn-1",
                    "chat": {"id": 123, "type": "private"},
                    "from": {"id": 888},
                    "message_id": 3,
                    "text": "алгебра спойлер к задаче",
                },
            },
        )
        self.assertEqual(res_excluded.json()["results"][0]["status"], "rule_mismatch")

        # 4. Chat 123, incoming, but lacks include keyword "алгебра"
        res_missing_include = await self.post_hook(
            source,
            creds,
            {
                "update_id": 4,
                "business_message": {
                    "business_connection_id": "private-conn-1",
                    "chat": {"id": 123, "type": "private"},
                    "from": {"id": 888},
                    "message_id": 4,
                    "text": "геометрия параграф 12",
                },
            },
        )
        self.assertEqual(res_missing_include.json()["results"][0]["status"], "rule_mismatch")

        # 5. Matching message -> accepted
        res_ok = await self.post_hook(
            source,
            creds,
            {
                "update_id": 5,
                "business_message": {
                    "business_connection_id": "private-conn-1",
                    "chat": {"id": 123, "type": "private"},
                    "from": {"id": 888},
                    "message_id": 5,
                    "text": "алгебра: решить уравнения 1-5",
                },
            },
        )
        self.assertEqual(res_ok.json()["results"][0]["status"], "accepted")
        msg_id = res_ok.json()["results"][0]["id"]
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT m.id,m.text,d.channel_id,d.mode FROM messages m JOIN message_details d ON d.message_id=m.id WHERE m.id=?",
                (msg_id,),
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["text"], "алгебра: решить уравнения 1-5")
            self.assertEqual(row["channel_id"], "123")
            self.assertEqual(row["mode"], "business")

    async def test_deduplication(self):
        source, creds = await self.source("telegram", ["77"])
        await self.bind_and_rules(
            source,
            rules=[{"chat_id": "123", "topic": "study", "match_all": True}],
            conn_id="private-conn-1",
        )
        msg_payload = {
            "update_id": 1,
            "business_message": {
                "business_connection_id": "private-conn-1",
                "chat": {"id": 123, "type": "private"},
                "from": {"id": 888},
                "message_id": 42,
                "text": "test dedup",
            },
        }
        res1 = await self.post_hook(source, creds, msg_payload)
        self.assertEqual(res1.json()["results"][0]["status"], "accepted")
        first_id = res1.json()["results"][0]["id"]

        # Re-send same message
        res2 = await self.post_hook(source, creds, msg_payload)
        self.assertEqual(res2.json()["results"][0]["status"], "duplicate")
        self.assertEqual(res2.json()["results"][0]["id"], first_id)

        with db(read_only=True) as c:
            count = c.execute(
                "SELECT count(*) as n FROM messages WHERE source_id=?", (source,)
            ).fetchone()["n"]
            self.assertEqual(count, 1)

    async def test_edited_business_message(self):
        source, creds = await self.source("telegram", ["77"])
        rules = [
            {
                "chat_id": "123",
                "topic": "study",
                "direction": "incoming",
                "include": ["алгебра"],
                "exclude": ["спойлер"],
            }
        ]
        await self.bind_and_rules(source, rules=rules, conn_id="private-conn-1")

        # Ingest initial message
        create_res = await self.post_hook(
            source,
            creds,
            {
                "update_id": 1,
                "business_message": {
                    "business_connection_id": "private-conn-1",
                    "chat": {"id": 123, "type": "private"},
                    "from": {"id": 888},
                    "message_id": 50,
                    "text": "алгебра задание 1",
                },
            },
        )
        msg_id = create_res.json()["results"][0]["id"]

        # Even a matching edit retires the old origin until ordering is supported.
        edit_ok = await self.post_hook(
            source,
            creds,
            {
                "update_id": 2,
                "edited_business_message": {
                    "business_connection_id": "private-conn-1",
                    "chat": {"id": 123, "type": "private"},
                    "from": {"id": 888},
                    "message_id": 50,
                    "text": "алгебра задание 1 и 2",
                },
            },
        )
        self.assertEqual(edit_ok.json()["results"][0]["status"], "revoked_by_edit")
        with db(read_only=True) as c:
            row = c.execute("SELECT text FROM messages WHERE id=?", (msg_id,)).fetchone()
            self.assertIsNone(row)

        # Edit violates rule (adds "спойлер") -> revoked_by_edit and purged from DB
        edit_violates = await self.post_hook(
            source,
            creds,
            {
                "update_id": 3,
                "edited_business_message": {
                    "business_connection_id": "private-conn-1",
                    "chat": {"id": 123, "type": "private"},
                    "from": {"id": 888},
                    "message_id": 50,
                    "text": "алгебра спойлер решения",
                },
            },
        )
        self.assertEqual(edit_violates.json()["results"][0]["status"], "revoked_by_edit")
        with db(read_only=True) as c:
            self.assertIsNone(c.execute("SELECT id FROM messages WHERE id=?", (msg_id,)).fetchone())
            self.assertIsNone(
                c.execute(
                    "SELECT message_id FROM message_details WHERE message_id=?", (msg_id,)
                ).fetchone()
            )
            tomb = c.execute(
                "SELECT 1 FROM origin_tombstones WHERE origin_kind='message' AND origin_id=?",
                (msg_id,),
            ).fetchone()
            self.assertIsNotNone(tomb)

        late_original = await self.post_hook(
            source,
            creds,
            {
                "update_id": 1,
                "business_message": {
                    "business_connection_id": "private-conn-1",
                    "chat": {"id": 123, "type": "private"},
                    "from": {"id": 888},
                    "message_id": 50,
                    "text": "алгебра задание 1",
                },
            },
        )
        self.assertEqual(late_original.json()["results"][0]["status"], "retired")

    async def test_delete_before_delivery_blocks_late_original(self):
        source, creds = await self.source("telegram", ["77"])
        await self.bind_and_rules(
            source, rules=[{"chat_id": "123", "topic": "study", "match_all": True}]
        )
        deleted = {
            "business_connection_id": "private-conn-1",
            "chat": {"id": 123, "type": "private"},
            "message_ids": [99],
        }
        result = await self.post_hook(
            source, creds, {"update_id": 2, "deleted_business_messages": deleted}
        )
        self.assertEqual(result.json()["results"][0]["status"], "deleted")
        msg = {
            "business_connection_id": "private-conn-1",
            "chat": {"id": 123, "type": "private"},
            "message_id": 99,
            "text": "late",
        }
        result = await self.post_hook(source, creds, {"update_id": 1, "business_message": msg})
        self.assertEqual(result.json()["results"][0]["status"], "retired")
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute("SELECT id FROM messages WHERE source_id=?", (source,)).fetchone()
            )

    async def test_rule_change_and_revoke_retire_existing_messages(self):
        source, creds = await self.source("telegram", ["77"])
        rules = [{"chat_id": "123", "topic": "study", "match_all": True}]
        await self.bind_and_rules(source, rules=rules)
        message = {
            "business_connection_id": "private-conn-1",
            "chat": {"id": 123, "type": "private"},
            "from": {"id": 888},
            "message_id": 101,
            "text": "private",
        }
        accepted = await self.post_hook(
            source, creds, {"update_id": 1, "business_message": message}
        )
        ident = accepted.json()["results"][0]["id"]
        with db(read_only=True) as c:
            version = c.execute(
                "SELECT version FROM telegram_business_bindings WHERE source_id=?", (source,)
            ).fetchone()["version"]
        with patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}):
            response = await self.client.put(
                f"/api/telegram-business/binding/{source}/rules",
                json={"expected_version": version, "rules": rules},
            )
        self.assertEqual(response.status_code, 200, response.text)
        retry = await self.post_hook(source, creds, {"update_id": 1, "business_message": message})
        self.assertEqual(retry.json()["results"][0]["status"], "retired")
        with db(read_only=True) as c:
            self.assertIsNone(c.execute("SELECT id FROM messages WHERE id=?", (ident,)).fetchone())
            self.assertIsNotNone(
                c.execute(
                    "SELECT 1 FROM origin_tombstones WHERE user_id=? AND origin_kind='message' AND origin_id=?",
                    (self.user, ident),
                ).fetchone()
            )

        message["message_id"] = 102
        second = await self.post_hook(source, creds, {"update_id": 2, "business_message": message})
        second_id = second.json()["results"][0]["id"]
        response = await self.client.post(
            f"/api/telegram-business/binding/{source}/revoke",
            json={"expected_version": version + 1},
        )
        self.assertEqual(response.status_code, 200, response.text)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute("SELECT id FROM messages WHERE id=?", (second_id,)).fetchone()
            )
            self.assertIsNotNone(
                c.execute(
                    "SELECT 1 FROM origin_tombstones WHERE user_id=? AND origin_kind='message' AND origin_id=?",
                    (self.user, second_id),
                ).fetchone()
            )

    async def test_miniapp_rules_change_retires_messages(self):
        source, creds = await self.source("telegram", ["77"])
        rules = [{"chat_id": "123", "topic": "study", "match_all": True}]
        await self.bind_and_rules(source, rules=rules)
        message = {
            "business_connection_id": "private-conn-1",
            "chat": {"id": 123, "type": "private"},
            "message_id": 103,
            "text": "private",
        }
        saved = await self.post_hook(source, creds, {"update_id": 1, "business_message": message})
        ident = saved.json()["results"][0]["id"]
        with db(read_only=True) as c:
            version = c.execute(
                "SELECT version FROM telegram_business_bindings WHERE source_id=?", (source,)
            ).fetchone()["version"]
        with patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}):
            result = await self.client.post(
                f"/mini/{source}/telegram-business/rules",
                json={
                    "init_data": signed(creds["bot_token"]),
                    "expected_version": version,
                    "rules": rules,
                },
            )
        self.assertEqual(result.status_code, 200, result.text)
        with db(read_only=True) as c:
            self.assertIsNone(c.execute("SELECT id FROM messages WHERE id=?", (ident,)).fetchone())

    async def test_deleted_business_messages(self):
        source, creds = await self.source("telegram", ["77"])
        await self.bind_and_rules(
            source,
            rules=[{"chat_id": "123", "topic": "study", "match_all": True}],
            conn_id="private-conn-1",
        )
        create_res = await self.post_hook(
            source,
            creds,
            {
                "update_id": 1,
                "business_message": {
                    "business_connection_id": "private-conn-1",
                    "chat": {"id": 123, "type": "private"},
                    "from": {"id": 888},
                    "message_id": 60,
                    "text": "to be deleted",
                },
            },
        )
        msg_id = create_res.json()["results"][0]["id"]

        del_res = await self.post_hook(
            source,
            creds,
            {
                "update_id": 2,
                "deleted_business_messages": {
                    "business_connection_id": "private-conn-1",
                    "chat": {"id": 123, "type": "private"},
                    "message_ids": [60],
                },
            },
        )
        self.assertEqual(del_res.json()["results"][0]["status"], "deleted")
        self.assertEqual(del_res.json()["results"][0]["count"], 1)

        with db(read_only=True) as c:
            self.assertIsNone(c.execute("SELECT id FROM messages WHERE id=?", (msg_id,)).fetchone())
            self.assertIsNone(
                c.execute(
                    "SELECT message_id FROM message_details WHERE message_id=?", (msg_id,)
                ).fetchone()
            )
            tomb = c.execute(
                "SELECT 1 FROM origin_tombstones WHERE origin_kind='message' AND origin_id=?",
                (msg_id,),
            ).fetchone()
            self.assertIsNotNone(tomb)

    async def test_miniapp_business_endpoints(self):
        source, creds = await self.source("telegram", ["77"])
        token = creds["bot_token"]

        # 1. Read before configured
        get_res1 = await self.client.post(
            f"/mini/{source}/telegram-business",
            json={"init_data": signed(token)},
        )
        self.assertEqual(get_res1.status_code, 200)
        self.assertFalse(get_res1.json()["configured"])
        self.assertEqual(get_res1.json()["status"], "not_configured")

        # 2. Configure binding via API
        await self.bind_and_rules(
            source,
            rules=[{"chat_id": "123", "topic": "study", "match_all": True}],
            conn_id="private-conn-1",
        )

        # 3. Read configured state via Mini App
        get_res2 = await self.client.post(
            f"/mini/{source}/telegram-business",
            json={"init_data": signed(token)},
        )
        self.assertEqual(get_res2.status_code, 200)
        self.assertTrue(get_res2.json()["configured"])
        self.assertEqual(get_res2.json()["version"], 2)
        self.assertEqual(len(get_res2.json()["rules"]), 1)
        self.assertEqual(get_res2.json()["rules"][0]["chat_id"], "123")

        # 4. Update rules via Mini App
        with patch.dict(os.environ, {"KNOWLY_TELEGRAM_BUSINESS_PREVIEW": "1"}):
            # Invalid chat ID (non-positive / non-decimal)
            bad_rules = await self.client.post(
                f"/mini/{source}/telegram-business/rules",
                json={
                    "init_data": signed(token),
                    "expected_version": 2,
                    "rules": [{"chat_id": "-123", "topic": "study", "match_all": True}],
                },
            )
            self.assertEqual(bad_rules.status_code, 422)

            # Valid update
            new_rules = [
                {"chat_id": "123", "topic": "study", "match_all": True},
                {"chat_id": "456", "topic": "work", "match_all": True},
            ]
            save_res = await self.client.post(
                f"/mini/{source}/telegram-business/rules",
                json={
                    "init_data": signed(token),
                    "expected_version": 2,
                    "rules": new_rules,
                },
            )
            self.assertEqual(save_res.status_code, 200, save_res.text)
            self.assertEqual(save_res.json()["version"], 3)
            self.assertEqual(len(save_res.json()["rules"]), 2)

            # Stale version fails
            stale_res = await self.client.post(
                f"/mini/{source}/telegram-business/rules",
                json={
                    "init_data": signed(token),
                    "expected_version": 2,
                    "rules": new_rules,
                },
            )
            self.assertEqual(stale_res.status_code, 409)

        # 5. Revoke via Mini App
        revoke_res = await self.client.post(
            f"/mini/{source}/telegram-business/revoke",
            json={"init_data": signed(token), "expected_version": 3},
        )
        self.assertEqual(revoke_res.status_code, 200)
        self.assertEqual(revoke_res.json()["status"], "revoked")
        self.assertEqual(revoke_res.json()["version"], 4)

        # Read after revoke
        get_res3 = await self.client.post(
            f"/mini/{source}/telegram-business",
            json={"init_data": signed(token)},
        )
        self.assertEqual(get_res3.json()["status"], "revoked")
        self.assertEqual(get_res3.json()["rules"], [])
