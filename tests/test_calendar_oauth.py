"""Microsoft PKCE onboarding, isolated session ownership and reviewed activation."""

import base64
import hashlib
import json
import os
import time
import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx

from app.db import db
from app.security import decrypt, encrypt
from tests.test_calendar import CalendarFixture
from tests.test_miniapp import signed


class MicrosoftOAuth(CalendarFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.config = patch.dict(
            os.environ,
            {
                "KNOWLY_MICROSOFT_CLIENT_ID": str(uuid4()),
                "KNOWLY_MICROSOFT_CLIENT_SECRET": "synthetic-client-secret",
                "KNOWLY_MICROSOFT_REDIRECT_URI": "https://knowly.example/api/calendar/microsoft/callback",
            },
        )
        self.config.start()
        self.calls = []
        self.challenge = None
        self.fail_cursor = False
        self.account_id = "microsoft-account"

    async def asyncTearDown(self):
        self.config.stop()
        await super().asyncTearDown()

    def transport(self):
        def respond(request):
            self.calls.append((request.method, request.url.host, request.url.path))
            if request.url.host == "login.microsoftonline.com":
                body = parse_qs(request.content.decode())
                verifier = body["code_verifier"][0]
                actual = (
                    base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
                    .decode()
                    .rstrip("=")
                )
                self.assertEqual(actual, self.challenge)
                self.assertEqual(body["client_secret"][0], "synthetic-client-secret")
                return httpx.Response(
                    200,
                    json={
                        "access_token": "synthetic-access-token",
                        "refresh_token": "synthetic-refresh-token",
                    },
                )
            if request.url.path == "/v1.0/me":
                return httpx.Response(200, json={"id": self.account_id})
            if self.fail_cursor and request.url.params.get("$deltatoken"):
                return httpx.Response(410)
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": "lecture-1",
                            "subject": "Private lecture",
                            "showAs": "busy",
                            "start": {"dateTime": "2030-01-07T05:00:00", "timeZone": "UTC"},
                            "end": {"dateTime": "2030-01-07T06:00:00", "timeZone": "UTC"},
                        }
                    ],
                    "@odata.deltaLink": "https://graph.microsoft.com/v1.0/me/calendarView/delta?$deltatoken=private",
                },
            )

        @asynccontextmanager
        async def client():
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as connection:
                yield connection

        return client

    async def begin(self, background=True, reset_cursor=False):
        response = await self.client.post(
            "/api/calendar/sources/" + self.calendar + "/microsoft/start",
            json={
                "start": "2030-01-07",
                "end_exclusive": "2030-01-15",
                "acknowledges_calendar_access": True,
                "background": background,
                "acknowledges_background_access": background,
                "reset_cursor": reset_cursor,
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        value = response.json()
        self.assertTrue(value["launch_url"].endswith("/" + value["session_id"]))
        return value["session_id"], await self.launch_browser(value)

    async def launch_browser(self, value):
        response = await self.client.post(
            "/api/calendar/microsoft/launch/" + value["session_id"],
            data={"code": value["pairing_code"]},
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 303, response.text)
        self.browser_cookie = response.cookies.get("knowly_ms_oauth")
        self.assertTrue(self.browser_cookie)
        params = parse_qs(urlsplit(response.headers["location"]).query)
        self.assertEqual(params["response_mode"], ["form_post"])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        self.challenge = params["code_challenge"][0]
        return params["state"][0]

    async def finish_auth(self, state):
        response = await self.client.post(
            "/api/calendar/microsoft/callback",
            data={"state": state, "code": "synthetic-authorization-code"},
            headers={"cookie": "knowly_ms_oauth=" + self.browser_cookie},
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("synthetic-authorization-code", response.text)

    async def test_review_atomic_apply_idempotency_and_no_token_leaks(self):
        session, state = await self.begin()
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT * FROM calendar_oauth_sessions WHERE id=?", (session,)
            ).fetchone()
            self.assertNotIn(state, json.dumps(dict(row)))
        await self.finish_auth(state)
        await self.finish_auth(state)
        self.assertEqual(
            (await self.client.get("/api/calendar/microsoft/sessions/" + session)).json()["status"],
            "received",
        )
        foreign = {"Authorization": "Bearer " + self.other}
        self.assertEqual(
            (
                await self.client.get(
                    "/api/calendar/microsoft/sessions/" + session, headers=foreign
                )
            ).status_code,
            404,
        )
        self.assertEqual(self.calls, [])
        transport = self.transport()
        with (
            patch("app.calendar_oauth.http_client", transport),
            patch("app.calendar_graph.http_client", transport),
        ):
            draft = await self.client.post(
                "/api/calendar/microsoft/sessions/" + session + "/preview"
            )
            self.assertEqual(draft.status_code, 200, draft.text)
            self.assertEqual(draft.json()["added"], 1)
            again = await self.client.post(
                "/api/calendar/microsoft/sessions/" + session + "/preview"
            )
            self.assertEqual(again.status_code, 200, again.text)
        self.assertNotIn("synthetic-access-token", draft.text)
        self.assertNotIn("synthetic-refresh-token", draft.text)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute("SELECT 1 FROM calendar_events WHERE user_id=?", (self.user,)).fetchone()
            )
            self.assertIsNone(
                c.execute(
                    "SELECT 1 FROM calendar_graph_watch WHERE user_id=?", (self.user,)
                ).fetchone()
            )
        path = "/api/calendar/microsoft/sessions/" + session + "/apply"
        self.assertEqual((await self.client.post(path, json={})).status_code, 422)
        from fastapi import HTTPException

        with patch(
            "app.calendar_graph_watch.configure_in_transaction",
            side_effect=HTTPException(503, "simulated"),
        ):
            self.assertEqual(
                (await self.client.post(path, json={"confirm_import": True})).status_code, 503
            )
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute("SELECT 1 FROM calendar_events WHERE user_id=?", (self.user,)).fetchone()
            )
        applied = await self.client.post(path, json={"confirm_import": True})
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertTrue(applied.json()["monitoring_enabled"])
        self.assertEqual(
            (await self.client.post(path, json={"confirm_import": True})).json(), applied.json()
        )
        self.assertEqual(
            (await self.client.delete("/api/calendar/microsoft/sessions/" + session)).status_code,
            409,
        )
        with db(read_only=True) as c:
            credentials = c.execute(
                "SELECT ciphertext FROM calendar_graph_watch WHERE user_id=?", (self.user,)
            ).fetchone()["ciphertext"]
            self.assertEqual(
                json.loads(decrypt(credentials))["refresh_token"], "synthetic-refresh-token"
            )
            row = c.execute(
                "SELECT ciphertext,status FROM calendar_oauth_sessions WHERE id=?", (session,)
            ).fetchone()
            self.assertEqual((row["ciphertext"], row["status"]), ("", "applied"))

    async def test_denial_wrong_state_expiry_and_source_revocation(self):
        session, state = await self.begin()
        await self.finish_auth("x" * 43)
        self.assertEqual(
            (await self.client.get("/api/calendar/microsoft/sessions/" + session)).json()["status"],
            "redirected",
        )
        await self.client.post(
            "/api/calendar/microsoft/callback",
            data={"state": state, "error": "access_denied"},
            headers={"cookie": "knowly_ms_oauth=" + self.browser_cookie},
        )
        self.assertEqual(
            (await self.client.get("/api/calendar/microsoft/sessions/" + session)).json()["status"],
            "denied",
        )
        session, state = await self.begin()
        with db(write=True) as c:
            c.execute(
                "UPDATE calendar_oauth_sessions SET expires_at=? WHERE id=?",
                (time.time() - 1, session),
            )
        await self.finish_auth(state)
        self.assertEqual(
            (await self.client.get("/api/calendar/microsoft/sessions/" + session)).status_code, 404
        )
        session, state = await self.begin()
        with db(write=True) as c:
            c.execute(
                "UPDATE calendar_sources SET enabled=0,version=version+1 WHERE user_id=? AND id=?",
                (self.user, self.calendar),
            )
        await self.finish_auth(state)
        self.assertEqual(
            (await self.client.get("/api/calendar/microsoft/sessions/" + session)).status_code, 404
        )
        self.assertEqual(self.calls, [])

    async def test_optional_background_requires_explicit_consent(self):
        path = "/api/calendar/sources/" + self.calendar + "/microsoft/start"
        body = {
            "start": "2030-01-07",
            "end_exclusive": "2030-01-15",
            "acknowledges_calendar_access": True,
            "background": True,
        }
        self.assertEqual((await self.client.post(path, json=body)).status_code, 422)
        session, state = await self.begin(background=False)
        await self.finish_auth(state)
        transport = self.transport()
        with (
            patch("app.calendar_oauth.http_client", transport),
            patch("app.calendar_graph.http_client", transport),
        ):
            self.assertEqual(
                (
                    await self.client.post(
                        "/api/calendar/microsoft/sessions/" + session + "/preview"
                    )
                ).status_code,
                200,
            )
        applied = await self.client.post(
            "/api/calendar/microsoft/sessions/" + session + "/apply", json={"confirm_import": True}
        )
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertFalse(applied.json()["monitoring_enabled"])
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute(
                    "SELECT 1 FROM calendar_graph_watch WHERE user_id=?", (self.user,)
                ).fetchone()
            )

    async def test_mini_session_requires_same_binding(self):
        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
        url = "/mini/" + self.bot + "/calendar/microsoft"
        token = signed("123:synthetic")
        body = {
            "init_data": token,
            "calendar_id": self.calendar,
            "start": "2030-01-07",
            "end_exclusive": "2030-01-15",
            "acknowledges_calendar_access": True,
            "background": False,
        }
        response = await self.client.post(url + "/start", json=body)
        self.assertEqual(response.status_code, 201, response.text)
        ident = response.json()["session_id"]
        state = await self.launch_browser(response.json())
        await self.finish_auth(state)
        current = await self.client.post(
            url + "/current", json={"init_data": token, "calendar_id": self.calendar}
        )
        self.assertEqual(current.json()["session_id"], ident)
        self.assertEqual(
            (await self.client.get("/api/calendar/microsoft/sessions/" + ident)).status_code, 403
        )
        transport = self.transport()
        with (
            patch("app.calendar_oauth.http_client", transport),
            patch("app.calendar_graph.http_client", transport),
        ):
            draft = await self.client.post(
                url + "/preview", json={"init_data": token, "session_id": ident}
            )
            self.assertEqual(draft.status_code, 200, draft.text)
        applied = await self.client.post(
            url + "/apply", json={"init_data": token, "session_id": ident, "confirm_import": True}
        )
        self.assertEqual(applied.status_code, 200, applied.text)
        with db(write=True) as c:
            c.execute(
                "UPDATE source_options SET enabled=0 WHERE user_id=? AND source_id=?",
                (self.user, self.bot),
            )
        self.assertEqual(
            (
                await self.client.post(
                    url + "/current", json={"init_data": token, "calendar_id": self.calendar}
                )
            ).status_code,
            403,
        )

    async def test_reconnect_restores_monitoring_and_explicit_stop_clears_error(self):
        session, state = await self.begin()
        await self.finish_auth(state)
        transport = self.transport()
        with (
            patch("app.calendar_oauth.http_client", transport),
            patch("app.calendar_graph.http_client", transport),
        ):
            self.assertEqual(
                (
                    await self.client.post(
                        "/api/calendar/microsoft/sessions/" + session + "/preview"
                    )
                ).status_code,
                200,
            )
        path = "/api/calendar/microsoft/sessions/" + session + "/apply"
        self.assertEqual(
            (await self.client.post(path, json={"confirm_import": True})).status_code, 200
        )
        with db(write=True) as c:
            c.execute(
                "UPDATE calendar_graph_watch SET enabled=0,ciphertext='',last_error='reauthorization_required',version=version+1 WHERE user_id=?",
                (self.user,),
            )
        session, state = await self.begin()
        await self.finish_auth(state)
        with (
            patch("app.calendar_oauth.http_client", transport),
            patch("app.calendar_graph.http_client", transport),
        ):
            preview = await self.client.post(
                "/api/calendar/microsoft/sessions/" + session + "/preview"
            )
            self.assertEqual(preview.status_code, 200, preview.text)
        applied = await self.client.post(
            "/api/calendar/microsoft/sessions/" + session + "/apply", json={"confirm_import": True}
        )
        self.assertEqual(applied.status_code, 200, applied.text)
        with db(write=True) as c:
            row = c.execute(
                "SELECT enabled,last_error FROM calendar_graph_watch WHERE user_id=?", (self.user,)
            ).fetchone()
            self.assertEqual((row["enabled"], row["last_error"]), (1, None))
            c.execute(
                "UPDATE calendar_graph_watch SET enabled=0,last_error='reauthorization_required' WHERE user_id=?",
                (self.user,),
            )
        response = await self.client.delete(
            "/api/calendar/sources/" + self.calendar + "/graph-watch"
        )
        self.assertEqual(response.status_code, 200)
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT enabled,last_error,ciphertext FROM calendar_graph_watch WHERE user_id=?",
                (self.user,),
            ).fetchone()
            self.assertEqual((row["enabled"], row["last_error"], row["ciphertext"]), (0, None, ""))

    async def test_cancelled_session_cannot_exchange_or_apply(self):
        session, state = await self.begin()
        await self.finish_auth(state)
        self.assertEqual(
            (await self.client.delete("/api/calendar/microsoft/sessions/" + session)).status_code,
            200,
        )
        with patch("app.calendar_oauth.http_client", self.transport()):
            self.assertEqual(
                (
                    await self.client.post(
                        "/api/calendar/microsoft/sessions/" + session + "/preview"
                    )
                ).status_code,
                404,
            )
        self.assertEqual(self.calls, [])

    async def test_stopping_watch_cancels_pending_authorization_even_without_watch_row(self):
        session, state = await self.begin()
        stopped = await self.client.delete(
            "/api/calendar/sources/" + self.calendar + "/graph-watch"
        )
        self.assertEqual(stopped.status_code, 200)
        await self.finish_auth(state)
        self.assertEqual(
            (await self.client.get("/api/calendar/microsoft/sessions/" + session)).status_code, 404
        )
        self.assertEqual(self.calls, [])

    async def test_duplicate_state_does_not_authorize(self):
        session, state = await self.begin()
        await self.client.post(
            "/api/calendar/microsoft/callback",
            content=f"state={state}&state={state}&code=synthetic-code",
            headers={
                "content-type": "application/x-www-form-urlencoded",
                "cookie": "knowly_ms_oauth=" + self.browser_cookie,
            },
        )
        self.assertEqual(
            (await self.client.get("/api/calendar/microsoft/sessions/" + session)).json()["status"],
            "redirected",
        )

    async def test_callback_requires_same_browser_and_pairing_attempts_are_bounded(self):
        session, state = await self.begin()
        await self.client.post(
            "/api/calendar/microsoft/callback",
            data={"state": state, "code": "synthetic-code"},
            headers={"cookie": "knowly_ms_oauth=wrong-browser"},
        )
        self.assertEqual(
            (await self.client.get("/api/calendar/microsoft/sessions/" + session)).json()["status"],
            "redirected",
        )
        await self.finish_auth(state)
        self.assertEqual(
            (await self.client.get("/api/calendar/microsoft/sessions/" + session)).json()["status"],
            "received",
        )
        response = await self.client.post(
            "/api/calendar/sources/" + self.calendar + "/microsoft/start",
            json={
                "start": "2030-01-07",
                "end_exclusive": "2030-01-15",
                "acknowledges_calendar_access": True,
                "background": False,
            },
        )
        value = response.json()
        wrong = "00000000" if value["pairing_code"] != "00000000" else "00000001"
        for _ in range(5):
            attempt = await self.client.post(
                "/api/calendar/microsoft/launch/" + value["session_id"],
                data={"code": wrong},
                follow_redirects=False,
            )
            self.assertEqual(attempt.status_code, 400)
        self.assertEqual(
            (
                await self.client.get("/api/calendar/microsoft/sessions/" + value["session_id"])
            ).json()["status"],
            "failed",
        )
        self.assertEqual(
            (
                await self.client.post(
                    "/api/calendar/microsoft/launch/" + value["session_id"],
                    data={"code": value["pairing_code"]},
                    follow_redirects=False,
                )
            ).status_code,
            400,
        )

    async def test_revoked_watch_stops_further_graph_pages(self):
        with db(write=True) as c:
            c.execute(
                "INSERT INTO calendar_graph_watch VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    self.user,
                    self.calendar,
                    1,
                    encrypt("synthetic"),
                    1,
                    time.time(),
                    15,
                    time.time(),
                    None,
                ),
            )
        session, state = await self.begin()
        await self.finish_auth(state)
        original = self.transport()

        @asynccontextmanager
        async def graph_client():
            def respond(request):
                self.calls.append((request.method, request.url.host, request.url.path))
                with db(write=True) as c:
                    c.execute(
                        "UPDATE calendar_graph_watch SET enabled=0,version=version+1 WHERE user_id=?",
                        (self.user,),
                    )
                return httpx.Response(200, json={"id": "microsoft-account"})

            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as connection:
                yield connection

        with (
            patch("app.calendar_oauth.http_client", original),
            patch("app.calendar_graph.http_client", graph_client),
        ):
            response = await self.client.post(
                "/api/calendar/microsoft/sessions/" + session + "/preview"
            )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(len(self.calls), 2)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute("SELECT 1 FROM calendar_events WHERE user_id=?", (self.user,)).fetchone()
            )

    async def test_expired_cursor_can_be_rebuilt_only_after_review(self):
        session, state = await self.begin()
        await self.finish_auth(state)
        transport = self.transport()
        with (
            patch("app.calendar_oauth.http_client", transport),
            patch("app.calendar_graph.http_client", transport),
        ):
            self.assertEqual(
                (
                    await self.client.post(
                        "/api/calendar/microsoft/sessions/" + session + "/preview"
                    )
                ).status_code,
                200,
            )
        self.assertEqual(
            (
                await self.client.post(
                    "/api/calendar/microsoft/sessions/" + session + "/apply",
                    json={"confirm_import": True},
                )
            ).status_code,
            200,
        )
        missing = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO calendar_events VALUES(?,?,?,?,?,?,?)",
                (
                    missing,
                    self.user,
                    self.calendar,
                    1894000000,
                    1894003600,
                    "Removed lecture",
                    "old",
                ),
            )
            c.execute(
                "UPDATE calendar_graph_watch SET enabled=0,ciphertext='',last_error='cursor_expired',version=version+1 WHERE user_id=?",
                (self.user,),
            )
        self.fail_cursor = True
        session, state = await self.begin()
        await self.finish_auth(state)
        with (
            patch("app.calendar_oauth.http_client", transport),
            patch("app.calendar_graph.http_client", transport),
        ):
            expired = await self.client.post(
                "/api/calendar/microsoft/sessions/" + session + "/preview"
            )
        self.assertEqual(expired.status_code, 409, expired.text)
        session, state = await self.begin(reset_cursor=True)
        await self.finish_auth(state)
        with (
            patch("app.calendar_oauth.http_client", transport),
            patch("app.calendar_graph.http_client", transport),
        ):
            preview = await self.client.post(
                "/api/calendar/microsoft/sessions/" + session + "/preview"
            )
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()["removed"], 1)
        self.assertEqual(preview.json()["removed_events"][0]["title"], "Removed lecture")
        with db(read_only=True) as c:
            self.assertIsNotNone(
                c.execute("SELECT 1 FROM calendar_events WHERE id=?", (missing,)).fetchone()
            )
        applied = await self.client.post(
            "/api/calendar/microsoft/sessions/" + session + "/apply", json={"confirm_import": True}
        )
        self.assertEqual(applied.status_code, 200, applied.text)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute("SELECT 1 FROM calendar_events WHERE id=?", (missing,)).fetchone()
            )

    async def test_reset_refuses_a_different_microsoft_account(self):
        session, state = await self.begin()
        await self.finish_auth(state)
        transport = self.transport()
        with (
            patch("app.calendar_oauth.http_client", transport),
            patch("app.calendar_graph.http_client", transport),
        ):
            self.assertEqual(
                (
                    await self.client.post(
                        "/api/calendar/microsoft/sessions/" + session + "/preview"
                    )
                ).status_code,
                200,
            )
        self.assertEqual(
            (
                await self.client.post(
                    "/api/calendar/microsoft/sessions/" + session + "/apply",
                    json={"confirm_import": True},
                )
            ).status_code,
            200,
        )
        self.account_id = "different-microsoft-account"
        session, state = await self.begin(reset_cursor=True)
        await self.finish_auth(state)
        with (
            patch("app.calendar_oauth.http_client", transport),
            patch("app.calendar_graph.http_client", transport),
        ):
            result = await self.client.post(
                "/api/calendar/microsoft/sessions/" + session + "/preview"
            )
        self.assertEqual(result.status_code, 403, result.text)
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM calendar_events WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                1,
            )


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class MicrosoftOAuthPostgreSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.tearDownClass()

    def test_session_is_private_and_callback_is_single_use(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor
        from datetime import date

        from cryptography.fernet import Fernet

        from app.calendar_oauth import callback, cancel, launch, start, status
        from app.calendar_sources import create_source

        user = str(uuid4())
        with patch.dict(
            os.environ,
            {
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
                "KNOWLY_MICROSOFT_CLIENT_ID": str(uuid4()),
                "KNOWLY_MICROSOFT_CLIENT_SECRET": "synthetic-client-secret",
                "KNOWLY_MICROSOFT_REDIRECT_URI": "https://knowly.example/api/calendar/microsoft/callback",
            },
        ):
            ident = create_source(user, "Calendar", "UTC")["id"]
            value = start(user, ident, date(2030, 1, 7), date(2030, 1, 15), True, 15)
            url, browser = launch(value["session_id"], value["pairing_code"])
            state = parse_qs(urlsplit(url).query)["state"][0]
            barrier = threading.Barrier(2)

            def complete():
                barrier.wait(timeout=5)
                return callback(state, "synthetic-code", browser=browser)

            with ThreadPoolExecutor(max_workers=2) as pool:
                outcomes = list(pool.map(lambda _: complete(), range(2)))
            self.assertEqual(sorted(outcomes), [False, True])
            self.assertEqual(status(user, value["session_id"])["status"], "received")
            with db(read_only=True) as c:
                row = c.execute(
                    "SELECT relrowsecurity,has_table_privilege('anon',oid,'SELECT') AS anon_read,has_table_privilege('authenticated',oid,'SELECT') AS auth_read FROM pg_class WHERE oid='public.calendar_oauth_sessions'::regclass"
                ).fetchone()
                self.assertTrue(row["relrowsecurity"])
                self.assertFalse(row["anon_read"])
                self.assertFalse(row["auth_read"])
            self.assertEqual(cancel(user, value["session_id"])["status"], "cancelled")
