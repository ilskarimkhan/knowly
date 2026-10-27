"""Preset correction keeps review, owner and timezone boundaries."""

import json
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException

from app.agent import apply_proposal, proposal_view
from app.db import db, revision
from app.provenance import document_origin
from app.telegram_presets import entry, handle, recognizes
from tests import test_stage1_privacy as fixture


class TelegramPresets(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.Stage1Privacy.asyncSetUp
    asyncTearDown = fixture.Stage1Privacy.asyncTearDown
    make_document = fixture.Stage1Privacy.make_document

    def proposal(self):
        ident = str(uuid4())
        with db(write=True) as c:
            source = c.execute(
                "SELECT source_id FROM document_policy WHERE document_id=?", (self.document,)
            ).fetchone()["source_id"]
            envelope = {
                "document_id": self.document,
                "context_documents": [self.document],
                "context_origins": [document_origin(self.document)],
                "actions": [
                    {"tool": "create_task", "task": {"title": "Алгебра"}, "evidence": self.quote}
                ],
                "source_values": {"deadline": None, "duration_minutes": None},
                "corrections": {},
            }
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                (ident, self.user, revision(c, self.user), json.dumps(envelope), "pending"),
            )
        return ident, (source, "77")

    def controls(self, screen):
        return [
            button["callback_data"][2:] for row in screen[1]["inline_keyboard"] for button in row
        ]

    async def test_nullable_draft_select_values_then_explicit_apply(self):
        ident, binding = self.proposal()
        picker = handle(self.user, entry("m", 0, 0, ident), binding)
        controls = self.controls(picker)
        self.assertIn(f"m:0:{ident}", controls)
        handle(self.user, f"q:m:0:30:0:{ident}", binding)
        dates = handle(self.user, entry("d", 0, 1, ident), binding)
        self.assertIn("18:00", dates[0])
        save = next(action for action in self.controls(dates) if action.startswith("q:d:"))
        handle(self.user, save, binding)
        with db() as c:
            view = proposal_view(c, self.user, ident)
            self.assertEqual(view["actions"][0]["task"]["duration_minutes"], 30)
            self.assertEqual(view["issues"], [[]])
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM tasks WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )
            envelope = json.loads(
                c.execute("SELECT actions FROM proposals WHERE id=?", (ident,)).fetchone()[
                    "actions"
                ]
            )
            self.assertEqual(
                envelope["source_values"], {"deadline": None, "duration_minutes": None}
            )
            self.assertEqual(envelope["corrections"]["0"], ["deadline", "duration_minutes"])
        self.assertEqual(len(apply_proposal(self.user, ident)["task_ids"]), 1)

    async def test_stale_version_and_foreign_owner_fail(self):
        ident, binding = self.proposal()
        handle(self.user, f"q:m:0:15:0:{ident}", binding)
        with self.assertRaises(HTTPException) as stale:
            handle(self.user, f"q:m:0:60:0:{ident}", binding)
        self.assertEqual(stale.exception.status_code, 409)
        with self.assertRaises(HTTPException) as foreign:
            handle(self.other, entry("m", 0, 1, ident), binding)
        self.assertEqual(foreign.exception.status_code, 403)

    async def test_revoked_origin_and_binding_do_not_mutate(self):
        ident, binding = self.proposal()
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (self.document,)
            )
        with self.assertRaises(HTTPException) as revoked:
            handle(self.user, f"q:m:0:30:0:{ident}", binding)
        self.assertEqual(revoked.exception.status_code, 403)
        with db() as c:
            raw = json.loads(
                c.execute("SELECT actions FROM proposals WHERE id=?", (ident,)).fetchone()[
                    "actions"
                ]
            )
            self.assertIsNone(raw["actions"][0]["task"].get("duration_minutes"))

    async def test_timezone_change_rejects_displayed_date(self):
        ident, binding = self.proposal()
        screen = handle(self.user, entry("d", 0, 0, ident), binding)
        action = next(value for value in self.controls(screen) if value.startswith("q:d:"))
        with db(write=True) as c:
            c.execute("INSERT INTO schedules VALUES(?,?,?)", (self.user, "America/New_York", "[]"))
        with self.assertRaises(HTTPException) as changed:
            handle(self.user, action, binding)
        self.assertEqual(changed.exception.status_code, 409)

    async def test_date_buttons_contain_absolute_instant_and_fit_limit(self):
        ident, binding = self.proposal()
        screen = handle(self.user, entry("d", 0, 0, ident), binding)
        for action in self.controls(screen):
            self.assertLessEqual(len(("k:" + action).encode()), 64)
            if action.startswith("q:d:"):
                value = action.split(":")[3].split(".")[0]
                instant = datetime.fromtimestamp(int(value, 36) * 60, timezone.utc)
                self.assertEqual(instant.hour, 13)  # 18:00 Asia/Qyzylorda, UTC+5.

    async def test_dst_wall_failure_does_not_create_date_callback(self):
        ident, binding = self.proposal()
        with patch("app.telegram_presets.wall", side_effect=HTTPException(422, "DST boundary")):
            with self.assertRaises(HTTPException) as dst:
                handle(self.user, entry("d", 0, 0, ident), binding)
        self.assertEqual(dst.exception.status_code, 422)

    async def test_today_button_expires_after_midnight_without_changing_date(self):
        ident, binding = self.proposal()

        class Clock(datetime):
            current = datetime(2030, 1, 7, 10, tzinfo=timezone.utc)

            @classmethod
            def now(cls, tz=None):
                return cls.current.astimezone(tz) if tz else cls.current.replace(tzinfo=None)

        with patch("app.telegram_presets.datetime", Clock):
            screen = handle(self.user, entry("d", 0, 0, ident), binding)
            action = next(value for value in self.controls(screen) if value.startswith("q:d:"))
            Clock.current = datetime(2030, 1, 7, 20, tzinfo=timezone.utc)
            with self.assertRaises(HTTPException) as expired:
                handle(self.user, action, binding)
        self.assertEqual(expired.exception.status_code, 409)

    async def test_same_durable_job_does_not_correct_twice(self):
        ident, binding = self.proposal()
        job = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO jobs(id,user_id,kind,payload,status,available_at,dedupe_key) VALUES(?,?,?,?,?,?,?)",
                (job, self.user, "telegram_ui", "{}", "running", 0, job),
            )
        action = f"q:m:0:30:0:{ident}"
        handle(self.user, action, binding, job)
        handle(self.user, action, binding, job)
        with db() as c:
            self.assertEqual(proposal_view(c, self.user, ident)["version"], 1)

    def test_strict_callback_validation(self):
        ident = str(uuid4())
        self.assertTrue(recognizes(entry("m", 0, 0, ident)))
        for action in (
            f"q:m:0:90:0:{ident}",
            f"q:m:8:30:0:{ident}",
            f"q:d:0:today:0:{ident}",
            f"h:m:0:-1:{ident}",
            f"q:m:0:30:1000000:{ident}",
            "h:m:0:0:not-a-uuid",
        ):
            self.assertFalse(recognizes(action))


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class TelegramPresetsPostgreSQL(TelegramPresets):
    @classmethod
    def setUpClass(cls):
        from tests import test_postgres

        cls.postgres_url = os.environ["KNOWLY_TEST_POSTGRES"]
        test_postgres.PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests import test_postgres

        test_postgres.PostgreSQL.tearDownClass()
