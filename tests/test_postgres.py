"""Optional integration tests on a DISPOSABLE PostgreSQL with pgvector.
Never point these at a real Supabase project: they emulate auth/storage schemas.
"""

import asyncio
import os
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class PostgreSQL(unittest.TestCase):
    def test_youtube_metadata_consent_is_separate_and_revocable(self):
        from fastapi import HTTPException

        from app.db import db, revision
        from app.page_reader import check_page
        from app.web_search import SearchConsent, consent_locked
        from app.youtube_metadata import check_youtube

        user = str(uuid4())
        with patch.dict(os.environ, {"KNOWLY_MODE": "cloud", "KNOWLY_OFFLINE": "0"}):
            with db(write=True) as c:
                c.execute("SAVEPOINT youtube_consent_test")
                c.execute("INSERT INTO users VALUES(?,?)", (user, user))
                c.execute(
                    "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                    (user, "cloud", "adult", "KZ"),
                )
                revision(c, user)
                consent_locked(
                    c,
                    user,
                    SearchConsent(enabled=True, confirms_data_processing=True),
                    provider="youtube",
                    purpose="youtube_metadata",
                )
                stamp, _, _ = check_youtube(c, user)
                with self.assertRaises(HTTPException):
                    check_page(c, user)
                consent_locked(
                    c,
                    user,
                    SearchConsent(enabled=False, confirms_data_processing=False),
                    provider="youtube",
                    purpose="youtube_metadata",
                )
                with self.assertRaises(HTTPException):
                    check_youtube(c, user, expected=stamp)
                c.execute("ROLLBACK TO SAVEPOINT youtube_consent_test")
                c.execute("RELEASE SAVEPOINT youtube_consent_test")

    def test_page_read_consent_is_independent_and_revocable(self):
        from fastapi import HTTPException

        from app.db import db, revision
        from app.page_reader import check_page
        from app.web_search import SearchConsent, check, consent_locked

        user = str(uuid4())
        with patch.dict(os.environ, {"KNOWLY_MODE": "cloud", "KNOWLY_OFFLINE": "0"}):
            with db(write=True) as c:
                c.execute("SAVEPOINT page_consent_test")
                c.execute("INSERT INTO users VALUES(?,?)", (user, user))
                c.execute(
                    "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                    (user, "cloud", "adult", "KZ"),
                )
                revision(c, user)
                consent_locked(
                    c,
                    user,
                    SearchConsent(enabled=True, confirms_data_processing=True),
                    provider="web",
                    purpose="page_read",
                )
                stamp, _, _ = check_page(c, user)
                with self.assertRaises(HTTPException):
                    check(c, user)
                consent_locked(
                    c,
                    user,
                    SearchConsent(enabled=False, confirms_data_processing=False),
                    provider="web",
                    purpose="page_read",
                )
                with self.assertRaises(HTTPException):
                    check_page(c, user, expected=stamp)
                c.execute("ROLLBACK TO SAVEPOINT page_consent_test")
                c.execute("RELEASE SAVEPOINT page_consent_test")

    def test_web_search_consent_is_isolated_and_revocable(self):
        from fastapi import HTTPException

        from app.db import db, revision
        from app.web_search import SearchConsent, check, consent_locked

        user, other = str(uuid4()), str(uuid4())
        with patch.dict(os.environ, {"KNOWLY_MODE": "cloud", "KNOWLY_OFFLINE": "0"}):
            with db(write=True) as c:
                c.execute("SAVEPOINT web_consent_test")
                for ident in (user, other):
                    c.execute("INSERT INTO users VALUES(?,?)", (ident, ident))
                    c.execute(
                        "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                        (ident, "cloud", "adult", "KZ"),
                    )
                    revision(c, ident)
                consent_locked(c, user, SearchConsent(enabled=True, confirms_data_processing=True))
                stamp, _, _ = check(c, user)
                with self.assertRaises(HTTPException):
                    check(c, other)
                consent_locked(
                    c, user, SearchConsent(enabled=False, confirms_data_processing=False)
                )
                with self.assertRaises(HTTPException):
                    check(c, user, expected=stamp)
                c.execute("ROLLBACK TO SAVEPOINT web_consent_test")
                c.execute("RELEASE SAVEPOINT web_consent_test")

    def test_voice_queue_preserves_authorization_and_clears_file_handle(self):
        import json

        from cryptography.fernet import Fernet

        from app import worker
        from app.db import db
        from app.security import encrypt
        from app.telegram_voice import accept
        from tests import test_telegram_voice as voice_fixture

        user, source = str(uuid4()), str(uuid4())
        with patch.dict(os.environ, {"KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode()}):
            try:
                with db(write=True) as c:
                    c.execute("INSERT INTO users VALUES(?,?)", (user, user))
                    c.execute(
                        "INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", '["77"]')
                    )
                    c.execute(
                        "INSERT INTO source_options VALUES(?,?,?,?)", (source, user, '["77"]', 1)
                    )
                    c.execute(
                        "INSERT INTO source_secrets VALUES(?,?,?)",
                        (source, user, encrypt(json.dumps({"bot_token": "synthetic"}))),
                    )
                    c.execute(
                        "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                        (user, "cloud", "adult", "KZ"),
                    )
                    excluded = tuple(
                        row["user_id"]
                        for row in c.execute(
                            "SELECT DISTINCT user_id FROM jobs WHERE user_id<>?", (user,)
                        ).fetchall()
                    )
                event = {
                    "event_id": "901",
                    "external_id": "901",
                    "channel": "77",
                    "occurred_at": "2030-01-01T00:00:00+00:00",
                    "file_id": "synthetic_voice",
                    "caption": "",
                    "too_large": False,
                }
                accepted = accept({"id": source, "user_id": user}, event)
                self.assertEqual(accepted["status"], "accepted")
                job = worker.claim("work", excluded)
                self.assertEqual(job["id"], accepted["job_id"])

                async def run_voice():
                    with (
                        patch(
                            "app.connectors.download_attachment",
                            AsyncMock(return_value=voice_fixture.VOICE_OGG),
                        ),
                        patch(
                            "app.local_media.transcribe",
                            AsyncMock(return_value={"text": "Повторить физику"}),
                        ),
                    ):
                        return await worker.dispatch(job)

                result = asyncio.run(run_voice())
                self.assertEqual(result["status"], "transcribed")
                self.assertTrue(worker.complete(job, result))
                with db(read_only=True) as c:
                    self.assertEqual(
                        c.execute(
                            "SELECT text FROM messages WHERE id=?", (accepted["id"],)
                        ).fetchone()["text"],
                        "Повторить физику",
                    )
                    self.assertEqual(
                        c.execute("SELECT payload FROM jobs WHERE id=?", (job["id"],)).fetchone()[
                            "payload"
                        ],
                        "{}",
                    )
                    self.assertIsNotNone(
                        c.execute(
                            "SELECT id FROM jobs WHERE user_id=? AND kind='chat'", (user,)
                        ).fetchone()
                    )
            finally:
                with db(write=True) as c:
                    for table in (
                        "jobs",
                        "message_details",
                        "messages",
                        "source_options",
                        "source_secrets",
                        "sources",
                        "runtime_preferences",
                        "user_state",
                        "queue_turns",
                    ):
                        c.execute(f"DELETE FROM {table} WHERE user_id=?", (user,))
                    c.execute("DELETE FROM quota_counters WHERE subject=?", ("user:" + user,))
                    c.execute("DELETE FROM users WHERE id=?", (user,))

    def test_voice_reply_queue_isolated_on_postgres(self):
        import json

        from cryptography.fernet import Fernet

        from app import worker
        from app.db import db, revision
        from app.security import encrypt
        from app.service import enqueue
        from app.telegram_voice_settings import VoiceReplySettings, save_locked
        from tests import test_telegram_voice as voice_fixture

        user, source = str(uuid4()), str(uuid4())
        with patch.dict(os.environ, {"KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode()}):
            try:
                with db(write=True) as c:
                    c.execute("INSERT INTO users VALUES(?,?)", (user, user))
                    c.execute(
                        "INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", '["77"]')
                    )
                    c.execute(
                        "INSERT INTO source_options VALUES(?,?,?,?)", (source, user, '["77"]', 1)
                    )
                    c.execute(
                        "INSERT INTO source_secrets VALUES(?,?,?)",
                        (source, user, encrypt(json.dumps({"bot_token": "synthetic"}))),
                    )
                    c.execute(
                        "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                        (user, "cloud", "adult", "KZ"),
                    )
                    revision(c, user)
                    save_locked(
                        c, user, source, VoiceReplySettings(mode="always", expected_version=0)
                    )
                    parent_id = enqueue(
                        c,
                        user,
                        "reply",
                        {
                            "source_id": source,
                            "channel_id": "77",
                            "text": "Синтетический ответ",
                            "ai_response": True,
                            "context_origins": [],
                            "voice_request": {"is_voice": False, "asked": False},
                        },
                        "reply:voice-postgres",
                    )
                    excluded = tuple(
                        row["user_id"]
                        for row in c.execute(
                            "SELECT DISTINCT user_id FROM jobs WHERE user_id<>?", (user,)
                        ).fetchall()
                    )
                parent = worker.claim("fast", excluded)
                self.assertEqual(parent["id"], parent_id)

                async def send_text():
                    with patch(
                        "app.connectors.send_reply", AsyncMock(return_value={"status": "sent"})
                    ):
                        return await worker.dispatch(parent)

                self.assertTrue(worker.complete(parent, asyncio.run(send_text())))
                job = worker.claim("work", excluded)
                self.assertEqual(job["kind"], "voice_reply")
                self.assertNotIn("Синтетический ответ", job["payload"])

                async def fake_send(source, credentials, channel, audio, *, caption, before_send):
                    self.assertTrue(before_send())
                    return {"status": "sent"}

                async def send_voice():
                    with (
                        patch(
                            "app.local_media.speak_ogg",
                            AsyncMock(return_value=voice_fixture.VOICE_OGG),
                        ),
                        patch("app.connectors.send_telegram_voice", fake_send),
                    ):
                        return await worker.dispatch(job)

                self.assertEqual(asyncio.run(send_voice()), {"status": "sent"})
                self.assertTrue(worker.complete(job, {"status": "sent"}))
                with db(read_only=True) as c:
                    self.assertEqual(
                        c.execute("SELECT payload FROM jobs WHERE id=?", (job["id"],)).fetchone()[
                            "payload"
                        ],
                        "{}",
                    )
            finally:
                with db(write=True) as c:
                    for table in (
                        "jobs",
                        "telegram_voice_reply_settings",
                        "source_options",
                        "source_secrets",
                        "sources",
                        "runtime_preferences",
                        "changes",
                        "user_state",
                        "queue_turns",
                    ):
                        c.execute(f"DELETE FROM {table} WHERE user_id=?", (user,))
                    c.execute("DELETE FROM quota_counters WHERE subject=?", ("user:" + user,))
                    c.execute("DELETE FROM users WHERE id=?", (user,))

    def test_voice_reply_settings_are_backend_only_and_owner_scoped(self):
        import psycopg

        from app.db import db, revision
        from app.telegram_voice_settings import VoiceReplySettings, get, save_locked

        user, other, source = str(uuid4()), str(uuid4()), str(uuid4())
        with db(write=True) as c:
            c.execute("SAVEPOINT voice_settings_test")
            c.execute("INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", "[]"))
            self.assertTrue(
                c.execute(
                    "SELECT relrowsecurity FROM pg_class WHERE oid='public.telegram_voice_reply_settings'::regclass"
                ).fetchone()["relrowsecurity"]
            )
            for role in ("anon", "authenticated"):
                for permission in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                    self.assertFalse(
                        c.execute(
                            "SELECT has_table_privilege(?, 'public.telegram_voice_reply_settings', ?) AS allowed",
                            (role, permission),
                        ).fetchone()["allowed"]
                    )
            revision(c, user)
            self.assertEqual(get(c, user, source)["mode"], "text")
            saved = save_locked(
                c, user, source, VoiceReplySettings(mode="always", expected_version=0)
            )
            self.assertEqual(saved["version"], 1)
            c.execute("SAVEPOINT wrong_owner")
            with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                c.execute(
                    "INSERT INTO telegram_voice_reply_settings VALUES(?,?,?,?,?,?,?)",
                    (other, source, "always", "ru", "default", 175, 1),
                )
            c.execute("ROLLBACK TO SAVEPOINT wrong_owner")
            c.execute("RELEASE SAVEPOINT wrong_owner")
            c.execute("DELETE FROM sources WHERE user_id=? AND id=?", (user, source))
            self.assertIsNone(
                c.execute(
                    "SELECT user_id FROM telegram_voice_reply_settings WHERE user_id=?", (user,)
                ).fetchone()
            )
            c.execute("ROLLBACK TO SAVEPOINT voice_settings_test")
            c.execute("RELEASE SAVEPOINT voice_settings_test")

    def test_business_settings_are_backend_only_and_owner_scoped(self):
        import psycopg

        from app.db import db

        user, other, source = str(uuid4()), str(uuid4()), str(uuid4())
        with db(write=True) as c:
            c.execute("SAVEPOINT business_test")
            c.execute("INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", "[]"))
            self.assertTrue(
                c.execute(
                    "SELECT relrowsecurity FROM pg_class WHERE oid='public.telegram_business_bindings'::regclass"
                ).fetchone()["relrowsecurity"]
            )
            for role in ("anon", "authenticated"):
                for permission in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                    self.assertFalse(
                        c.execute(
                            "SELECT has_table_privilege(?, 'public.telegram_business_bindings', ?) AS allowed",
                            (role, permission),
                        ).fetchone()["allowed"]
                    )
            values = (user, source, "hash", "cipher", "rules", "77", "secret-hash", 1, 0, 0.0)
            c.execute("INSERT INTO telegram_business_bindings VALUES(?,?,?,?,?,?,?,?,?,?)", values)
            c.execute("DELETE FROM telegram_business_bindings WHERE user_id=?", (user,))
            c.execute("SAVEPOINT bad_owner")
            with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                c.execute(
                    "INSERT INTO telegram_business_bindings VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (other, *values[1:]),
                )
            c.execute("ROLLBACK TO SAVEPOINT bad_owner")
            c.execute("RELEASE SAVEPOINT bad_owner")
            c.execute("ROLLBACK TO SAVEPOINT business_test")
            c.execute("RELEASE SAVEPOINT business_test")

    def test_business_collection_consent_is_private_and_cascades(self):
        import psycopg

        from app.db import db

        user, other, source = str(uuid4()), str(uuid4()), str(uuid4())
        with db(write=True) as c:
            c.execute("SAVEPOINT business_consent_test")
            c.execute("INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", "[]"))
            c.execute(
                "INSERT INTO telegram_business_bindings VALUES(?,?,?,?,?,?,?,?,?,?)",
                (user, source, "h", "c", "r", "77", "s", 1, 0, 0.0),
            )
            self.assertTrue(
                c.execute(
                    "SELECT relrowsecurity FROM pg_class WHERE oid='public.telegram_business_collection_consent'::regclass"
                ).fetchone()["relrowsecurity"]
            )
            for role in ("anon", "authenticated"):
                for permission in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                    self.assertFalse(
                        c.execute(
                            "SELECT has_table_privilege(?, 'public.telegram_business_collection_consent', ?) AS allowed",
                            (role, permission),
                        ).fetchone()["allowed"]
                    )
            values = (user, source, 1, 1, 1, 1000.0, 2000.0, 24, 0)
            c.execute(
                "INSERT INTO telegram_business_collection_consent VALUES(?,?,?,?,?,?,?,?,?)", values
            )
            c.execute("SAVEPOINT wrong_owner")
            with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                c.execute(
                    "INSERT INTO telegram_business_collection_consent VALUES(?,?,?,?,?,?,?,?,?)",
                    (other, *values[1:]),
                )
            c.execute("ROLLBACK TO SAVEPOINT wrong_owner")
            c.execute("RELEASE SAVEPOINT wrong_owner")
            c.execute(
                "DELETE FROM telegram_business_bindings WHERE user_id=? AND source_id=?",
                (user, source),
            )
            self.assertIsNone(
                c.execute(
                    "SELECT user_id FROM telegram_business_collection_consent WHERE user_id=?",
                    (user,),
                ).fetchone()
            )
            c.execute("ROLLBACK TO SAVEPOINT business_consent_test")
            c.execute("RELEASE SAVEPOINT business_consent_test")

    def test_public_study_preview_respects_owner_and_revocation(self):
        import json

        from app.db import db
        from app.models import StudyPack, Task
        from app.provenance import add_origins, retire_origin
        from app.service import add_task
        from app.sync_study_preview import page

        user, other, resource = str(uuid4()), str(uuid4()), str(uuid4())
        try:
            with db(write=True) as c:
                task = add_task(
                    c,
                    user,
                    Task(title="Test", duration_minutes=30, deadline="2030-01-01T00:00:00Z"),
                )
                pack = StudyPack(
                    title="Synthetic",
                    summary="Summary",
                    slides=[{"title": "T", "bullets": ["B"]}],
                    drills=[
                        {
                            "id": "q",
                            "question": "Private question?",
                            "options": ["A", "B"],
                            "answer_index": 1,
                            "explanation": "Private explanation",
                        }
                    ],
                )
                c.execute(
                    "INSERT INTO resources VALUES(?,?,?,?)",
                    (resource, user, task, pack.model_dump_json()),
                )
                add_origins(
                    c, user, "resource", resource, [{"kind": "user", "id": task, "scope": "source"}]
                )
            value = page(user)
            self.assertTrue(value["items"][0]["allowed"])
            self.assertNotIn("answer_index", json.dumps(value))
            self.assertNotIn("Private explanation", json.dumps(value))
            self.assertEqual(page(other)["items"], [])
            with db(write=True) as c:
                retire_origin(c, user, "user", task)
            denied = page(user)["items"][0]
            self.assertFalse(denied["allowed"])
            self.assertNotIn("Private question?", json.dumps(denied))
        finally:
            with db(write=True) as c:
                c.execute("DELETE FROM origin_tombstones WHERE user_id=?", (user,))
                c.execute("DELETE FROM artifact_origins WHERE user_id=?", (user,))
                c.execute("DELETE FROM resources WHERE user_id=?", (user,))
                c.execute("DELETE FROM task_details WHERE user_id=?", (user,))
                c.execute("DELETE FROM tasks WHERE user_id=?", (user,))
                c.execute("DELETE FROM sync_entities WHERE user_id=?", (user,))
                c.execute("DELETE FROM changes WHERE user_id=?", (user,))
                c.execute("DELETE FROM user_state WHERE user_id IN (?,?)", (user, other))

    def test_sync_pull_excludes_stored_study_material_payloads(self):
        import json

        from app.api_sync import _pull
        from app.db import db
        from app.sync import PROTOCOL

        user, task, resource = (str(uuid4()) for _ in range(3))
        secret = "synthetic private question and answer"
        try:
            with db(write=True) as c:
                c.execute(
                    "INSERT INTO sync_entities VALUES(?,?,?,?,?,?,?)",
                    (
                        user,
                        "resource",
                        task,
                        1,
                        1,
                        json.dumps({"id": resource, "content": secret}),
                        0,
                    ),
                )
                c.execute(
                    "INSERT INTO sync_entities VALUES(?,?,?,?,?,?,?)",
                    (user, "task", task, 1, 2, "{}", 0),
                )
            result = _pull(user, 0, str(PROTOCOL))
            self.assertNotIn(secret, json.dumps(result))
            self.assertEqual([item["entity_type"] for item in result["items"]], ["task"])
        finally:
            with db(write=True) as c:
                c.execute("DELETE FROM sync_entities WHERE user_id=?", (user,))
                c.execute("DELETE FROM user_state WHERE user_id=?", (user,))

    def test_reminder_scan_concurrent_workers_resume_without_duplicate_jobs(self):
        import json
        from concurrent.futures import ThreadPoolExecutor

        from app.db import db
        from app.learning_linked import LINKED_PROMPT, UNAVAILABLE
        from app.learning_reminders import allowed, schedule_due

        user, source, subject, topic = (str(uuid4()) for _ in range(4))
        ids = [str(uuid4()) for _ in range(61)]
        try:
            with db(write=True) as c:
                c.execute(
                    "INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", '["77"]')
                )
                c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (source, user, '["77"]'))
                c.execute(
                    "INSERT INTO learning_subjects VALUES(?,?,?,?,1,?)",
                    (subject, user, "Test", "test", 1),
                )
                c.execute(
                    "INSERT INTO learning_topics VALUES(?,?,?,?,?,1,?)",
                    (topic, user, subject, "Topic", "topic", 1),
                )
                for number, ident in enumerate(ids):
                    c.execute(
                        "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
                        (
                            ident,
                            user,
                            topic,
                            "mistake",
                            LINKED_PROMPT if number < 60 else "Available",
                            UNAVAILABLE,
                            "",
                            1,
                            100 + number,
                        ),
                    )
                c.execute(
                    "INSERT INTO learning_reminders VALUES(?,1,?,?,?,?,?,?,?,?)",
                    (user, source, "77", "UTC", "00:00", None, None, 1, 0),
                )

            def tick(_):
                with db(write=True) as c:
                    return schedule_due(c, 1000)

            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertEqual(list(pool.map(tick, range(2))), [0, 0])
            with db(write=True) as c:
                cursor = c.execute(
                    "SELECT * FROM learning_reminder_scans WHERE user_id=?", (user,)
                ).fetchone()
                self.assertEqual(cursor["after_id"], ids[49])
                self.assertEqual(schedule_due(c, 1005), 1)
                job = c.execute(
                    "SELECT payload FROM jobs WHERE user_id=? AND dedupe_key=?",
                    (user, "learning-reminder:1970-01-01"),
                ).fetchone()
                payload = json.loads(job["payload"])
                self.assertEqual(payload["learning_reminder_card"]["id"], ids[-1])
                self.assertTrue(allowed(c, user, payload, 1005))
                c.execute(
                    "UPDATE learning_cards SET archived=1,version=version+1 WHERE id=?", (ids[-1],)
                )
                self.assertFalse(allowed(c, user, payload, 1005))
        finally:
            with db(write=True) as c:
                c.execute("DELETE FROM jobs WHERE user_id=?", (user,))
                c.execute("DELETE FROM learning_reminder_scans WHERE user_id=?", (user,))
                c.execute("DELETE FROM learning_reminders WHERE user_id=?", (user,))
                c.execute("DELETE FROM learning_subjects WHERE user_id=?", (user,))
                c.execute("DELETE FROM quota_counters WHERE subject=?", ("user:" + user,))
                c.execute("DELETE FROM source_options WHERE user_id=?", (user,))
                c.execute("DELETE FROM sources WHERE user_id=?", (user,))
                c.execute("DELETE FROM user_state WHERE user_id=?", (user,))

    def test_review_queue_scans_past_blocked_cards_and_cursor_table_is_private(self):
        import time

        from app.db import db
        from app.learning_linked import LINKED_PROMPT, UNAVAILABLE, scan_due

        user, subject, topic = (str(uuid4()) for _ in range(3))
        now = time.time()
        ids = [str(uuid4()) for _ in range(61)]
        with db(write=True) as c:
            c.execute("SAVEPOINT review_queue_test")
            c.execute(
                "INSERT INTO learning_subjects VALUES(?,?,?,?,1,?)",
                (subject, user, "Test", "test", now),
            )
            c.execute(
                "INSERT INTO learning_topics VALUES(?,?,?,?,?,1,?)",
                (topic, user, subject, "Topic", "topic", now),
            )
            for number, ident in enumerate(ids):
                c.execute(
                    "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
                    (
                        ident,
                        user,
                        topic,
                        "mistake",
                        LINKED_PROMPT if number < 60 else "Available",
                        UNAVAILABLE,
                        "",
                        now,
                        now - 500 + number,
                    ),
                )
            first = scan_due(c, user, now)
            self.assertEqual(first["after"]["id"], ids[49])
            c.execute(
                "INSERT INTO learning_reminder_scans VALUES(?,?,?,?,?,?)",
                (user, 1, "2030-01-01", now, first["after"]["due_at"], first["after"]["id"]),
            )
            saved = c.execute(
                "SELECT * FROM learning_reminder_scans WHERE user_id=?", (user,)
            ).fetchone()
            second = scan_due(c, user, now, (saved["after_due"], saved["after_id"]))
            self.assertEqual(second["card"]["id"], ids[-1])
            self.assertTrue(
                c.execute(
                    "SELECT relrowsecurity FROM pg_class WHERE oid='public.learning_reminder_scans'::regclass"
                ).fetchone()["relrowsecurity"]
            )
            for role in ("anon", "authenticated"):
                self.assertFalse(
                    c.execute(
                        "SELECT has_table_privilege(?, 'public.learning_reminder_scans', 'SELECT') AS allowed",
                        (role,),
                    ).fetchone()["allowed"]
                )
            c.execute("ROLLBACK TO SAVEPOINT review_queue_test")
            c.execute("RELEASE SAVEPOINT review_queue_test")

    def test_linked_study_cards_scenarios_on_postgresql(self):
        from tests.test_learning_linked import LinkedStudyCardsPostgreSQL

        # Reuse the disposable database already initialized by this suite.
        LinkedStudyCardsPostgreSQL.postgres_url = os.environ["KNOWLY_TEST_POSTGRES"]
        cases = (
            "test_creation_is_explicit_idempotent_and_keeps_no_source_copy",
            "test_revocation_hides_card_blocks_rating_and_queued_screen",
            "test_retired_or_missing_source_never_falls_back_to_stored_text",
            "test_failed_create_rolls_back_taxonomy_and_card",
            "test_concurrent_retries_create_only_one_card",
            "test_queue_checks_a_revoked_shared_resource_only_once_per_page",
            "test_queue_rechecks_permissions_after_cached_selection",
            "test_queue_skips_many_denied_sources_and_resumes_with_live_permission",
            "test_denial_prefilter_is_owner_scoped_and_does_not_grant_access",
        )
        for name in cases:
            with self.subTest(case=name):
                result = unittest.TestResult()
                LinkedStudyCardsPostgreSQL(name).run(result)
                self.assertFalse(result.skipped, result.skipped)
                self.assertTrue(result.wasSuccessful(), result.failures + result.errors)

    def test_linked_learning_card_table_is_backend_only(self):
        from app.db import db

        with db(read_only=True) as c:
            self.assertTrue(
                c.execute(
                    "SELECT relrowsecurity FROM pg_class WHERE oid='public.learning_linked_cards'::regclass"
                ).fetchone()["relrowsecurity"]
            )
            for role in ("anon", "authenticated"):
                for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                    self.assertFalse(
                        c.execute(
                            "SELECT has_table_privilege(?, 'public.learning_linked_cards', ?) AS allowed",
                            (role, privilege),
                        ).fetchone()["allowed"]
                    )

    def test_study_review_selects_latest_answer_for_owner(self):
        from types import SimpleNamespace

        from app.db import db
        from app.study_station import review_question_ids

        user, other, task, resource = (str(uuid4()) for _ in range(4))
        with db(write=True) as c:
            c.execute("SAVEPOINT review_test")
            c.execute(
                "INSERT INTO tasks VALUES(?,?,NULL,?,?,?)",
                (task, user, "Synthetic", 30, "2031-01-01T10:00:00Z"),
            )
            c.execute("INSERT INTO resources VALUES(?,?,?,?)", (resource, user, task, "{}"))
            for question, correct, date in (
                ("q1", 0, "2030-01-01T10:00:00Z"),
                ("q1", 1, "2030-01-01T10:01:00Z"),
                ("q2", 0, "2030-01-01T10:02:00Z"),
            ):
                ident = str(uuid4())
                c.execute(
                    "INSERT INTO attempts VALUES(?,?,?,?,?,?,?)",
                    (ident, user, resource, question, ident, correct, date),
                )
            pack = SimpleNamespace(drills=[SimpleNamespace(id="q1"), SimpleNamespace(id="q2")])
            station = {"resource_id": resource, "pack": pack}
            self.assertEqual(review_question_ids(c, user, station), ["q2"])
            self.assertEqual(review_question_ids(c, other, station), [])
            c.execute("ROLLBACK TO SAVEPOINT review_test")
            c.execute("RELEASE SAVEPOINT review_test")

    def test_storage_observation_reads_disposable_postgresql_metadata(self):
        from datetime import datetime, timezone

        from app.db import db
        from app.documents import activate_original, object_path
        from app.service import enqueue
        from app.storage_audit import audit
        from app.storage_audit_paged import audit_paged

        user, other, document, generation, pending_doc, pending_gen, old_doc, old_gen = (
            str(uuid4()) for _ in range(8)
        )
        with db(write=True) as c:
            c.execute("SAVEPOINT storage_audit_test")
            c.execute("ALTER TABLE storage.objects ADD COLUMN IF NOT EXISTS created_at timestamptz")
            c.execute("ALTER TABLE storage.objects ADD COLUMN IF NOT EXISTS updated_at timestamptz")
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (document, user, "private", "txt", "{}", "private"),
            )
            activate_original(c, user, document, "txt", generation)
            enqueue(
                c,
                user,
                "delete_original",
                {"document_id": pending_doc, "kind": "txt", "generation": pending_gen},
                "pending-test",
            )
            for owner, doc, gen in (
                (user, document, generation),
                (user, pending_doc, pending_gen),
                (user, old_doc, old_gen),
                (other, str(uuid4()), str(uuid4())),
            ):
                created = datetime(2020, 1, 1, tzinfo=timezone.utc)
                c.execute(
                    "INSERT INTO storage.objects(id,bucket_id,name,created_at,updated_at) VALUES(?,?,?,?,?)",
                    (
                        str(uuid4()),
                        "knowly-private",
                        object_path(owner, doc, "txt", gen),
                        created,
                        created,
                    ),
                )
            c.read_only = True
            try:
                result = audit(c, user, "supabase", now=2000000000)
                paged, fingerprints = audit_paged(
                    c, user, "supabase", page_size=1, now=2000000000, key=b"s" * 32
                )
            finally:
                c.read_only = False
            self.assertEqual(result["storage_objects_seen"], 3)
            self.assertEqual(result["counts"]["active"], 1)
            self.assertEqual(result["counts"]["pending_cleanup"], 1)
            self.assertEqual(result["counts"]["potential_unreferenced"], 1)
            self.assertNotIn(user, str(result))
            self.assertTrue(paged["complete_within_limits"])
            self.assertEqual(paged["pages_read"], 4)
            self.assertEqual(paged["counts"]["active"], 1)
            self.assertEqual(paged["counts"]["pending_cleanup"], 1)
            self.assertEqual(paged["counts"]["potential_unreferenced"], 1)
            self.assertEqual(len(fingerprints), 1)
            c.execute("ROLLBACK TO SAVEPOINT storage_audit_test")
            c.execute("RELEASE SAVEPOINT storage_audit_test")

    def test_staged_cleanup_scenarios_on_postgresql(self):
        from tests.test_staged_cleanup import StagedCleanupPostgreSQL

        cases = (
            "test_crash_after_upload_is_recovered_by_worker",
            "test_activation_and_cleanup_claim_cannot_both_win",
            "test_claimed_cleanup_prevents_late_activation",
            "test_failed_cleanup_resumes_after_exhaustion_and_capacity",
            "test_expired_last_lease_is_requeued_and_cleanup_retried",
            "test_retry_does_not_revive_other_jobs_or_erased_accounts",
            "test_periodic_worker_requeues_exhausted_cleanup",
            "test_rolled_back_activation_keeps_cleanup_pending",
        )
        for name in cases:
            with self.subTest(case=name):
                result = unittest.TestResult()
                StagedCleanupPostgreSQL(name).run(result)
                self.assertFalse(result.skipped, result.skipped)
                self.assertTrue(result.wasSuccessful(), result.failures + result.errors)

    def test_attachment_race_scenarios_on_postgresql(self):
        # Reuse the same race scenarios as SQLite inside this already-migrated
        # disposable database fixture; TestCase.run leaves this fixture intact.
        from tests.test_attachment_races import AttachmentRacesPostgreSQL

        cases = (
            "test_late_retry_never_overwrites_or_deletes_winning_original",
            "test_delayed_retry_cannot_recreate_deleted_document",
            "test_revoking_binding_during_staging_discards_and_cleans_original",
            "test_cancelled_attempt_cleans_only_its_staged_generation",
            "test_failed_immediate_cleanup_is_retried_durably",
        )
        for name in cases:
            with self.subTest(case=name):
                result = unittest.TestResult()
                AttachmentRacesPostgreSQL(name).run(result)
                self.assertFalse(result.skipped, result.skipped)
                self.assertTrue(result.wasSuccessful(), result.failures + result.errors)

    def test_sync_seed_batches_on_postgresql(self):
        from app.db import db
        from app.sync import seed

        user = str(uuid4())
        with db(write=True) as c:
            c.execute("SAVEPOINT sync_seed_test")
            for _ in range(105):
                ident = str(uuid4())
                c.execute(
                    "INSERT INTO tasks VALUES(?,?,NULL,?,?,?)",
                    (ident, user, "Synthetic task", 30, "2030-01-01T10:00:00Z"),
                )
                c.execute(
                    "INSERT INTO task_details VALUES(?,?,?,?,?,?,?)",
                    (ident, user, "scheduled", "", 0, 1, None),
                )
            seed(c, user)
            before = c.execute(
                "SELECT count(*) AS n, max(seq) AS seq FROM sync_entities WHERE user_id=?", (user,)
            ).fetchone()
            seed(c, user)
            after = c.execute(
                "SELECT count(*) AS n, max(seq) AS seq FROM sync_entities WHERE user_id=?", (user,)
            ).fetchone()
            self.assertEqual(before["n"], 105)
            self.assertEqual(dict(before), dict(after))
            c.execute("ROLLBACK TO SAVEPOINT sync_seed_test")
            c.execute("RELEASE SAVEPOINT sync_seed_test")

    def test_erasure_blocks_owner_reads_and_storage_but_not_other_accounts(self):
        from app.db import db

        first, other, first_task, other_task = (str(uuid4()) for _ in range(4))
        first_object, other_object, unrelated_object = (str(uuid4()) for _ in range(3))
        with db(write=True) as c:
            c.execute(
                "INSERT INTO tasks VALUES(?,?,NULL,?,?,?)",
                (first_task, first, "A", 30, "2030-01-10T12:00:00Z"),
            )
            c.execute(
                "INSERT INTO tasks VALUES(?,?,NULL,?,?,?)",
                (other_task, other, "B", 30, "2030-01-10T12:00:00Z"),
            )
            c.execute(
                "INSERT INTO storage.objects VALUES(?,?,?)",
                (first_object, "knowly-private", first + "/document/file.txt"),
            )
            c.execute(
                "INSERT INTO storage.objects VALUES(?,?,?)",
                (other_object, "knowly-private", other + "/document/file.txt"),
            )
            c.execute(
                "INSERT INTO storage.objects VALUES(?,?,?)",
                (unrelated_object, "unrelated-test-bucket", first + "/file.txt"),
            )
            c.execute(
                "CREATE POLICY test_unrelated_bucket ON storage.objects FOR SELECT TO authenticated "
                "USING (bucket_id='unrelated-test-bucket')"
            )
            # The managed Storage service normally grants this; the disposable
            # fixture provides a deliberately minimal Storage schema instead.
            c.execute("GRANT SELECT ON storage.objects TO authenticated")
            self.assertFalse(
                c.execute(
                    "SELECT has_function_privilege('anon','knowly_private.account_active()','EXECUTE') AS allowed"
                ).fetchone()["allowed"]
            )
            self.assertFalse(
                c.execute(
                    "SELECT has_table_privilege('authenticated','public.account_erasure','SELECT') AS allowed"
                ).fetchone()["allowed"]
            )

        def visible(user):
            with db() as c:
                c.execute("SET LOCAL ROLE authenticated")
                c.execute("SELECT set_config('request.jwt.claim.sub',?,true)", (user,))
                return (
                    [
                        row["id"]
                        for row in c.execute(
                            "SELECT id FROM tasks WHERE id IN (?,?) ORDER BY id",
                            (first_task, other_task),
                        ).fetchall()
                    ],
                    [
                        row["id"]
                        for row in c.execute(
                            "SELECT id FROM storage.objects WHERE id IN (?,?) ORDER BY id",
                            (first_object, other_object),
                        ).fetchall()
                    ],
                )

        try:
            self.assertEqual(visible(first), ([first_task], [first_object]))
            self.assertEqual(visible(other), ([other_task], [other_object]))
            with db(write=True) as c:
                c.execute(
                    "INSERT INTO account_erasure VALUES(?,?,?,NULL)",
                    (first, "pending", "2030-01-01"),
                )
            self.assertEqual(visible(first), ([], []))
            self.assertEqual(visible(other), ([other_task], [other_object]))
            with db() as c:
                c.execute("SET LOCAL ROLE authenticated")
                c.execute("SELECT set_config('request.jwt.claim.sub',?,true)", (first,))
                self.assertIsNotNone(
                    c.execute(
                        "SELECT id FROM storage.objects WHERE id=?", (unrelated_object,)
                    ).fetchone()
                )
            with db(write=True) as c:
                c.execute("UPDATE account_erasure SET status='completed' WHERE user_id=?", (first,))
            self.assertEqual(visible(first), ([], []))
        finally:
            with db(write=True) as c:
                c.execute("DELETE FROM account_erasure WHERE user_id=?", (first,))
                c.execute("DELETE FROM tasks WHERE id IN (?,?)", (first_task, other_task))
                c.execute(
                    "DELETE FROM storage.objects WHERE id IN (?,?,?)",
                    (first_object, other_object, unrelated_object),
                )
                c.execute("DROP POLICY test_unrelated_bucket ON storage.objects")

    def test_erasure_schema_guard_checks_real_postgresql(self):
        import psycopg

        from app.db import db
        from app.schema_guard import check_erasure_schema

        # This test suite is restricted to a disposable database. Roll back the
        # DDL so that other integration tests retain the complete schema.
        with db(write=True) as c:
            check_erasure_schema(c)
            c.execute("SAVEPOINT guard_test")
            c.execute("DROP TABLE calendar_oauth_sessions")
            with self.assertRaises(psycopg.errors.UndefinedTable):
                check_erasure_schema(c)
            c.execute("ROLLBACK TO SAVEPOINT guard_test")
            check_erasure_schema(c)
            c.execute("RELEASE SAVEPOINT guard_test")

    def test_semantic_search_excludes_zero_vectors(self):
        from app.db import db
        from app.knowledge import retrieve

        user, document, zero_chunk, valid_chunk = (str(uuid4()) for _ in range(4))
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (document, user, "test.txt", "txt", "{}", "text"),
            )
            c.execute(
                "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,1)",
                (user, document),
            )
            for chunk, vector in ((zero_chunk, "[0,0]"), (valid_chunk, "[1,0]")):
                c.execute(
                    "INSERT INTO chunks VALUES(?,?,?,?,?)", (chunk, user, document, 0, "text")
                )
                c.execute(
                    "INSERT INTO knowledge_vectors VALUES(?,?,?,?,?::vector)",
                    (str(uuid4()), user, chunk, "model", vector),
                )
        with patch("app.knowledge.embedding_profile", return_value=("ollama", "model")):
            with patch("app.knowledge.embed", AsyncMock(return_value=[0, 0])):
                zero_result = asyncio.run(retrieve(user, "question"))
            with patch("app.knowledge.embed", AsyncMock(return_value=[1, 0])):
                result = asyncio.run(retrieve(user, "question"))
        self.assertTrue(zero_result["query_vector_unusable"])
        self.assertEqual(zero_result["items"], [])
        self.assertEqual([item["id"] for item in result["items"]], [valid_chunk])
        config = {
            "KNOWLY_SEMANTIC_MIN_SIMILARITY": "0.5",
            "KNOWLY_SEMANTIC_THRESHOLD_MODEL": "model",
        }
        with (
            patch.dict(os.environ, config),
            patch("app.knowledge.embedding_profile", return_value=("ollama", "model")),
            patch("app.knowledge.embed", AsyncMock(return_value=[0, 1])),
        ):
            result = asyncio.run(retrieve(user, "question"))
        self.assertEqual(result["items"], [])
        self.assertEqual(result["method"], "pgvector")
        with (
            patch.dict(os.environ, config),
            patch("app.knowledge.embedding_profile", return_value=("ollama", "model")),
            patch("app.knowledge.embed", AsyncMock(return_value=[1, 0])),
        ):
            result = asyncio.run(retrieve(user, "question"))
        self.assertEqual([item["id"] for item in result["items"]], [valid_chunk])

    def test_semantic_search_filters_denied_before_candidate_limit(self):
        from app.db import db
        from app.knowledge import retrieve

        user, allowed, denied, chunk = (str(uuid4()) for _ in range(4))
        prefix = str(uuid4())
        with db(write=True) as c:
            for document, permitted in ((allowed, 1), (denied, 0)):
                c.execute(
                    "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                    (document, user, "test.txt", "txt", "{}", "text"),
                )
                c.execute(
                    "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,?)",
                    (user, document, permitted),
                )
            c.execute(
                "INSERT INTO chunks VALUES(?,?,?,?,?)", (chunk, user, allowed, 0, "authorized")
            )
            c.execute(
                "INSERT INTO knowledge_vectors VALUES(?,?,?,?,?::vector)",
                (str(uuid4()), user, chunk, "model", "[0,1]"),
            )
            c.execute(
                "INSERT INTO chunks SELECT ? || g::text,?,?,g,'secret' FROM generate_series(1,2001) g",
                (prefix, user, denied),
            )
            c.execute(
                "INSERT INTO knowledge_vectors SELECT ? || g::text,?,? || g::text,'model','[1,0]'::vector FROM generate_series(1,2001) g",
                (prefix + "v", user, prefix),
            )
        with (
            patch("app.knowledge.embedding_profile", return_value=("ollama", "model")),
            patch("app.knowledge.embed", AsyncMock(return_value=[1, 0])),
        ):
            result = asyncio.run(retrieve(user, "question", limit=1))
        self.assertEqual([item["id"] for item in result["items"]], [chunk])
        self.assertFalse(result["scan_truncated"])

    @classmethod
    def setUpClass(cls):
        import psycopg

        cls.env = patch.dict(
            os.environ,
            {
                "DATABASE_URL": os.environ["KNOWLY_TEST_POSTGRES"],
                "KNOWLY_NODE_ROLE": "server",
                "KNOWLY_MODE": "cloud",
            },
        )
        cls.env.start()
        with psycopg.connect(os.environ["DATABASE_URL"]) as c:
            c.execute("""
DO $$ BEGIN CREATE ROLE anon; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN CREATE ROLE authenticated; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
CREATE SCHEMA IF NOT EXISTS auth;
CREATE SCHEMA IF NOT EXISTS storage;
CREATE OR REPLACE FUNCTION auth.uid() RETURNS uuid LANGUAGE sql STABLE AS $$ SELECT nullif(current_setting('request.jwt.claim.sub',true),'')::uuid $$;
GRANT USAGE ON SCHEMA auth,storage TO authenticated;
CREATE TABLE IF NOT EXISTS storage.buckets(id text PRIMARY KEY,name text,public boolean,file_size_limit bigint);
CREATE TABLE IF NOT EXISTS storage.objects(id text PRIMARY KEY,bucket_id text,name text);
CREATE OR REPLACE FUNCTION storage.foldername(name text) RETURNS text[] LANGUAGE sql AS $$ SELECT string_to_array(name,'/') $$;
ALTER TABLE storage.objects ENABLE ROW LEVEL SECURITY;
ALTER TABLE storage.buckets ADD COLUMN IF NOT EXISTS allowed_mime_types text[];
""")
        from app.db import db
        from app.offline_schema import SCHEMA

        with db() as c:
            c.executescript(SCHEMA)
            c.execute("CREATE TABLE IF NOT EXISTS test_migrated(name text PRIMARY KEY)")
            if not c.execute("SELECT 1 FROM test_migrated WHERE name='v02'").fetchone():
                c.executescript(Path("supabase/migrations/202610230001_knowly.sql").read_text())
                c.execute("INSERT INTO test_migrated VALUES('v02')")
            if not c.execute("SELECT 1 FROM test_migrated WHERE name='v03'").fetchone():
                c.executescript(
                    Path("supabase/migrations/202610230002_offline_sync.sql").read_text()
                )
                c.execute("INSERT INTO test_migrated VALUES('v03')")
            for file in sorted(Path("supabase/migrations").glob("*.sql")):
                if file.name in ("202610230001_knowly.sql", "202610230002_offline_sync.sql"):
                    continue
                if not c.execute(
                    "SELECT 1 FROM test_migrated WHERE name=?", (file.name,)
                ).fetchone():
                    c.executescript(file.read_text())
                    c.execute("INSERT INTO test_migrated VALUES(?)", (file.name,))
            # This disposable fixture applies the real files above, but tracks
            # them separately for repeatable tests. The server startup guard
            # reads the production ledger, so populate it only after success.
            for file in sorted(Path("supabase/migrations").glob("*.sql")):
                c.execute(
                    "INSERT INTO knowly_migrations VALUES(?) ON CONFLICT(name) DO NOTHING",
                    (file.name,),
                )

    @classmethod
    def tearDownClass(cls):
        from app.db_pool import close_pools

        close_pools()
        cls.env.stop()

    def test_mini_calendar_and_source_controls_postgresql(self):
        import json
        import time

        from cryptography.fernet import Fernet

        from app.calendar_sources import create_source
        from app.db import db
        from app.miniapp import (
            MiniCalendarReminder,
            MiniCalendarToggle,
            MiniSourceChannels,
            MiniSourceToggle,
            MiniWatchDisable,
            RequestData,
            calendar_reminders,
            calendar_toggle,
            calendar_watch_disable,
            calendars,
            settings,
            source_channels,
            source_toggle,
        )
        from app.security import encrypt
        from tests.test_miniapp import signed

        user, source = str(uuid4()), str(uuid4())
        with patch.dict(os.environ, {"KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode()}):
            with db(write=True) as c:
                c.execute(
                    "INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", '["77"]')
                )
                c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (source, user, '["77"]'))
                c.execute(
                    "INSERT INTO source_secrets VALUES(?,?,?)",
                    (source, user, encrypt('{"bot_token":"123:synthetic"}')),
                )
            calendar = create_source(user, "Test", "Asia/Qyzylorda")
            with db(write=True) as c:
                c.execute(
                    "INSERT INTO calendar_graph_watch VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        user,
                        calendar["id"],
                        1,
                        encrypt("synthetic"),
                        1,
                        time.time(),
                        15,
                        time.time(),
                        None,
                    ),
                )

            async def exercise():
                token = signed("123:synthetic")
                value = json.loads((await calendars(source, RequestData(init_data=token))).body)
                self.assertEqual(value["items"][0]["watch_enabled"], 1)
                await calendar_watch_disable(
                    source,
                    MiniWatchDisable(
                        init_data=token, calendar_id=calendar["id"], expected_version=1
                    ),
                )
                await calendar_toggle(
                    source,
                    MiniCalendarToggle(
                        init_data=token,
                        calendar_id=calendar["id"],
                        expected_version=0,
                        enabled=False,
                    ),
                )
                result = json.loads(
                    (
                        await calendar_reminders(
                            source,
                            MiniCalendarReminder(init_data=token, enabled=True, expected_version=0),
                        )
                    ).body
                )
                self.assertTrue(result["enabled"])
                profile = json.loads((await settings(source, RequestData(init_data=token))).body)
                changed_source = json.loads(
                    (
                        await source_channels(
                            source,
                            MiniSourceChannels(
                                init_data=token,
                                target_source_id=source,
                                expected_revision=profile["revision"],
                                channels=["77", "group"],
                            ),
                        )
                    ).body
                )
                disabled = json.loads(
                    (
                        await source_toggle(
                            source,
                            MiniSourceToggle(
                                init_data=token,
                                target_source_id=source,
                                expected_revision=changed_source["revision"],
                                enabled=False,
                            ),
                        )
                    ).body
                )
                self.assertFalse(disabled["enabled"])

            asyncio.run(exercise())
            with db(read_only=True) as c:
                self.assertEqual(
                    c.execute(
                        "SELECT ciphertext FROM calendar_graph_watch WHERE user_id=? AND source_id=?",
                        (user, calendar["id"]),
                    ).fetchone()["ciphertext"],
                    "",
                )

    def test_mini_message_drafts_are_private_and_require_confirmation(self):
        import json

        from cryptography.fernet import Fernet

        from app.db import db
        from app.miniapp import (
            MiniMessageConfirm,
            MiniMessageCreate,
            RequestData,
            confirm_mini_message,
            create_mini_message,
            message_drafts,
            proposals,
        )
        from app.security import encrypt
        from tests.test_miniapp import signed

        user, source = str(uuid4()), str(uuid4())
        with patch.dict(os.environ, {"KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode()}):
            with db(write=True) as c:
                c.execute(
                    "INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", '["77"]')
                )
                c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (source, user, '["77"]'))
                c.execute(
                    "INSERT INTO source_secrets VALUES(?,?,?)",
                    (source, user, encrypt('{"bot_token":"123:synthetic"}')),
                )

            async def exercise():
                token = signed("123:synthetic")
                created = await create_mini_message(
                    source,
                    MiniMessageCreate(
                        init_data=token,
                        channel_id="77",
                        text="Synthetic draft",
                        request_id="pg-draft",
                    ),
                )
                draft = json.loads(created.body)
                history = json.loads(
                    (await message_drafts(source, RequestData(init_data=token))).body
                )
                self.assertEqual(history["items"][0]["id"], draft["id"])
                self.assertEqual(
                    json.loads((await proposals(source, RequestData(init_data=token))).body)[
                        "items"
                    ],
                    [],
                )
                confirmed = json.loads(
                    (
                        await confirm_mini_message(
                            source,
                            MiniMessageConfirm(
                                init_data=token, draft_id=draft["id"], digest=draft["digest"]
                            ),
                        )
                    ).body
                )
                self.assertEqual(confirmed["delivery"]["status"], "pending")

            asyncio.run(exercise())

    def test_mini_snapshot_pipeline_preserves_binding_and_isolation(self):
        from cryptography.fernet import Fernet
        from fastapi import HTTPException

        from app.db import db
        from app.miniapp import snapshot
        from app.models import Schedule, Task
        from app.security import encrypt
        from app.service import add_task, save_schedule
        from tests.test_miniapp import signed

        user, other, source = str(uuid4()), str(uuid4()), str(uuid4())
        with patch.dict(os.environ, {"KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode()}):
            with db(write=True) as c:
                c.execute(
                    "INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", '["77"]')
                )
                c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (source, user, '["77"]'))
                c.execute(
                    "INSERT INTO source_secrets VALUES(?,?,?)",
                    (source, user, encrypt('{"bot_token":"123:synthetic"}')),
                )
                save_schedule(c, user, Schedule(timezone="Asia/Qyzylorda", available_windows=[]))
                for owner, title in ((user, "Own task"), (other, "Foreign task")):
                    add_task(
                        c,
                        owner,
                        Task(title=title, duration_minutes=30, deadline="2030-01-01T12:00:00Z"),
                    )
            value = snapshot(source, signed("123:synthetic"))
            self.assertEqual([task["title"] for task in value["tasks"]], ["Own task"])
            self.assertEqual(value["timezone"], "Asia/Qyzylorda")
            with self.assertRaises(HTTPException) as foreign:
                snapshot(source, signed("123:synthetic", uid=78))
            self.assertEqual(foreign.exception.status_code, 403)
            with db(write=True) as c:
                c.execute("UPDATE source_options SET enabled=0 WHERE source_id=?", (source,))
            with self.assertRaises(HTTPException) as revoked:
                snapshot(source, signed("123:synthetic"))
            self.assertEqual(revoked.exception.status_code, 403)

    def test_pgvector_rls_and_cross_tenant_constraints(self):
        import psycopg

        from app.db import db
        from app.models import Schedule, Task
        from app.service import add_task, enqueue, preview, save_schedule
        from app.worker import claim

        user = str(uuid4())
        other = str(uuid4())
        source = str(uuid4())
        message = str(uuid4())
        document = str(uuid4())
        chunk = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", '["school"]')
            )
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (message, user, source, "pg-event", "text"),
            )
            task = add_task(
                c,
                user,
                Task(
                    title="Physics",
                    duration_minutes=30,
                    deadline="2030-01-10T12:00:00Z",
                    message_id=message,
                ),
            )
            save_schedule(
                c,
                user,
                Schedule(available_windows=[{"weekday": 0, "start": "16:00", "end": "18:00"}]),
            )
            self.assertEqual(len(preview(c, user, date(2030, 1, 7))["steps"]), 1)
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (document, user, "file.txt", "txt", "{}", "F=ma"),
            )
            c.execute(
                "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,1)",
                (user, document),
            )
            c.execute("INSERT INTO chunks VALUES(?,?,?,?,?)", (chunk, user, document, 0, "F=ma"))
            c.execute(
                "INSERT INTO knowledge_vectors VALUES(?,?,?,?,?::vector)",
                (str(uuid4()), user, chunk, "test", "[1,0,0]"),
            )
            enqueue(c, user, "extract", {"message_id": message}, "postgres-" + message)
        with self.assertRaises(psycopg.errors.ForeignKeyViolation), db(write=True) as c:
            c.execute(
                "INSERT INTO tasks VALUES(?,?,?,?,?,?)",
                (str(uuid4()), other, message, "bad", 30, "2030-01-10T12:00:00Z"),
            )
        with db() as c:
            c.execute("SET LOCAL ROLE authenticated")
            c.execute("SELECT set_config('request.jwt.claim.sub',?,true)", (other,))
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM tasks WHERE id=?", (task,)).fetchone()["n"], 0
            )
        with db() as c:
            c.execute("SET LOCAL ROLE authenticated")
            c.execute("SELECT set_config('request.jwt.claim.sub',?,true)", (user,))
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM tasks WHERE id=?", (task,)).fetchone()["n"], 1
            )
        from app.knowledge import retrieve

        with (
            patch.dict(os.environ, {"GEMINI_EMBED_MODEL": "test"}),
            patch("app.knowledge.embed", AsyncMock(return_value=[1, 0, 0])),
        ):
            result = asyncio.run(retrieve(user, "force"))
            self.assertEqual(result["items"][0]["id"], chunk)
            self.assertEqual(asyncio.run(retrieve(other, "force"))["items"], [])
        self.assertIsNotNone(claim())

    def test_sync_cas_idempotency_and_private_tables(self):
        import psycopg

        from app.db import db
        from app.sync import Operation, receive

        user = str(uuid4())
        ident = str(uuid4())
        operation = Operation(
            id=uuid4(),
            entity_type="task",
            entity_id=ident,
            base_version=0,
            payload={
                "task": {
                    "title": "Offline sync",
                    "duration_minutes": 30,
                    "deadline": "2030-01-10T12:00:00Z",
                },
                "status": "scheduled",
                "not_before": None,
                "provenance": {
                    "version": 1,
                    "policy_revision": 0,
                    "origins": [{"kind": "user", "id": ident, "scope": "source", "allowed": True}],
                },
            },
        )
        first = asyncio.run(receive(user, operation))
        self.assertEqual(first["status"], "accepted")
        self.assertEqual(first, asyncio.run(receive(user, operation)))
        stale = operation.model_copy(update={"id": uuid4()})
        self.assertEqual(asyncio.run(receive(user, stale))["status"], "conflict")
        with self.assertRaises(psycopg.errors.InsufficientPrivilege), db() as c:
            c.execute("SET LOCAL ROLE authenticated")
            c.execute("SELECT * FROM sync_entities")

    def test_extraction_ledger_and_source_evidence_are_private(self):
        import psycopg

        from app.continuation import finalize, reserve
        from app.db import db

        user, document = str(uuid4()), str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (document, user, "f.txt", "txt", "{}", "Example text"),
            )
            c.execute(
                "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,1)",
                (user, document),
            )
            lease = reserve(c, user, document, "Example text", "request")
            self.assertEqual(
                finalize(c, user, document, "Example text", "request", lease, 0)["status"],
                "completed",
            )
        for table in (
            "extraction_sessions",
            "extraction_spans",
            "extraction_receipts",
            "source_task_evidence",
        ):
            with (
                self.subTest(table=table),
                self.assertRaises(psycopg.errors.InsufficientPrivilege),
                db() as c,
            ):
                c.execute("SET LOCAL ROLE authenticated")
                c.execute("SELECT * FROM " + table)

    def test_concurrent_telegram_confirmation_and_cancellation(self):
        import json
        from concurrent.futures import ThreadPoolExecutor

        from fastapi import HTTPException

        from app.agent import apply_proposal
        from app.db import db, revision
        from app.telegram_ui import act

        user, source, proposal = (str(uuid4()) for _ in range(3))
        actions = [
            {
                "tool": "create_task",
                "task": {
                    "title": "One confirmation",
                    "duration_minutes": 30,
                    "deadline": "2030-01-01T18:00:00+05:00",
                },
            }
        ]
        with db(write=True) as c:
            base = revision(c, user)
            c.execute("INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", '["77"]'))
            c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (source, user, '["77"]'))
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                (
                    proposal,
                    user,
                    base,
                    json.dumps(
                        {"actions": actions, "context_documents": [], "context_origins": []}
                    ),
                    "pending",
                ),
            )
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(
                executor.map(
                    lambda _: apply_proposal(user, proposal, binding=(source, "77")), range(2)
                )
            )
        self.assertTrue(all(r["status"] == "applied" for r in results))
        cancelled = str(uuid4())
        with db(write=True) as c:
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM tasks WHERE user_id=?", (user,)).fetchone()[
                    "n"
                ],
                1,
            )
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                (
                    cancelled,
                    user,
                    revision(c, user),
                    json.dumps(
                        {"actions": actions, "context_documents": [], "context_origins": []}
                    ),
                    "pending",
                ),
            )
        act(user, "c:" + cancelled, binding=(source, "77"))
        with self.assertRaises(HTTPException) as error:
            apply_proposal(user, cancelled, binding=(source, "77"))
        self.assertEqual(error.exception.status_code, 409)

    def test_pool_reuses_connection_without_role_or_session_leak(self):
        from app.db import db
        from app.db_pool import close_pools

        close_pools()
        with patch.dict(os.environ, {"KNOWLY_DB_POOL_SIZE": "1"}):
            with db() as c:
                first = c.raw.info.backend_pid
                c.execute("CREATE TEMP TABLE pool_private_marker(value text)")
                c.execute("SET knowly.tenant='first-user'")
                c.execute("SET ROLE authenticated")
            with db() as c:
                self.assertEqual(first, c.raw.info.backend_pid)
                self.assertNotEqual(
                    c.execute("SELECT current_user AS name").fetchone()["name"], "authenticated"
                )
                self.assertIn(
                    c.execute("SELECT current_setting('knowly.tenant',true) AS tenant").fetchone()[
                        "tenant"
                    ],
                    (None, ""),
                )
                self.assertIsNone(
                    c.execute(
                        "SELECT to_regclass('pg_temp.pool_private_marker') AS marker"
                    ).fetchone()["marker"]
                )
                self.assertEqual(
                    c.execute("SHOW search_path").fetchone()["search_path"].replace(" ", ""),
                    "public,extensions",
                )

    def test_pipelined_navigation_and_autocommit_reset(self):
        import json

        from psycopg.pq import TransactionStatus

        from app.db import db
        from app.db_pool import close_pools
        from app.models import Task
        from app.service import add_task
        from app.telegram_navigation import access
        from app.telegram_reads import ReadFrame
        from app.telegram_ui import render

        user, source = str(uuid4()), str(uuid4())
        close_pools()
        with patch.dict(os.environ, {"KNOWLY_DB_POOL_SIZE": "1"}):
            with db(write=True) as c:
                c.execute("INSERT INTO users VALUES(?,?)", (user, "nav-" + user))
                c.execute(
                    "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                    (user, "cloud", "adult", "KZ"),
                )
                c.execute(
                    "INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", '["77"]')
                )
                c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (source, user, '["77"]'))
                c.execute("INSERT INTO schedules VALUES(?,?,?)", (user, "Asia/Qyzylorda", "[]"))
                task = add_task(
                    c,
                    user,
                    Task(
                        title="Pipeline test",
                        duration_minutes=30,
                        deadline="2030-01-10T18:00:00+05:00",
                    ),
                )
            for action in ("menu", "tasks", "t:" + task, "settings", "documents"):
                expected = render(user, action)
                with db(read_only=True) as c:
                    self.assertTrue(c.raw.autocommit)
                    frame = ReadFrame(c, user, source, action)
                    self.assertEqual(c.raw.info.transaction_status, TransactionStatus.IDLE)
                self.assertTrue(access(frame, user, source, "77"))
                self.assertFalse(access(frame, user, source, "88"))
                self.assertEqual(render(user, action, connection=frame), expected)
            with db(write=True) as c:
                self.assertFalse(c.raw.autocommit)
                c.execute(
                    "UPDATE source_options SET agent_channels=? WHERE source_id=?",
                    (json.dumps([]), source),
                )
            with db(read_only=True) as c:
                frame = ReadFrame(c, user, source, "tasks")
            self.assertFalse(access(frame, user, source, "77"))

    def test_lanes_and_typing_lookup_on_postgres(self):
        import json

        from cryptography.fernet import Fernet

        from app.db import db
        from app.security import encrypt
        from app.service import enqueue
        from app.telegram_activity import active_chats, recipient
        from app.worker import claim

        user, source, message = (str(uuid4()) for _ in range(3))
        with patch.dict(os.environ, {"KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode()}):
            with db(write=True) as c:
                c.execute(
                    "INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", '["77"]')
                )
                c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (source, user, '["77"]'))
                c.execute(
                    "INSERT INTO source_secrets VALUES(?,?,?)",
                    (source, user, encrypt(json.dumps({"bot_token": "test-token"}))),
                )
                c.execute(
                    "INSERT INTO messages VALUES(?,?,?,?,?)",
                    (message, user, source, "typing-event", "hello"),
                )
                c.execute(
                    "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                    (message, user, "77", "1", "2030-01-01T00:00:00+00:00", "agent"),
                )
                compute = enqueue(c, user, "chat", {"message_id": message}, "typing-compute")
                fast = enqueue(
                    c,
                    user,
                    "telegram_typing",
                    {"source_id": source, "channel_id": "77"},
                    "typing-fast",
                )
                # Make these the earliest ready jobs in the shared disposable fixture.
                earliest = c.execute(
                    "SELECT coalesce(min(available_at),0)-1 AS value FROM jobs"
                ).fetchone()["value"]
                c.execute(
                    "UPDATE jobs SET available_at=? WHERE id IN (?,?)", (earliest, compute, fast)
                )
            self.assertTrue(any(r["user_id"] == user for r in active_chats()))
            self.assertEqual(recipient(user, source, "77")["bot_token"], "test-token")
            self.assertEqual(claim("fast")["id"], fast)
            self.assertEqual(claim("work")["id"], compute)
            with db(write=True) as c:
                c.execute("UPDATE jobs SET status='completed' WHERE user_id=?", (user,))

    def test_concurrent_daily_saves_reserve_a_task_once(self):
        from concurrent.futures import ThreadPoolExecutor

        from app.api_plans import SavePlan, save_plan
        from app.db import db, revision
        from app.models import Schedule, Task
        from app.service import add_task, save_schedule

        user = str(uuid4())
        with db(write=True) as c:
            save_schedule(
                c,
                user,
                Schedule(
                    available_windows=[
                        {"weekday": i, "start": "16:00", "end": "17:00"} for i in range(7)
                    ]
                ),
            )
            add_task(
                c,
                user,
                Task(title="One hour", duration_minutes=60, deadline="2030-01-10T18:00:00+05:00"),
            )
            current = revision(c, user)

        def save(day):
            return asyncio.run(
                save_plan(
                    SavePlan(plan_date=day, expected_version=0, expected_revision=current),
                    user=user,
                )
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            plans = list(pool.map(save, [date(2030, 1, 7), date(2030, 1, 8)]))
        self.assertEqual(sum(s["duration_minutes"] for p in plans for s in p["steps"]), 60)

    def test_distributed_quota_and_private_review_tables(self):
        from concurrent.futures import ThreadPoolExecutor

        import psycopg
        from fastapi import HTTPException

        from app.db import db
        from app.limits import paired

        bucket = "test:" + str(uuid4())

        def consume_once(user):
            try:
                with db(write=True) as c:
                    paired(c, bucket, user, 5, 1)
                return True
            except HTTPException as error:
                self.assertEqual(error.status_code, 429)
                return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(consume_once, [str(uuid4()), str(uuid4())])), 1)
        for table in (
            "conversation_turns",
            "task_evidence",
            "quota_counters",
            "account_erasure",
            "ai_usage",
        ):
            with self.assertRaises(psycopg.errors.InsufficientPrivilege), db() as c:
                c.execute("SET LOCAL ROLE authenticated")
                c.execute(f"SELECT * FROM {table}")
