import hashlib
import hmac
import json
import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet

from app.connectors import bind_private, download_attachment, fetch_teams_message
from app.db import db
from app.main import app
from app.models import Message


class ConnectorRegressions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.user = str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "DATABASE_URL": "",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
                "META_GRAPH_VERSION": "v23.0",
            },
            clear=True,
        )
        self.env.start()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
            )
        self.client = httpx.AsyncClient(
            # The application's ingress counters live across test cases.
            # Each fixture represents a distinct peer, while requests within
            # a case still share one address and exercise the real limiter.
            transport=httpx.ASGITransport(app=app, client=("test-" + self.user, 12345)),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        self.env.stop()
        try:
            self.tmp.cleanup()
        except Exception:
            pass

    async def source(self, platform, channels=()):
        response = await self.client.post(
            "/api/sources",
            json={
                "platform": platform,
                "allowed_channels": list(channels),
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        source = response.json()["id"]
        if channels:
            # Fixture represents an already completed private link handshake.
            with db(write=True) as c:
                c.execute(
                    "UPDATE source_options SET agent_channels=? WHERE source_id=?",
                    (json.dumps(list(channels)), source),
                )
        credentials = {
            "telegram": {"bot_token": "123:test-token", "webhook_secret": "s" * 32},
            "whatsapp": {
                "access_token": "private-meta-token",
                "phone_number_id": "business-123",
                "app_secret": "meta-app-secret",
                "verify_token": "v" * 32,
            },
            "ms_teams": {
                "tenant_id": "tenant",
                "client_id": "app",
                "client_secret": "secret",
                "client_state": "c" * 32,
            },
        }[platform]
        response = await self.client.put(f"/api/sources/{source}/credentials", json=credentials)
        self.assertEqual(response.status_code, 200, response.text)
        return source, credentials

    async def telegram(self, source, command, update, private=True):
        return await self.client.post(
            f"/hooks/telegram/{source}",
            headers={"x-telegram-bot-api-secret-token": "s" * 32},
            json={
                "update_id": update,
                "message": {
                    "message_id": update,
                    "date": int(time.time()),
                    "chat": {"id": 77, "type": "private" if private else "group"},
                    "from": {"id": 77},
                    "text": command,
                },
            },
        )

    def assert_no_link_secret_stored(self, secret):
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM messages WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )
            payloads = c.execute(
                "SELECT payload FROM jobs WHERE user_id=?", (self.user,)
            ).fetchall()
            self.assertNotIn(secret, json.dumps([row["payload"] for row in payloads]))

    async def test_message_read_rechecks_source_and_inherited_permissions(self):
        from app.provenance import add_origins, document_origin

        source, _ = await self.source("telegram", ["77"])
        message, document, other = str(uuid4()), str(uuid4()), str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)", (other, hashlib.sha256(other.encode()).hexdigest())
            )
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (message, self.user, source, "m1", "private"),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (message, self.user, "77", "m1", "2030-01-01T00:00:00Z", "source"),
            )
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (document, self.user, "source.txt", "txt", "{}", "private"),
            )
            c.execute(
                "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,1)",
                (self.user, document),
            )
            add_origins(c, self.user, "message", message, [document_origin(document, "source")])
        response = await self.client.get("/api/messages/" + message)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        self.assertEqual(
            (
                await self.client.get(
                    "/api/messages/" + message, headers={"Authorization": "Bearer " + other}
                )
            ).status_code,
            404,
        )
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=0 WHERE user_id=? AND document_id=?",
                (self.user, document),
            )
        self.assertEqual((await self.client.get("/api/messages/" + message)).status_code, 403)
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=1 WHERE user_id=? AND document_id=?",
                (self.user, document),
            )
            c.execute(
                "UPDATE source_options SET enabled=0 WHERE user_id=? AND source_id=?",
                (self.user, source),
            )
        self.assertEqual((await self.client.get("/api/messages/" + message)).status_code, 403)

    async def test_telegram_expired_replayed_and_group_link_codes_never_reach_messages(self):
        source, _ = await self.source("telegram")
        command = (await self.client.post(f"/api/sources/{source}/link-code")).json()["command"]
        self.assertEqual(
            (await self.telegram(source, command, 1)).json()["results"][0]["status"], "linked"
        )
        for update, text in (
            (2, command),
            (3, "/start expired-secret"),
            (4, "/link malformed secret"),
        ):
            response = await self.telegram(source, text, update)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["results"][0]["status"], "link_invalid")
        response = await self.telegram(source, command, 5, private=False)
        self.assertEqual(response.json()["results"][0]["status"], "link_invalid")
        self.assert_no_link_secret_stored(command.split()[1])

    async def test_whatsapp_invalid_link_is_not_stored_or_queued_for_ai(self):
        source, credentials = await self.source("whatsapp", ["77"])
        body = {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "metadata": {"phone_number_id": credentials["phone_number_id"]},
                                "messages": [
                                    {
                                        "type": "text",
                                        "id": "message-1",
                                        "from": "77",
                                        "timestamp": str(int(time.time())),
                                        "text": {"body": "/link expired-secret"},
                                    }
                                ],
                            }
                        }
                    ]
                }
            ]
        }
        raw = json.dumps(body).encode()
        signature = (
            "sha256="
            + hmac.new(credentials["app_secret"].encode(), raw, hashlib.sha256).hexdigest()
        )
        response = await self.client.post(
            f"/hooks/whatsapp/{source}", content=raw, headers={"x-hub-signature-256": signature}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["results"][0]["status"], "link_invalid")
        self.assert_no_link_secret_stored("expired-secret")

    async def test_disabled_sources_cannot_issue_or_redeem_link_codes(self):
        for platform in ("telegram", "whatsapp", "ms_teams"):
            with self.subTest(platform=platform):
                source, _ = await self.source(platform)
                disabled = await self.client.put(
                    f"/api/sources/{source}", json={"allowed_channels": [], "enabled": False}
                )
                self.assertEqual(disabled.status_code, 200, disabled.text)
                refused = await self.client.post(f"/api/sources/{source}/link-code")
                self.assertEqual(refused.status_code, 409, refused.text)
                code = "synthetic-stale-" + source
                with db(write=True) as c:
                    c.execute(
                        "INSERT INTO link_codes VALUES(?,?,?,?)",
                        (
                            hashlib.sha256(code.encode()).hexdigest(),
                            self.user,
                            source,
                            time.time() + 60,
                        ),
                    )
                attempt = Message(event_id="id", channel_id="77", text="/link " + code)
                self.assertFalse(bind_private({"id": source, "user_id": self.user}, attempt))
                with db(read_only=True) as c:
                    options = c.execute(
                        "SELECT enabled,agent_channels FROM source_options WHERE source_id=?",
                        (source,),
                    ).fetchone()
                    self.assertFalse(options["enabled"])
                    self.assertEqual(json.loads(options["agent_channels"]), [])
                enabled = await self.client.put(
                    f"/api/sources/{source}", json={"allowed_channels": [], "enabled": True}
                )
                self.assertEqual(enabled.status_code, 200, enabled.text)
                new_code = await self.client.post(f"/api/sources/{source}/link-code")
                self.assertEqual(new_code.status_code, 200, new_code.text)

    async def test_whatsapp_signed_link_ingress_deduplication_and_revocation(self):
        source, credentials = await self.source("whatsapp")
        code = (await self.client.post(f"/api/sources/{source}/link-code")).json()["command"]

        async def send(text, event, sender="77", phone=None, signed=True):
            body = {
                "entry": [
                    {
                        "changes": [
                            {
                                "value": {
                                    "metadata": {
                                        "phone_number_id": phone or credentials["phone_number_id"]
                                    },
                                    "messages": [
                                        {
                                            "type": "text",
                                            "id": event,
                                            "from": sender,
                                            "timestamp": str(int(time.time())),
                                            "text": {"body": text},
                                        }
                                    ],
                                }
                            }
                        ]
                    }
                ]
            }
            raw = json.dumps(body).encode()
            signature = (
                "sha256="
                + hmac.new(credentials["app_secret"].encode(), raw, hashlib.sha256).hexdigest()
            )
            return await self.client.post(
                f"/hooks/whatsapp/{source}",
                content=raw,
                headers={"x-hub-signature-256": signature if signed else "sha256=bad"},
            )

        self.assertEqual((await send(code, "link-bad", signed=False)).status_code, 401)
        wrong_phone = await send(code, "link-wrong-phone", phone="different-business")
        self.assertEqual(wrong_phone.json()["results"], [])
        linked = await send(code, "link-ok")
        self.assertEqual(linked.json()["results"][0]["status"], "linked")
        accepted = await send("Помоги с задачей", "event-1")
        self.assertEqual(accepted.status_code, 200, accepted.text)
        duplicate = await send("Помоги с задачей", "event-1")
        self.assertEqual(duplicate.json()["results"][0]["status"], "duplicate")
        other = await send("Чужое сообщение", "event-other", sender="88")
        self.assertEqual(other.json()["results"][0]["status"], "discarded")
        await self.client.put(
            f"/api/sources/{source}", json={"allowed_channels": ["77"], "enabled": False}
        )
        blocked = await send("После отключения", "event-disabled")
        self.assertEqual(blocked.json()["results"][0]["status"], "discarded")
        with db(read_only=True) as c:
            messages = c.execute(
                "SELECT event_id FROM messages WHERE source_id=?", (source,)
            ).fetchall()
            self.assertEqual([row["event_id"] for row in messages], ["event-1"])
            jobs = c.execute("SELECT kind FROM jobs WHERE user_id=?", (self.user,)).fetchall()
            self.assertEqual([row["kind"] for row in jobs], ["chat"])

    async def test_teams_invalid_link_does_not_persist_route_or_secret(self):
        source, _ = await self.source("ms_teams", ["personal-chat"])
        with patch("app.connectors.verify_bot_activity", AsyncMock()):
            response = await self.client.post(
                f"/hooks/teams-bot/{source}",
                json={
                    "id": "a1",
                    "type": "message",
                    "conversation": {"id": "personal-chat", "conversationType": "personal"},
                    "text": "/link expired-secret",
                    "timestamp": "2030-01-01T00:00:00Z",
                    "serviceUrl": "https://smba.trafficmanager.net/emea/",
                },
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "link_invalid")
        self.assert_no_link_secret_stored("expired-secret")
        with db() as c:
            self.assertIsNone(c.execute("SELECT source_id FROM bot_routes").fetchone())

    async def test_authenticated_non_object_and_invalid_webhook_json_return_400(self):
        source, _ = await self.source("telegram")
        for content in (b"[]", b"null", b"{broken"):
            response = await self.client.post(
                f"/hooks/telegram/{source}",
                content=content,
                headers={"x-telegram-bot-api-secret-token": "s" * 32},
            )
            self.assertEqual(response.status_code, 400, response.text)

    async def test_meta_media_lookup_scopes_to_configured_business_phone(self):
        source = {"platform": "whatsapp", "user_id": self.user}
        credentials = {"phone_number_id": "business-123", "access_token": "private-token"}
        metadata = AsyncMock(return_value={"url": "http://127.0.0.1/private"})
        with patch("app.connectors.request_json", metadata):
            from fastapi import HTTPException

            with self.assertRaises(HTTPException):
                await download_attachment(source, credentials, {"file_id": "media-123"})
        self.assertEqual(metadata.call_args.kwargs["params"], {"phone_number_id": "business-123"})

    async def test_graph_events_with_same_provider_ids_in_different_channels_do_not_collide(self):
        source_id, _ = await self.source("ms_teams", ["team/channel-a", "team/channel-b"])
        remote = AsyncMock(
            return_value={
                "id": "same-id",
                "body": {"content": "Study task"},
                "lastModifiedDateTime": "2030-01-01T00:00:00Z",
            }
        )
        for channel in ("channel-a", "channel-b"):
            with (
                patch("app.connectors.graph_token", AsyncMock(return_value="graph-token")),
                patch("app.connectors.request_json", remote),
            ):
                await fetch_teams_message(
                    self.user,
                    {
                        "source_id": source_id,
                        "resource": f"teams/team/channels/{channel}/messages/same-id",
                    },
                )
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM messages WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                2,
            )


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class PostgreSQLLinkRedemption(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_postgres import PostgreSQL

        cls.database_fixture = PostgreSQL
        cls.database_fixture.setUpClass()

    @classmethod
    def tearDownClass(cls):
        cls.database_fixture.tearDownClass()

    def test_concurrent_code_redemption_is_one_time(self):
        from app.db import Connection

        user, source = str(uuid4()), str(uuid4())
        code = "one-time-concurrent-secret"
        with db(write=True) as c:
            c.execute("INSERT INTO users VALUES(?,?)", (user, user))
            c.execute("INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", "[]"))
            c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (source, user, "[]"))
            c.execute(
                "INSERT INTO link_codes VALUES(?,?,?,?)",
                (hashlib.sha256(code.encode()).hexdigest(), user, source, time.time() + 60),
            )
        original = Connection.execute

        class DelayedCode:
            def __init__(self, cursor):
                self.cursor = cursor

            def fetchone(self):
                row = self.cursor.fetchone()
                if row:
                    time.sleep(0.1)  # Force a redemption race without the account lock.
                return row

        def execute(connection, sql, args=()):
            cursor = original(connection, sql, args)
            return DelayedCode(cursor) if "FROM link_codes" in sql else cursor

        source_row = {"id": source, "user_id": user}

        def redeem(channel):
            return bind_private(
                source_row, Message(event_id=channel, channel_id=channel, text="/start " + code)
            )

        with (
            patch.object(Connection, "execute", execute),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            results = list(pool.map(redeem, ["77", "88"]))
        self.assertEqual(sum(results), 1)
        with db() as c:
            row = c.execute("SELECT channels FROM sources WHERE id=?", (source,)).fetchone()
            self.assertEqual(len(json.loads(row["channels"])), 1)

    def test_concurrent_different_links_preserve_both_channels(self):
        from app.connectors import source_owned

        user, source = str(uuid4()), str(uuid4())
        codes = {"77": "code-first", "88": "code-second"}
        with db(write=True) as c:
            c.execute("INSERT INTO users VALUES(?,?)", (user, user))
            c.execute("INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", "[]"))
            c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (source, user, "[]"))
            for code in codes.values():
                c.execute(
                    "INSERT INTO link_codes VALUES(?,?,?,?)",
                    (
                        hashlib.sha256((user + code).encode()).hexdigest(),
                        user,
                        source,
                        time.time() + 60,
                    ),
                )

        def delayed_snapshot(*args):
            row = source_owned(*args)
            time.sleep(0.1)  # Make concurrent stale channel-set updates reproducible.
            return row

        def redeem(channel):
            return bind_private(
                {"id": source, "user_id": user},
                Message(
                    event_id=channel, channel_id=channel, text="/link " + user + codes[channel]
                ),
            )

        with (
            patch("app.connectors.source_owned", side_effect=delayed_snapshot),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            self.assertTrue(all(pool.map(redeem, ["77", "88"])))
        with db() as c:
            row = c.execute("SELECT channels FROM sources WHERE id=?", (source,)).fetchone()
            self.assertEqual(set(json.loads(row["channels"])), {"77", "88"})
