"""Rolling Graph coverage is explicit, versioned and never drops unseen history."""

import json
import os
import time
import unittest
from datetime import date, datetime, timezone
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app.calendar_window import next_window
from app.db import db
from app.planner import plan_period
from app.security import decrypt
from app.worker import claim, dispatch
from tests.test_calendar import CalendarFixture


class WindowMath(unittest.TestCase):
    def test_timezone_boundary_and_no_unnecessary_resync(self):
        zone = ZoneInfo("America/New_York")
        state = {"end_at": datetime(2026, 3, 30, tzinfo=zone).timestamp()}
        credentials = {"window_policy": {"lookback_days": 7, "ahead_days": 84, "trigger_days": 21}}
        self.assertEqual(
            next_window(
                state,
                "America/New_York",
                credentials,
                datetime(2026, 3, 10, 23, 30, tzinfo=timezone.utc),
            ),
            (date(2026, 3, 3), date(2026, 6, 2)),
        )
        self.assertIsNone(
            next_window(
                state, "America/New_York", credentials, datetime(2026, 2, 1, tzinfo=timezone.utc)
            )
        )
        self.assertIsNone(
            next_window(state, "America/New_York", {}, datetime(2026, 3, 10, tzinfo=timezone.utc))
        )
        with self.assertRaises(HTTPException):
            next_window(
                state,
                "America/New_York",
                {"window_policy": {"lookback_days": 30, "ahead_days": 90, "trigger_days": 21}},
            )


class RollingWindow(CalendarFixture):
    async def setup_graph(self):
        from tests.test_calendar import GraphWatchTests

        return await GraphWatchTests.setup_graph(self)

    async def enable_watch(self):
        from tests.test_calendar import GraphWatchTests

        return await GraphWatchTests.enable_watch(self)

    async def policy(self, enabled=True, version=1, consent=True, policy_version=0):
        return await self.client.put(
            "/api/calendar/sources/" + self.calendar + "/graph-window",
            json={
                "enabled": enabled,
                "expected_watch_version": version,
                "expected_policy_version": policy_version,
                "acknowledges_expanded_access": consent,
            },
        )

    async def test_window_replacement_requires_a_versioned_policy_guard(self):
        from app.calendar_graph import prepare

        with self.assertRaises(HTTPException) as error:
            await prepare(
                self.user,
                self.calendar,
                "synthetic-token",
                date(2030, 1, 1),
                date(2030, 3, 1),
                watch_version=1,
                reset_cursor=True,
                replace_window=True,
            )
        self.assertEqual(error.exception.status_code, 403)

    async def test_policy_consent_version_ownership_and_secret_isolation(self):
        await self.setup_graph()
        await self.enable_watch()
        self.assertEqual((await self.policy(consent=False)).status_code, 422)
        response = await self.policy()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["watch_version"], 1)
        self.assertEqual(response.json()["policy_version"], 1)
        self.assertEqual((await self.policy(version=1)).status_code, 409)
        foreign = await self.client.put(
            "/api/calendar/sources/" + self.calendar + "/graph-window",
            headers={"Authorization": "Bearer " + self.other},
            json={
                "enabled": True,
                "expected_watch_version": 1,
                "expected_policy_version": 1,
                "acknowledges_expanded_access": True,
            },
        )
        self.assertEqual(foreign.status_code, 404)
        status = (
            await self.client.get("/api/calendar/sources/" + self.calendar + "/graph-watch")
        ).json()
        self.assertEqual(status["window_policy"]["ahead_days"], 84)
        self.assertNotIn("refresh-token", json.dumps(status))
        self.assertNotIn("ciphertext", status)
        self.assertEqual(
            (
                await self.policy(enabled=False, version=1, consent=False, policy_version=1)
            ).status_code,
            200,
        )
        self.assertIsNone(
            (
                await self.client.get("/api/calendar/sources/" + self.calendar + "/graph-watch")
            ).json()["window_policy"]
        )

    async def test_changing_window_policy_does_not_revoke_queued_change_notice(self):
        from app.calendar_reminders import change_allowed, queue_change

        await self.setup_graph()
        await self.enable_watch()
        self.assertEqual(
            (
                await self.client.put(
                    "/api/calendar/notifications",
                    json={
                        "enabled": True,
                        "source_id": self.bot,
                        "channel_id": "77",
                        "timezone": "UTC",
                        "lead_minutes": 30,
                        "notify_changes": True,
                    },
                )
            ).status_code,
            200,
        )
        with db(write=True) as c:
            version = c.execute(
                "SELECT version FROM calendar_sources WHERE user_id=? AND id=?",
                (self.user, self.calendar),
            ).fetchone()["version"]
            queue_change(
                c, self.user, self.calendar, version, 1, {"added": 1, "updated": 0, "removed": 0}
            )
            payload = json.loads(
                c.execute(
                    "SELECT payload FROM jobs WHERE user_id=? AND kind='reply'", (self.user,)
                ).fetchone()["payload"]
            )
            self.assertTrue(change_allowed(c, self.user, payload))
        self.assertEqual((await self.policy()).status_code, 200)
        with db(read_only=True) as c:
            self.assertTrue(change_allowed(c, self.user, payload))

    async def test_expansion_can_be_revoked_while_calendar_is_excluded(self):
        await self.setup_graph()
        await self.enable_watch()
        self.assertEqual((await self.policy()).status_code, 200)
        self.assertEqual(
            (
                await self.client.put(
                    "/api/calendar/sources/" + self.calendar + "/enabled", json={"enabled": False}
                )
            ).status_code,
            200,
        )
        self.assertEqual(
            (await self.policy(enabled=False, consent=False, policy_version=1)).status_code, 200
        )
        self.assertEqual((await self.policy(enabled=True, policy_version=2)).status_code, 409)

    async def test_rolling_snapshot_preserves_outside_history_and_invalidates_plan(self):
        import app.calendar_graph as graph
        from app.calendar_graph_watch import enqueue_due

        state, client = await self.setup_graph()
        await self.enable_watch()
        await self.policy()
        local = ZoneInfo("Asia/Qyzylorda")
        old_id, removed_id, future_id = str(uuid4()), str(uuid4()), str(uuid4())

        def stamp(year, month, day):
            return datetime(year, month, day, 12, tzinfo=local).timestamp()

        with db(write=True) as c:
            for ident, ts, title in (
                (old_id, stamp(2029, 12, 1), "Past"),
                (removed_id, stamp(2030, 1, 10), "Cancelled"),
                (future_id, stamp(2030, 5, 1), "Outside"),
            ):
                c.execute(
                    "INSERT INTO calendar_events VALUES(?,?,?,?,?,?,?)",
                    (ident, self.user, self.calendar, ts, ts + 3600, title, ident),
                )
            original_revision = c.execute(
                "SELECT revision FROM user_state WHERE user_id=?", (self.user,)
            ).fetchone()["revision"]
            self.assertEqual(enqueue_due(c), 1)
        job = claim("compute")

        class Frozen(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2030, 1, 5, tzinfo=timezone.utc).astimezone(tz or timezone.utc)

        with (
            patch("app.calendar_window.datetime", Frozen),
            patch("app.calendar_graph.http_client", client),
            patch("app.calendar_graph_watch.http_client", client),
            patch("app.calendar_graph.read_json", wraps=graph.read_json) as read,
        ):
            result = await dispatch(job)
        self.assertTrue(result["window_advanced"])
        self.assertEqual(
            (result["coverage_start"], result["coverage_end_exclusive"]),
            ("2029-12-29", "2030-03-30"),
        )
        self.assertIn("startDateTime", read.call_args_list[1].args[4])
        self.assertNotIn("deltatoken", read.call_args_list[1].args[4])
        with db(write=True) as c:
            ids = {
                r["id"]
                for r in c.execute(
                    "SELECT id FROM calendar_events WHERE user_id=? AND source_id=?",
                    (self.user, self.calendar),
                ).fetchall()
            }
            self.assertTrue({old_id, future_id} <= ids)
            self.assertNotIn(removed_id, ids)
            self.assertGreater(
                c.execute(
                    "SELECT revision FROM user_state WHERE user_id=?", (self.user,)
                ).fetchone()["revision"],
                original_revision,
            )
            saved = json.loads(
                decrypt(
                    c.execute(
                        "SELECT ciphertext FROM calendar_graph_state WHERE user_id=?", (self.user,)
                    ).fetchone()["ciphertext"]
                )
            )
            self.assertEqual(
                datetime.fromtimestamp(saved["end_at"], local).date(), date(2030, 3, 30)
            )
            plan_period(c, self.user, date(2030, 2, 1), now=datetime.now(timezone.utc))
            with self.assertRaises(HTTPException) as error:
                plan_period(c, self.user, date(2030, 5, 1), now=datetime.now(timezone.utc))
            self.assertEqual(error.exception.detail["code"], "CALENDAR_OUTSIDE_WINDOW")

    async def test_coverage_change_invalidates_plans_even_without_event_changes(self):
        from app.calendar_graph_watch import enqueue_due

        _, client = await self.setup_graph()
        await self.enable_watch()
        await self.policy()
        with db(write=True) as c:
            before = c.execute(
                "SELECT revision FROM user_state WHERE user_id=?", (self.user,)
            ).fetchone()["revision"]
            enqueue_due(c)
        job = claim("compute")

        class Frozen(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2030, 1, 5, tzinfo=timezone.utc).astimezone(tz or timezone.utc)

        with (
            patch("app.calendar_window.datetime", Frozen),
            patch("app.calendar_graph.http_client", client),
            patch("app.calendar_graph_watch.http_client", client),
        ):
            result = await dispatch(job)
        self.assertEqual((result["added"], result["updated"], result["removed"]), (0, 0, 0))
        with db(read_only=True) as c:
            self.assertGreater(
                c.execute(
                    "SELECT revision FROM user_state WHERE user_id=?", (self.user,)
                ).fetchone()["revision"],
                before,
            )

    async def test_miniapp_can_enable_and_stop_window_without_exposing_credentials(self):
        from app.security import encrypt
        from tests.test_miniapp import signed

        await self.setup_graph()
        await self.enable_watch()
        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
        url, token = "/mini/" + self.bot, signed("123:synthetic")
        body = {
            "init_data": token,
            "calendar_id": self.calendar,
            "enabled": True,
            "expected_watch_version": 1,
            "expected_policy_version": 0,
            "acknowledges_expanded_access": False,
        }
        self.assertEqual(
            (await self.client.post(url + "/calendar/watch/window", json=body)).status_code, 422
        )
        body["acknowledges_expanded_access"] = True
        self.assertEqual(
            (await self.client.post(url + "/calendar/watch/window", json=body)).status_code, 200
        )
        response = await self.client.post(url + "/calendars", json={"init_data": token})
        item = response.json()["items"][0]
        self.assertEqual(item["window_policy"]["ahead_days"], 84)
        self.assertNotIn("watch_credentials", item)
        self.assertNotIn("original-refresh-token", response.text)
        self.assertEqual(
            (
                await self.client.post(
                    url + "/calendar/watch/disable",
                    json={"init_data": token, "calendar_id": self.calendar, "expected_version": 1},
                )
            ).status_code,
            200,
        )
        item = (await self.client.post(url + "/calendars", json={"init_data": token})).json()[
            "items"
        ][0]
        self.assertFalse(item["watch_enabled"])
        self.assertIsNone(item["window_policy"])

    async def test_revocation_during_roll_cannot_apply_or_disable_new_watch(self):
        from contextlib import asynccontextmanager

        import httpx

        from app.calendar_graph_watch import enqueue_due
        from app.calendar_window import set_policy

        state, client = await self.setup_graph()
        await self.enable_watch()
        await self.policy()
        with db(write=True) as c:
            before = c.execute(
                "SELECT ciphertext FROM calendar_graph_state WHERE user_id=?", (self.user,)
            ).fetchone()["ciphertext"]
            enqueue_due(c)
        job = claim("compute")
        calls = []

        @asynccontextmanager
        async def graph_client():
            def respond(request):
                calls.append(request.url.path)
                set_policy(self.user, self.calendar, False, 1, 1)
                return httpx.Response(200, json={"id": "user-1"})

            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
                yield transport

        class Frozen(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2030, 1, 5, tzinfo=timezone.utc).astimezone(tz or timezone.utc)

        with (
            patch("app.calendar_window.datetime", Frozen),
            patch("app.calendar_graph.http_client", graph_client),
            patch("app.calendar_graph_watch.http_client", client),
            self.assertRaises(HTTPException) as error,
        ):
            await dispatch(job)
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(calls, ["/v1.0/me"])
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT enabled,version,ciphertext FROM calendar_graph_watch WHERE user_id=?",
                (self.user,),
            ).fetchone()
            self.assertEqual((row["enabled"], row["version"]), (1, 1))
            self.assertNotIn("window_policy", json.loads(decrypt(row["ciphertext"])))
            self.assertEqual(
                c.execute(
                    "SELECT ciphertext FROM calendar_graph_state WHERE user_id=?", (self.user,)
                ).fetchone()["ciphertext"],
                before,
            )

    async def test_rollover_failure_keeps_cursor_and_events(self):
        from contextlib import asynccontextmanager

        import httpx

        from app.calendar_graph_watch import enqueue_due

        _, client = await self.setup_graph()
        await self.enable_watch()
        await self.policy()
        with db(write=True) as c:
            before = c.execute(
                "SELECT ciphertext FROM calendar_graph_state WHERE user_id=?", (self.user,)
            ).fetchone()["ciphertext"]
            enqueue_due(c)
        job = claim("compute")

        @asynccontextmanager
        async def broken():
            def respond(request):
                if request.url.path == "/v1.0/me":
                    return httpx.Response(200, json={"id": "user-1"})
                return httpx.Response(503)

            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
                yield transport

        class Frozen(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2030, 1, 5, tzinfo=timezone.utc).astimezone(tz or timezone.utc)

        with (
            patch("app.calendar_window.datetime", Frozen),
            patch("app.calendar_graph.http_client", broken),
            patch("app.calendar_graph_watch.http_client", client),
            self.assertRaises(HTTPException),
        ):
            await dispatch(job)
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT ciphertext FROM calendar_graph_state WHERE user_id=?", (self.user,)
                ).fetchone()["ciphertext"],
                before,
            )
            self.assertEqual(
                c.execute(
                    "SELECT title FROM calendar_events WHERE user_id=?", (self.user,)
                ).fetchone()["title"],
                "Lecture",
            )

    async def test_policy_change_after_preview_cannot_commit_old_window(self):
        from app.calendar_graph_watch import enqueue_due
        from app.calendar_sources import apply as real_apply
        from app.calendar_window import set_policy

        _, client = await self.setup_graph()
        await self.enable_watch()
        await self.policy()
        with db(write=True) as c:
            before = c.execute(
                "SELECT ciphertext FROM calendar_graph_state WHERE user_id=?", (self.user,)
            ).fetchone()["ciphertext"]
            enqueue_due(c)
        job = claim("compute")

        def revoke_then_apply(*args):
            set_policy(self.user, self.calendar, False, 1, 1)
            return real_apply(*args)

        class Frozen(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2030, 1, 5, tzinfo=timezone.utc).astimezone(tz or timezone.utc)

        with (
            patch("app.calendar_window.datetime", Frozen),
            patch("app.calendar_graph.http_client", client),
            patch("app.calendar_graph_watch.http_client", client),
            patch("app.calendar_sources.apply", side_effect=revoke_then_apply),
            self.assertRaises(HTTPException) as error,
        ):
            await dispatch(job)
        self.assertEqual(error.exception.status_code, 409)
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT ciphertext FROM calendar_graph_state WHERE user_id=?", (self.user,)
                ).fetchone()["ciphertext"],
                before,
            )

    async def test_full_snapshot_preserves_unverifiable_removal_outside_coverage(self):
        from app.calendar_graph import save_preview

        await self.setup_graph()
        outside = str(uuid4())
        with db(write=True) as c:
            state = json.loads(
                decrypt(
                    c.execute(
                        "SELECT ciphertext FROM calendar_graph_state WHERE user_id=?", (self.user,)
                    ).fetchone()["ciphertext"]
                )
            )
            version = c.execute(
                "SELECT version FROM calendar_sources WHERE user_id=? AND id=?",
                (self.user, self.calendar),
            ).fetchone()["version"]
            c.execute(
                "INSERT INTO calendar_events VALUES(?,?,?,?,?,?,?)",
                (
                    outside,
                    self.user,
                    self.calendar,
                    state["start_at"] - 7200,
                    state["start_at"] - 3600,
                    "Outside",
                    "outside",
                ),
            )
        draft = save_preview(
            self.user,
            self.calendar,
            version,
            [{"id": outside, "removed": True}],
            state,
            reset_cursor=True,
        )
        self.assertNotIn(outside, draft["removed_ids"])


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class RollingWindowPostgreSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.tearDownClass()

    def test_policy_race_and_transactional_window_reconciliation(self):
        from cryptography.fernet import Fernet

        from app.calendar_graph import save_preview
        from app.calendar_sources import apply, create_source
        from app.calendar_window import require_policy, set_policy
        from app.security import encrypt

        user = str(uuid4())
        with patch.dict(os.environ, {"KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode()}):
            ident = create_source(user, "Calendar", "UTC")["id"]
            original_state = {
                "start_at": 80.0,
                "end_at": 180.0,
                "synced_at": time.time(),
                "account_hash": "test",
                "delta_link": "https://graph.microsoft.com/v1.0/me/calendarView/delta?$deltatoken=old",
            }
            next_state = {**original_state, "start_at": 90.0, "end_at": 210.0}
            past, removed = str(uuid4()), str(uuid4())
            with db(write=True) as c:
                c.execute(
                    "INSERT INTO calendar_graph_state VALUES(?,?,?)",
                    (user, ident, encrypt(json.dumps(original_state))),
                )
                c.execute(
                    "INSERT INTO calendar_graph_watch VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        user,
                        ident,
                        1,
                        encrypt(json.dumps({"refresh_token": "synthetic-refresh-token"})),
                        1,
                        time.time(),
                        15,
                        time.time(),
                        None,
                    ),
                )
                c.execute(
                    "INSERT INTO calendar_events VALUES(?,?,?,?,?,?,?)",
                    (past, user, ident, 10, 20, "Outside", "outside"),
                )
                c.execute(
                    "INSERT INTO calendar_events VALUES(?,?,?,?,?,?,?)",
                    (removed, user, ident, 100, 110, "Inside", "inside"),
                )
            self.assertEqual(set_policy(user, ident, True, 1, 0)["policy_version"], 1)
            draft = save_preview(
                user,
                ident,
                0,
                [{"id": past, "removed": True}],
                next_state,
                watch_version=1,
                reset_cursor=True,
            )
            self.assertEqual(draft["removed"], 1)
            self.assertEqual(set_policy(user, ident, False, 1, 1)["policy_version"], 2)

            def guard(c):
                require_policy(c, user, ident, 1, 1)

            with self.assertRaises(HTTPException) as error:
                apply(user, ident, draft["id"], draft["digest"], 1, None, guard)
            self.assertEqual(error.exception.status_code, 409)
            with db(read_only=True) as c:
                self.assertEqual(
                    c.execute(
                        "SELECT count(*) AS n FROM calendar_events WHERE user_id=?", (user,)
                    ).fetchone()["n"],
                    2,
                )
            self.assertEqual(set_policy(user, ident, True, 1, 2)["policy_version"], 3)
            draft = save_preview(
                user,
                ident,
                0,
                [{"id": past, "removed": True}],
                next_state,
                watch_version=1,
                reset_cursor=True,
            )
            result = apply(
                user,
                ident,
                draft["id"],
                draft["digest"],
                1,
                None,
                lambda c: require_policy(c, user, ident, 1, 3),
            )
            self.assertEqual(result["removed"], 1)
            with db(write=True) as c:
                rows = c.execute(
                    "SELECT id FROM calendar_events WHERE user_id=?", (user,)
                ).fetchall()
                self.assertEqual([row["id"] for row in rows], [past])
                c.execute("DELETE FROM calendar_sources WHERE user_id=?", (user,))
                c.execute("DELETE FROM changes WHERE user_id=?", (user,))
                c.execute("DELETE FROM user_state WHERE user_id=?", (user,))
