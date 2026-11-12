"""Calendar import, planner occupancy, reminders and owner isolation."""

import hashlib
import json
import os
import tempfile
import time
import unittest
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app.calendar_parse import parse
from app.calendar_reminders import due, in_quiet
from app.db import db
from app.main import app
from app.models import Schedule, Task
from app.planner import plan_period
from app.security import encrypt
from app.service import add_task, save_schedule
from app.worker import claim, dispatch


def ics(*events):
    return (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"
        + "".join("BEGIN:VEVENT\r\n" + value + "END:VEVENT\r\n" for value in events)
        + "END:VCALENDAR\r\n"
    ).encode()


def event(uid="one", start="20300107T100000", end="20300107T110000", extra=""):
    return f"UID:{uid}\r\nDTSTART;TZID=Asia/Qyzylorda:{start}\r\nDTEND;TZID=Asia/Qyzylorda:{end}\r\nSUMMARY:Lecture\r\n{extra}"


class CalendarFixture(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user, self.other, self.bot = str(uuid4()), str(uuid4()), str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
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
                "INSERT INTO sources VALUES(?,?,?,?)", (self.bot, self.user, "telegram", '["77"]')
            )
            c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (self.bot, self.user, '["77"]'))
            c.execute(
                "INSERT INTO source_secrets VALUES(?,?,?)",
                (self.bot, self.user, encrypt(json.dumps({"bot_token": "synthetic"}))),
            )
            save_schedule(
                c,
                self.user,
                Schedule(
                    timezone="Asia/Qyzylorda",
                    available_windows=[{"weekday": 0, "start": "09:00", "end": "12:00"}],
                ),
            )
            self.task = add_task(
                c,
                self.user,
                Task(title="Algebra", duration_minutes=90, deadline="2030-01-08T18:00:00+05:00"),
            )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("calendar-" + self.user, 1)),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        )
        created = await self.client.post(
            "/api/calendar/sources", json={"name": "School", "timezone": "Asia/Qyzylorda"}
        )
        self.assertEqual(created.status_code, 201, created.text)
        self.calendar = created.json()["id"]

    async def asyncTearDown(self):
        await self.client.aclose()
        self.env.stop()
        self.tmp.cleanup()

    async def preview(self, data, mode="replace_range", start="2030-01-07", end="2030-01-15"):
        return await self.client.post(
            "/api/calendar/sources/" + self.calendar + "/imports",
            files={"file": ("school.ics", data, "text/calendar")},
            data={"start": start, "end_exclusive": end, "mode": mode},
        )

    async def apply(self, value):
        return await self.client.post(
            "/api/calendar/sources/" + self.calendar + "/imports/" + value["id"] + "/apply",
            json={"digest": value["digest"]},
        )

    def plan(self):
        with db(write=True) as c:
            return plan_period(
                c, self.user, date(2030, 1, 7), now=datetime(2030, 1, 7, 0, tzinfo=timezone.utc)
            )[0]


class CalendarTests(CalendarFixture):
    async def test_review_import_blocks_busy_time_and_reconcile_does_not_change_tasks(self):
        before = self.plan()
        value = await self.preview(ics(event()))
        self.assertEqual(value.status_code, 201, value.text)
        draft = value.json()
        self.assertEqual((draft["added"], draft["removed"]), (1, 0))
        self.assertEqual([item["title"] for item in draft["added_events"]], ["Lecture"])
        self.assertEqual(draft["removed_events"], [])
        self.assertEqual(self.plan()["steps"], before["steps"])
        self.assertEqual((await self.apply(draft)).json()["status"], "applied")
        result = self.plan()
        busy_start = datetime(2030, 1, 7, 5, tzinfo=timezone.utc)
        busy_end = datetime(2030, 1, 7, 6, tzinfo=timezone.utc)
        self.assertTrue(
            all(
                datetime.fromisoformat(s["end"]) <= busy_start
                or datetime.fromisoformat(s["start"]) >= busy_end
                for s in result["steps"]
            )
        )
        self.assertEqual(sum(s["duration_minutes"] for s in result["steps"]), 90)
        repeat = (await self.preview(ics(event()))).json()
        self.assertEqual((repeat["added"], repeat["updated"], repeat["removed"]), (0, 0, 0))
        self.assertEqual((await self.apply(repeat)).json()["calendar_version"], 1)
        changed = (
            await self.preview(ics(event(start="20300107T103000", end="20300107T113000")))
        ).json()
        self.assertEqual((changed["added"], changed["updated"], changed["removed"]), (0, 1, 0))
        self.assertEqual(changed["updated_events"][0]["before"]["title"], "Lecture")
        self.assertEqual(
            changed["updated_events"][0]["after"]["start_at"]
            - changed["updated_events"][0]["before"]["start_at"],
            1800,
        )
        await self.apply(changed)
        merge = (await self.preview(ics(), mode="merge")).json()
        self.assertEqual((merge["removed"], merge["removed_events"]), (0, []))
        removal = (await self.preview(ics())).json()
        self.assertEqual(removal["removed"], 1)
        self.assertEqual([item["title"] for item in removal["removed_events"]], ["Lecture"])
        await self.apply(removal)
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT title FROM tasks WHERE id=?", (self.task,)).fetchone()["title"],
                "Algebra",
            )
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM calendar_events").fetchone()["n"], 0
            )

    async def test_conflicting_previews_digest_and_cross_account_are_rejected(self):
        one = (await self.preview(ics(event()))).json()
        two = (await self.preview(ics(event(uid="two")))).json()
        url = "/api/calendar/sources/" + self.calendar + "/imports/" + one["id"] + "/apply"
        self.assertEqual((await self.client.post(url, json={"digest": "0" * 64})).status_code, 409)
        foreign = {"Authorization": "Bearer " + self.other}
        self.assertEqual(
            (
                await self.client.post(url, json={"digest": one["digest"]}, headers=foreign)
            ).status_code,
            404,
        )
        self.assertEqual((await self.apply(one)).status_code, 200)
        self.assertEqual((await self.apply(one)).json()["status"], "already_applied")
        self.assertEqual((await self.apply(two)).status_code, 409)

    async def test_bad_calendar_never_removes_previous_events(self):
        draft = (await self.preview(ics(event()))).json()
        await self.apply(draft)
        invalid = ics(event(extra="RRULE:FREQ=MINUTELY\r\n"))
        self.assertEqual((await self.preview(invalid)).status_code, 422)
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM calendar_events").fetchone()["n"], 1
            )

    async def test_reminder_opt_in_deduplicates_and_revocation_discards_delivery(self):
        now = time.time()
        event_id = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO calendar_events VALUES(?,?,?,?,?,?,?)",
                (
                    event_id,
                    self.user,
                    self.calendar,
                    now + 600,
                    now + 3600,
                    "Synthetic event",
                    "a" * 64,
                ),
            )
            self.assertEqual(due(c, now), 0)
        data = {
            "enabled": True,
            "source_id": self.bot,
            "channel_id": "77",
            "timezone": "Asia/Qyzylorda",
            "lead_minutes": 30,
        }
        response = await self.client.put("/api/calendar/notifications", json=data)
        self.assertEqual(response.status_code, 200, response.text)
        with db(write=True) as c:
            self.assertEqual(due(c, now), 1)
            self.assertEqual(due(c, now), 0)
        self.assertEqual((await self.client.delete("/api/calendar/notifications")).status_code, 200)
        job = claim("fast")
        with patch("app.connectors.send_reply", AsyncMock()) as send:
            self.assertEqual(await dispatch(job), {"status": "discarded"})
            send.assert_not_awaited()

    async def test_quiet_hours_suppress_reminders_and_invalid_destination(self):
        moment = datetime(2030, 1, 7, 22, 30, tzinfo=timezone.utc)
        self.assertTrue(in_quiet(moment, "UTC", "22:00", "07:00"))
        self.assertFalse(in_quiet(moment.replace(hour=12), "UTC", "22:00", "07:00"))
        response = await self.client.put(
            "/api/calendar/notifications",
            json={
                "enabled": True,
                "source_id": self.bot,
                "channel_id": "other",
                "timezone": "UTC",
                "lead_minutes": 30,
            },
        )
        self.assertEqual(response.status_code, 403)


class CalendarParser(unittest.TestCase):
    def test_weekly_exdate_and_single_all_day(self):
        item = event(
            extra="RRULE:FREQ=WEEKLY;BYDAY=MO;COUNT=4\r\nEXDATE;TZID=Asia/Qyzylorda:20300114T100000\r\n"
        )
        all_day = "UID:day\r\nDTSTART;VALUE=DATE:20300108\r\nDTEND;VALUE=DATE:20300109\r\nSUMMARY:All day\r\n"
        rows = parse(
            ics(item, all_day),
            "2030-01-06T19:00:00+00:00",
            "2030-02-05T19:00:00+00:00",
            "Asia/Qyzylorda",
        )
        self.assertEqual(len(rows), 4)
        self.assertEqual(sum(r["title"] == "Lecture" for r in rows), 3)
        self.assertEqual(
            next(r for r in rows if r["title"] == "All day")["end_at"]
            - next(r for r in rows if r["title"] == "All day")["start_at"],
            86400,
        )

    def test_recurrence_overrides_and_dst_gaps_fail_closed(self):
        ranges = ("2030-03-01T00:00:00+00:00", "2030-04-01T00:00:00+00:00", "Europe/Berlin")
        override = ics(event(extra="RECURRENCE-ID:20300107T050000Z\r\n"))
        with self.assertRaises(ValueError):
            parse(override, *ranges)
        gap = "UID:gap\r\nDTSTART;TZID=Europe/Berlin:20300331T023000\r\nDTEND;TZID=Europe/Berlin:20300331T033000\r\nSUMMARY:Gap\r\n"
        with self.assertRaises(ValueError):
            parse(ics(gap), *ranges)


class GraphCalendarTests(CalendarFixture):
    async def test_graph_delta_pagination_confirmation_delete_and_account_binding(self):
        from contextlib import asynccontextmanager

        page = {"number": 0, "account": "user-1", "round": 1}
        first = {
            "id": "graph-1",
            "subject": "Class",
            "showAs": "busy",
            "start": {"dateTime": "2030-01-07T05:00:00.0000000", "timeZone": "UTC"},
            "end": {"dateTime": "2030-01-07T06:00:00.0000000", "timeZone": "UTC"},
        }
        second = {**first, "id": "graph-2", "subject": "Exam"}

        def respond(request):
            self.assertEqual(request.headers["authorization"], "Bearer synthetic-token")
            if request.url.path == "/v1.0/me":
                return httpx.Response(200, json={"id": page["account"]})
            if page["round"] == 1 and page["number"] == 0:
                page["number"] += 1
                return httpx.Response(
                    200,
                    json={
                        "value": [first],
                        "@odata.nextLink": "https://graph.microsoft.com/v1.0/me/calendarView/delta?$skiptoken=page2",
                    },
                )
            if page["round"] == 1:
                return httpx.Response(
                    200,
                    json={
                        "value": [second],
                        "@odata.deltaLink": "https://graph.microsoft.com/v1.0/me/calendarView/delta?$deltatoken=round1",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "value": [
                        {**first, "subject": "Moved"},
                        {"id": "graph-2", "@removed": {"reason": "deleted"}},
                    ],
                    "@odata.deltaLink": "https://graph.microsoft.com/v1.0/me/calendarView/delta?$deltatoken=round2",
                },
            )

        @asynccontextmanager
        async def client():
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
                yield transport

        url = "/api/calendar/sources/" + self.calendar + "/graph-preview"
        body = {
            "access_token": "synthetic-token",
            "start": "2030-01-07",
            "end_exclusive": "2030-01-15",
            "acknowledges_calendar_access": True,
        }
        with patch("app.calendar_graph.http_client", client):
            response = await self.client.post(url, json=body)
            self.assertEqual(response.status_code, 201, response.text)
            draft = response.json()
            self.assertEqual((draft["added"], draft["updated"], draft["removed"]), (2, 0, 0))
            with db(read_only=True) as c:
                self.assertIsNone(
                    c.execute(
                        "SELECT 1 FROM calendar_graph_state WHERE user_id=?", (self.user,)
                    ).fetchone()
                )
                ciphertext = c.execute(
                    "SELECT ciphertext FROM calendar_imports WHERE id=?", (draft["id"],)
                ).fetchone()["ciphertext"]
                self.assertNotIn("synthetic-token", ciphertext)
                self.assertNotIn("deltatoken", ciphertext)
            self.assertEqual((await self.apply(draft)).status_code, 200)
            page["round"] = 2
            update = await self.client.post(url, json=body)
            self.assertEqual(update.status_code, 201, update.text)
            self.assertEqual(
                (update.json()["added"], update.json()["updated"], update.json()["removed"]),
                (0, 1, 1),
            )
            self.assertEqual((await self.apply(update.json())).status_code, 200)
            with db(read_only=True) as c:
                self.assertEqual(
                    c.execute(
                        "SELECT title FROM calendar_events WHERE user_id=?", (self.user,)
                    ).fetchone()["title"],
                    "Moved",
                )
            page["account"] = "different-user"
            self.assertEqual((await self.client.post(url, json=body)).status_code, 403)
            self.assertEqual((await self.preview(ics(event()))).status_code, 409)

    async def test_graph_refuses_untrusted_pagination_and_keeps_cursor_unchanged(self):
        from contextlib import asynccontextmanager

        hits = []

        def respond(request):
            hits.append(request.url.host)
            if request.url.path == "/v1.0/me":
                return httpx.Response(200, json={"id": "user-1"})
            return httpx.Response(
                200,
                json={
                    "value": [],
                    "@odata.nextLink": "https://attacker.invalid/v1.0/me/calendarView/delta?stolen=1",
                },
            )

        @asynccontextmanager
        async def client():
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
                yield transport

        body = {
            "access_token": "synthetic-token",
            "start": "2030-01-07",
            "end_exclusive": "2030-01-15",
            "acknowledges_calendar_access": True,
        }
        with patch("app.calendar_graph.http_client", client):
            response = await self.client.post(
                "/api/calendar/sources/" + self.calendar + "/graph-preview", json=body
            )
        self.assertEqual(response.status_code, 502)
        self.assertEqual(hits, ["graph.microsoft.com", "graph.microsoft.com"])
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute(
                    "SELECT 1 FROM calendar_graph_state WHERE user_id=?", (self.user,)
                ).fetchone()
            )


class GraphWatchTests(CalendarFixture):
    async def test_stale_graph_suppresses_new_and_queued_reminders(self):
        from app.calendar_reminders import allowed, decision, due
        from app.outbound import OutboundDeferred
        from app.worker import fail, run_once

        await self.setup_graph()
        await self.enable_watch()
        response = await self.client.put(
            "/api/calendar/notifications",
            json={
                "enabled": True,
                "source_id": self.bot,
                "channel_id": "77",
                "timezone": "UTC",
                "lead_minutes": 30,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        now = time.time()
        with db(write=True) as c:
            c.execute(
                "UPDATE calendar_events SET start_at=?,end_at=? WHERE user_id=? AND source_id=?",
                (now + 600, now + 1800, self.user, self.calendar),
            )
            c.execute(
                "UPDATE calendar_graph_watch SET last_success_at=? WHERE user_id=? AND source_id=?",
                (now - 3601, self.user, self.calendar),
            )
            self.assertEqual(due(c, now), 0)
            c.execute(
                "UPDATE calendar_graph_watch SET last_success_at=? WHERE user_id=? AND source_id=?",
                (now, self.user, self.calendar),
            )
            self.assertEqual(due(c, now), 1)
        job = claim("fast")
        payload = json.loads(job["payload"])
        with db(write=True) as c:
            self.assertTrue(allowed(c, self.user, payload, now))
            c.execute(
                "UPDATE calendar_graph_watch SET last_success_at=? WHERE user_id=? AND source_id=?",
                (now - 3601, self.user, self.calendar),
            )
            self.assertFalse(allowed(c, self.user, payload, now))
        with db(write=True) as c:
            c.execute(
                "UPDATE calendar_graph_watch SET last_error='reauthorization_required',enabled=0 WHERE user_id=? AND source_id=?",
                (self.user, self.calendar),
            )
            self.assertEqual(decision(c, self.user, payload, now), "defer")
            self.assertEqual(decision(c, self.user, payload, now + 601), "discard")
        with patch("app.connectors.send_reply", AsyncMock()) as send:
            with self.assertRaises(OutboundDeferred) as deferred:
                await dispatch(job)
            send.assert_not_awaited()
            self.assertFalse(deferred.exception.charge_attempt)
            fail(job, deferred.exception)
            with db(write=True) as c:
                queued = c.execute(
                    "SELECT status,attempts FROM jobs WHERE id=?", (job["id"],)
                ).fetchone()
                self.assertEqual((queued["status"], queued["attempts"]), ("pending", 0))
                c.execute(
                    "UPDATE calendar_graph_watch SET last_error=NULL,enabled=1,last_success_at=? WHERE user_id=? AND source_id=?",
                    (now, self.user, self.calendar),
                )
                c.execute("UPDATE jobs SET available_at=0 WHERE id=?", (job["id"],))
                self.assertEqual(due(c, now), 0)
            send.return_value = {"status": "sent"}
            self.assertTrue(await run_once("fast"))
            send.assert_awaited_once()
            with db(read_only=True) as c:
                result = c.execute(
                    "SELECT status,result FROM jobs WHERE id=?", (job["id"],)
                ).fetchone()
                self.assertEqual(result["status"], "completed")
                self.assertEqual(json.loads(result["result"])["status"], "sent")
            self.assertIsNone(claim("fast"))

    async def test_intentionally_paused_watch_keeps_confirmed_snapshot_reminders(self):
        from app.calendar_reminders import due

        await self.setup_graph()
        await self.enable_watch()
        await self.client.delete("/api/calendar/sources/" + self.calendar + "/graph-watch")
        response = await self.client.put(
            "/api/calendar/notifications",
            json={
                "enabled": True,
                "source_id": self.bot,
                "channel_id": "77",
                "timezone": "UTC",
                "lead_minutes": 30,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        now = time.time()
        with db(write=True) as c:
            c.execute(
                "UPDATE calendar_events SET start_at=?,end_at=? WHERE user_id=? AND source_id=?",
                (now + 600, now + 1800, self.user, self.calendar),
            )
            self.assertEqual(due(c, now), 1)

    async def setup_graph(self):
        from contextlib import asynccontextmanager

        state = {"round": 1, "invalid": False, "calls": []}

        def respond(request):
            state["calls"].append((request.method, request.url.host, request.url.path))
            if request.url.host == "login.microsoftonline.com":
                if state["invalid"]:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                return httpx.Response(
                    200,
                    json={
                        "access_token": "rotated-access-token",
                        "refresh_token": "rotated-refresh-token",
                    },
                )
            if request.url.path == "/v1.0/me":
                return httpx.Response(200, json={"id": "user-1"})
            item = {
                "id": "graph-1",
                "subject": "Lecture" if state["round"] == 1 else "Changed",
                "showAs": "busy",
                "start": {"dateTime": "2030-01-07T05:00:00", "timeZone": "UTC"},
                "end": {"dateTime": "2030-01-07T06:00:00", "timeZone": "UTC"},
            }
            return httpx.Response(
                200,
                json={
                    "value": [item],
                    "@odata.deltaLink": "https://graph.microsoft.com/v1.0/me/calendarView/delta?$deltatoken=round"
                    + str(state["round"]),
                },
            )

        @asynccontextmanager
        async def client():
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
                yield transport

        body = {
            "access_token": "synthetic-access-token",
            "start": "2030-01-07",
            "end_exclusive": "2030-01-15",
            "acknowledges_calendar_access": True,
        }
        with patch("app.calendar_graph.http_client", client):
            draft = await self.client.post(
                "/api/calendar/sources/" + self.calendar + "/graph-preview", json=body
            )
            self.assertEqual(draft.status_code, 201, draft.text)
            self.assertEqual((await self.apply(draft.json())).status_code, 200)
        return state, client

    async def enable_watch(self):
        return await self.client.put(
            "/api/calendar/sources/" + self.calendar + "/graph-watch",
            json={
                "client_id": str(uuid4()),
                "tenant": "common",
                "refresh_token": "original-refresh-token",
                "interval_minutes": 15,
                "acknowledges_background_access": True,
            },
        )

    async def test_background_poll_rotates_token_applies_delta_and_notifies(self):
        from app.calendar_graph_watch import enqueue_due
        from app.security import decrypt

        state, client = await self.setup_graph()
        result = await self.enable_watch()
        self.assertEqual(result.status_code, 200, result.text)
        notifications = {
            "enabled": True,
            "source_id": self.bot,
            "channel_id": "77",
            "timezone": "UTC",
            "lead_minutes": 30,
            "notify_changes": True,
        }
        self.assertEqual(
            (await self.client.put("/api/calendar/notifications", json=notifications)).status_code,
            200,
        )
        with db(write=True) as c:
            self.assertEqual(enqueue_due(c), 1)
            self.assertEqual(enqueue_due(c), 0)
        job = claim("compute")
        self.assertEqual(job["kind"], "calendar_graph_poll")
        self.assertNotIn("refresh-token", job["payload"])
        state["round"] = 2
        with (
            patch("app.calendar_graph.http_client", client),
            patch("app.calendar_graph_watch.http_client", client),
        ):
            result = await dispatch(job)
        self.assertEqual((result["updated"], result["removed"]), (1, 0))
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT ciphertext FROM calendar_graph_watch WHERE user_id=?", (self.user,)
            ).fetchone()
            self.assertNotIn("refresh-token", row["ciphertext"])
            self.assertEqual(
                json.loads(decrypt(row["ciphertext"]))["refresh_token"], "rotated-refresh-token"
            )
            self.assertEqual(
                c.execute(
                    "SELECT title FROM calendar_events WHERE user_id=?", (self.user,)
                ).fetchone()["title"],
                "Changed",
            )
            notice = c.execute(
                "SELECT payload FROM jobs WHERE user_id=? AND kind='reply' AND dedupe_key LIKE 'calendar-change:%'",
                (self.user,),
            ).fetchone()
            self.assertIsNotNone(notice)
            self.assertIn("изменено 1", json.loads(notice["payload"])["text"])
        watch = (
            await self.client.get("/api/calendar/sources/" + self.calendar + "/graph-watch")
        ).json()
        self.assertTrue(watch["enabled"])
        self.assertFalse(watch["stale"])
        self.assertNotIn("rotated-refresh-token", json.dumps(watch))

    async def test_full_queue_keeps_snapshot_and_coalesces_notice_until_capacity_returns(self):
        from app.calendar_graph_watch import enqueue_due
        from app.calendar_reminders import flush_changes, queue_change
        from app.service import enqueue

        state, client = await self.setup_graph()
        await self.enable_watch()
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
        with patch.dict(os.environ, {"KNOWLY_MAX_DELIVERY_PENDING_JOBS": "1"}):
            with db(write=True) as c:
                enqueue_due(c)
                blocker = enqueue(c, self.user, "reply", {"text": "busy"}, "test-blocker")
            job = claim("compute")
            state["round"] = 2
            with (
                patch("app.calendar_graph.http_client", client),
                patch("app.calendar_graph_watch.http_client", client),
            ):
                result = await dispatch(job)
            self.assertEqual(result["updated"], 1)
            with db(write=True) as c:
                self.assertEqual(
                    c.execute(
                        "SELECT title FROM calendar_events WHERE user_id=?", (self.user,)
                    ).fetchone()["title"],
                    "Changed",
                )
                outbox = c.execute(
                    "SELECT * FROM calendar_change_outbox WHERE user_id=?", (self.user,)
                ).fetchone()
                self.assertEqual(outbox["updated"], 1)
                self.assertNotIn("Changed", json.dumps(dict(outbox)))
                version = outbox["calendar_version"] + 1
                c.execute(
                    "UPDATE calendar_sources SET version=? WHERE user_id=? AND id=?",
                    (version, self.user, self.calendar),
                )
                queue_change(
                    c,
                    self.user,
                    self.calendar,
                    version,
                    outbox["watch_version"],
                    {"added": 2, "updated": 0, "removed": 1},
                )
                outbox = c.execute(
                    "SELECT * FROM calendar_change_outbox WHERE user_id=?", (self.user,)
                ).fetchone()
                self.assertEqual((outbox["added"], outbox["updated"], outbox["removed"]), (2, 1, 1))
                c.execute("DELETE FROM jobs WHERE id=?", (blocker,))
                c.execute(
                    "UPDATE calendar_change_outbox SET next_attempt=0 WHERE user_id=?", (self.user,)
                )
                self.assertEqual(flush_changes(c), 1)
                self.assertEqual(flush_changes(c), 0)
                notice = c.execute(
                    "SELECT payload FROM jobs WHERE user_id=? AND dedupe_key LIKE 'calendar-change:%'",
                    (self.user,),
                ).fetchall()
                self.assertEqual(len(notice), 1)
                text = json.loads(notice[0]["payload"])["text"]
                self.assertIn("добавлено 2, изменено 1, удалено 1", text)

    async def test_waiting_notice_is_discarded_after_notification_permission_changes(self):
        from app.calendar_reminders import flush_changes, queue_change

        await self.setup_graph()
        await self.enable_watch()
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
        from app.queueing import capacity_error

        with patch("app.service.enqueue", side_effect=capacity_error("delivery")):
            with db(write=True) as c:
                version = c.execute(
                    "SELECT version FROM calendar_sources WHERE user_id=? AND id=?",
                    (self.user, self.calendar),
                ).fetchone()["version"]
                queue_change(
                    c,
                    self.user,
                    self.calendar,
                    version,
                    1,
                    {"added": 1, "updated": 0, "removed": 0},
                )
                self.assertIsNotNone(
                    c.execute(
                        "SELECT 1 FROM calendar_change_outbox WHERE user_id=?", (self.user,)
                    ).fetchone()
                )
        await self.client.delete("/api/calendar/notifications")
        with db(write=True) as c:
            c.execute(
                "UPDATE calendar_change_outbox SET next_attempt=0 WHERE user_id=?", (self.user,)
            )
            self.assertEqual(flush_changes(c), 0)
            self.assertIsNone(
                c.execute(
                    "SELECT 1 FROM calendar_change_outbox WHERE user_id=?", (self.user,)
                ).fetchone()
            )
            self.assertIsNone(
                c.execute(
                    "SELECT 1 FROM jobs WHERE user_id=? AND dedupe_key LIKE 'calendar-change:%'",
                    (self.user,),
                ).fetchone()
            )

    async def test_waiting_notice_obeys_quiet_hours_and_expires(self):
        from app.calendar_reminders import change_allowed, flush_changes

        await self.setup_graph()
        await self.enable_watch()
        await self.client.put(
            "/api/calendar/notifications",
            json={
                "enabled": True,
                "source_id": self.bot,
                "channel_id": "77",
                "timezone": "UTC",
                "lead_minutes": 30,
                "notify_changes": True,
                "quiet_start": "22:00",
                "quiet_end": "08:00",
            },
        )
        now = datetime(2030, 1, 7, 23, 0, tzinfo=timezone.utc).timestamp()
        with db(write=True) as c:
            version = c.execute(
                "SELECT version FROM calendar_sources WHERE user_id=? AND id=?",
                (self.user, self.calendar),
            ).fetchone()["version"]
            c.execute(
                "INSERT INTO calendar_change_outbox VALUES(?,?,?,?,?,?,?,?,?,?)",
                (self.user, self.calendar, version, 1, 1, 1, 0, 0, now, now),
            )
            self.assertEqual(flush_changes(c, now), 1)
            notice = c.execute(
                "SELECT payload,available_at FROM jobs WHERE user_id=? AND dedupe_key LIKE 'calendar-change:%'",
                (self.user,),
            ).fetchone()
            self.assertEqual(datetime.fromtimestamp(notice["available_at"], timezone.utc).hour, 8)
            self.assertTrue(
                change_allowed(c, self.user, json.loads(notice["payload"]), notice["available_at"])
            )
            c.execute(
                "INSERT INTO calendar_change_outbox VALUES(?,?,?,?,?,?,?,?,?,?)",
                (self.user, self.calendar, version, 1, 1, 1, 0, 0, now - 49 * 3600, now),
            )
            self.assertEqual(flush_changes(c, now), 0)
            self.assertIsNone(
                c.execute(
                    "SELECT 1 FROM calendar_change_outbox WHERE user_id=?", (self.user,)
                ).fetchone()
            )

    async def test_revocation_prevents_queued_poll_from_contacting_provider(self):
        from app.calendar_graph_watch import enqueue_due

        state, client = await self.setup_graph()
        await self.enable_watch()
        with db(write=True) as c:
            enqueue_due(c)
        job = claim("compute")
        self.assertEqual(
            (
                await self.client.delete("/api/calendar/sources/" + self.calendar + "/graph-watch")
            ).status_code,
            200,
        )
        before = len(state["calls"])
        with (
            patch("app.calendar_graph.http_client", client),
            patch("app.calendar_graph_watch.http_client", client),
            self.assertRaises(HTTPException) as error,
        ):
            await dispatch(job)
        self.assertEqual(error.exception.status_code, 403)
        self.assertEqual(len(state["calls"]), before)
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT ciphertext FROM calendar_graph_watch WHERE user_id=?", (self.user,)
                ).fetchone()["ciphertext"],
                "",
            )

    async def test_invalid_grant_disables_watch_and_prevents_stale_plans(self):
        from app.calendar_graph_watch import enqueue_due

        state, client = await self.setup_graph()
        await self.enable_watch()
        with db(write=True) as c:
            enqueue_due(c)
        job = claim("compute")
        state["invalid"] = True
        with (
            patch("app.calendar_graph_watch.http_client", client),
            self.assertRaises(HTTPException),
        ):
            await dispatch(job)
        watch = (
            await self.client.get("/api/calendar/sources/" + self.calendar + "/graph-watch")
        ).json()
        self.assertFalse(watch["enabled"])
        self.assertEqual(watch["last_error"], "reauthorization_required")
        with db(write=True) as c, self.assertRaises(HTTPException) as error:
            plan_period(c, self.user, date(2030, 1, 7), now=datetime.now(timezone.utc))
        self.assertEqual(error.exception.detail["code"], "CALENDAR_STALE")

    async def test_pausing_calendar_preserves_credentials_for_queued_poll(self):
        from app.calendar_graph_watch import enqueue_due

        state, client = await self.setup_graph()
        await self.enable_watch()
        with db(write=True) as c:
            enqueue_due(c)
        job = claim("compute")
        before = len(state["calls"])
        self.assertEqual(
            (
                await self.client.put(
                    "/api/calendar/sources/" + self.calendar + "/enabled", json={"enabled": False}
                )
            ).status_code,
            200,
        )
        with (
            patch("app.calendar_graph_watch.http_client", client),
            self.assertRaises(HTTPException),
        ):
            await dispatch(job)
        self.assertEqual(len(state["calls"]), before)
        with db(read_only=True) as c:
            watch = c.execute(
                "SELECT * FROM calendar_graph_watch WHERE user_id=?", (self.user,)
            ).fetchone()
            self.assertTrue(watch["enabled"])
            self.assertTrue(watch["ciphertext"])
            self.assertIsNone(watch["last_error"])

    async def test_stale_provider_failure_cannot_clear_reenabled_calendar(self):
        from contextlib import asynccontextmanager

        from app.calendar_graph_watch import enqueue_due
        from app.calendar_sources import toggle

        await self.setup_graph()
        await self.enable_watch()
        with db(write=True) as c:
            enqueue_due(c)
        job = claim("compute")

        async def respond(request):
            toggle(self.user, self.calendar, False)
            toggle(self.user, self.calendar, True)
            return httpx.Response(400, json={"error": "invalid_grant"})

        @asynccontextmanager
        async def client():
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as instance:
                yield instance

        with (
            patch("app.calendar_graph_watch.http_client", client),
            self.assertRaises(HTTPException),
        ):
            await dispatch(job)
        with db(read_only=True) as c:
            watch = c.execute(
                "SELECT * FROM calendar_graph_watch WHERE user_id=?", (self.user,)
            ).fetchone()
            self.assertTrue(watch["enabled"])
            self.assertTrue(watch["ciphertext"])
            self.assertIsNone(watch["last_error"])

    async def test_unrelated_internal_forbidden_does_not_remove_credentials(self):
        from app.calendar_graph_watch import enqueue_due

        _, client = await self.setup_graph()
        await self.enable_watch()
        with db(write=True) as c:
            enqueue_due(c)
        job = claim("compute")
        with (
            patch("app.calendar_graph_watch.http_client", client),
            patch(
                "app.calendar_graph.prepare",
                AsyncMock(side_effect=HTTPException(403, "Internal restriction")),
            ),
            self.assertRaises(HTTPException),
        ):
            await dispatch(job)
        with db(read_only=True) as c:
            watch = c.execute(
                "SELECT * FROM calendar_graph_watch WHERE user_id=?", (self.user,)
            ).fetchone()
            self.assertTrue(watch["enabled"])
            self.assertTrue(watch["ciphertext"])
            self.assertIsNone(watch["last_error"])

    async def test_worker_tick_cleans_expired_oauth_in_bounded_batches(self):
        from app.watch import tick

        now = time.time()
        with db(write=True) as c:
            for _ in range(105):
                c.execute(
                    "INSERT INTO calendar_oauth_sessions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        str(uuid4()),
                        self.user,
                        self.calendar,
                        str(uuid4()),
                        "encrypted",
                        "review",
                        now - 10,
                        1,
                        0,
                        "2030-01-01",
                        "2030-01-02",
                        0,
                        None,
                        None,
                        None,
                    ),
                )
            c.execute(
                "INSERT INTO calendar_oauth_sessions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    str(uuid4()),
                    self.user,
                    self.calendar,
                    str(uuid4()),
                    "encrypted",
                    "review",
                    now + 100,
                    1,
                    0,
                    "2030-01-01",
                    "2030-01-02",
                    0,
                    None,
                    None,
                    None,
                ),
            )
        tick()
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM calendar_oauth_sessions WHERE expires_at<=?", (now,)
                ).fetchone()["n"],
                5,
            )
        tick()
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM calendar_oauth_sessions").fetchone()["n"], 1
            )

    async def test_planner_refuses_dates_outside_graph_snapshot(self):
        await self.setup_graph()
        with db(write=True) as c, self.assertRaises(HTTPException) as error:
            plan_period(c, self.user, date(2030, 2, 4), now=datetime.now(timezone.utc))
        self.assertEqual(error.exception.detail["code"], "CALENDAR_OUTSIDE_WINDOW")


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class CalendarPostgreSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.tearDownClass()

    def test_oauth_expiry_cleanup_on_postgres(self):
        from app.watch import purge_expired_oauth

        user, calendar, expired, current = (str(uuid4()) for _ in range(4))
        now = 1.0
        with db(write=True) as c:
            c.execute("SAVEPOINT oauth_cleanup_test")
            c.execute(
                "INSERT INTO calendar_sources VALUES(?,?,?,?,?,?,?)",
                (calendar, user, "Calendar", "UTC", 0, 1, now),
            )
            for ident, expires in ((expired, 0.0), (current, 100.0)):
                c.execute(
                    "INSERT INTO calendar_oauth_sessions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        ident,
                        user,
                        calendar,
                        str(uuid4()),
                        "encrypted",
                        "review",
                        expires,
                        0,
                        0,
                        "2030-01-01",
                        "2030-01-02",
                        0,
                        None,
                        None,
                        None,
                    ),
                )
            purge_expired_oauth(c, now)
            self.assertIsNone(
                c.execute("SELECT 1 FROM calendar_oauth_sessions WHERE id=?", (expired,)).fetchone()
            )
            self.assertIsNotNone(
                c.execute("SELECT 1 FROM calendar_oauth_sessions WHERE id=?", (current,)).fetchone()
            )
            c.execute("ROLLBACK TO SAVEPOINT oauth_cleanup_test")
            c.execute("RELEASE SAVEPOINT oauth_cleanup_test")

    def test_change_outbox_survives_backpressure_and_respects_queue_admission(self):
        from app.calendar_reminders import flush_changes, queue_change
        from app.calendar_sources import create_source
        from app.queueing import capacity_error

        user, bot = str(uuid4()), str(uuid4())
        now = time.time()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)", (user, hashlib.sha256(user.encode()).hexdigest())
            )
            c.execute("INSERT INTO sources VALUES(?,?,?,?)", (bot, user, "telegram", '["77"]'))
            c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (bot, user, '["77"]'))
            c.execute(
                "INSERT INTO calendar_notifications VALUES(?,?,?,?,?,?,?,?,?,?)",
                (user, 1, bot, "77", "UTC", None, None, 30, 1, 1),
            )
        calendar = create_source(user, "Calendar", "UTC")["id"]
        with db(write=True) as c:
            c.execute(
                "INSERT INTO calendar_graph_watch VALUES(?,?,?,?,?,?,?,?,?)",
                (user, calendar, 1, "encrypted", 1, now, 15, now, None),
            )
            version = c.execute(
                "SELECT version FROM calendar_sources WHERE user_id=? AND id=?", (user, calendar)
            ).fetchone()["version"]
            with patch("app.service.enqueue", side_effect=capacity_error("delivery")):
                queue_change(
                    c, user, calendar, version, 1, {"added": 1, "updated": 2, "removed": 0}
                )
            self.assertIsNotNone(
                c.execute(
                    "SELECT 1 FROM calendar_change_outbox WHERE user_id=?", (user,)
                ).fetchone()
            )
        with db(write=True) as c:
            c.execute("UPDATE calendar_change_outbox SET next_attempt=0 WHERE user_id=?", (user,))
            self.assertEqual(flush_changes(c, user=user, calendar_id=calendar), 1)
            self.assertEqual(flush_changes(c, user=user, calendar_id=calendar), 0)
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM jobs WHERE user_id=? AND dedupe_key LIKE ?",
                    (user, "calendar-change:%"),
                ).fetchone()["n"],
                1,
            )

    def test_graph_freshness_filters_reminders_on_postgres(self):
        from app.calendar_reminders import allowed
        from app.calendar_sources import create_source

        user, bot, event_id = (str(uuid4()) for _ in range(3))
        now = 2200000000.0  # Keep unrelated disposable-fixture events outside this window.
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)", (user, hashlib.sha256(user.encode()).hexdigest())
            )
            c.execute("INSERT INTO sources VALUES(?,?,?,?)", (bot, user, "telegram", '["77"]'))
            c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (bot, user, '["77"]'))
            c.execute(
                "INSERT INTO calendar_notifications VALUES(?,?,?,?,?,?,?,?,?,?)",
                (user, 1, bot, "77", "UTC", None, None, 30, 0, 1),
            )
        calendar_id = create_source(user, "Calendar", "UTC")["id"]
        with db(write=True) as c:
            c.execute(
                "INSERT INTO calendar_events VALUES(?,?,?,?,?,?,?)",
                (event_id, user, calendar_id, now + 600, now + 1800, "Event", "a" * 64),
            )
            c.execute(
                "INSERT INTO calendar_graph_watch VALUES(?,?,?,?,?,?,?,?,?)",
                (user, calendar_id, 1, "encrypted", 1, now, 15, now - 3601, None),
            )
            self.assertEqual(due(c, now), 0)
            c.execute(
                "UPDATE calendar_graph_watch SET last_success_at=? WHERE user_id=? AND source_id=?",
                (now, user, calendar_id),
            )
            self.assertEqual(due(c, now), 1)
            payload = json.loads(
                c.execute(
                    "SELECT payload FROM jobs WHERE user_id=? AND kind='reply'", (user,)
                ).fetchone()["payload"]
            )
            self.assertTrue(allowed(c, user, payload, now))
            c.execute(
                "UPDATE calendar_graph_watch SET last_success_at=? WHERE user_id=? AND source_id=?",
                (now - 3601, user, calendar_id),
            )
            self.assertFalse(allowed(c, user, payload, now))

    def test_backend_only_tables_and_account_isolation(self):
        from app.calendar_sources import create_source, source

        user, other = str(uuid4()), str(uuid4())
        ident = create_source(user, "Private calendar", "UTC")["id"]
        try:
            with db(read_only=True) as c:
                self.assertEqual(source(c, user, ident)["name"], "Private calendar")
                with self.assertRaises(HTTPException):
                    source(c, other, ident)
                rows = c.execute(
                    "SELECT c.relname,c.relrowsecurity,has_table_privilege('anon',c.oid,'SELECT') AS anon_read,has_table_privilege('authenticated',c.oid,'SELECT') AS auth_read FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relname IN ('calendar_sources','calendar_events','calendar_imports','calendar_graph_state','calendar_graph_watch','calendar_notifications','calendar_change_outbox')"
                ).fetchall()
                self.assertEqual(len(rows), 7)
                for row in rows:
                    self.assertTrue(row["relrowsecurity"], row["relname"])
                    self.assertFalse(row["anon_read"], row["relname"])
                    self.assertFalse(row["auth_read"], row["relname"])
        finally:
            with db(write=True) as c:
                c.execute("DELETE FROM calendar_sources WHERE user_id=?", (user,))
                c.execute("DELETE FROM user_state WHERE user_id=?", (user,))
