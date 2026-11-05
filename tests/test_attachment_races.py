"""Attachment retries may overlap after a worker lease expires."""

import asyncio
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import NAMESPACE_URL, uuid4, uuid5

from cryptography.fernet import Fernet

from app.db import db, revision
from app.documents import delete_original, original, parse_bytes, store_original
from app.security import encrypt
from app.service import process_attachment
from app.sync import apply_data


class AttachmentRaces(unittest.IsolatedAsyncioTestCase):
    postgres = False

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        environment = {
            "KNOWLY_DB": self.tmp.name + "/db",
            "KNOWLY_FILE_ROOT": self.tmp.name + "/files",
            "KNOWLY_NODE_ROLE": "device",
            "KNOWLY_MODE": "cloud",
            "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        }
        if self.postgres:
            environment.update(
                DATABASE_URL=os.environ["KNOWLY_TEST_POSTGRES"],
                KNOWLY_NODE_ROLE="server",
                KNOWLY_STORAGE="local",
            )
        self.env = patch.dict(os.environ, environment, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.user, self.source, self.message = (str(uuid4()) for _ in range(3))
        self.document = str(uuid5(NAMESPACE_URL, "knowly:" + self.user + ":" + self.message))
        self.payload = {
            "source_id": self.source,
            "message_id": self.message,
            "attachment": {"file_id": "synthetic", "filename": "study.txt"},
        }
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
            )
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (self.source, self.user, "telegram", '["77"]'),
            )
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,1)", (self.source, self.user, '["77"]')
            )
            c.execute(
                "INSERT INTO source_secrets VALUES(?,?,?)",
                (self.source, self.user, encrypt(json.dumps({"bot_token": "synthetic"}))),
            )
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (self.message, self.user, self.source, "event", ""),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (self.message, self.user, "77", "event", "2030-01-01T00:00:00Z", "agent"),
            )

    async def asyncTearDown(self):
        if self.postgres:
            with db(write=True) as c:
                for table in (
                    "artifact_origins",
                    "origin_tombstones",
                    "document_originals",
                    "document_sizes",
                    "chunks",
                    "document_policy",
                    "documents",
                    "message_details",
                    "messages",
                    "source_secrets",
                    "source_options",
                    "sources",
                    "jobs",
                    "changes",
                    "sync_entities",
                    "sync_outbox",
                    "user_state",
                ):
                    c.execute(f"DELETE FROM {table} WHERE user_id=?", (self.user,))
                c.execute("DELETE FROM users WHERE id=?", (self.user,))
                c.execute("DELETE FROM quota_counters WHERE subject=?", ("user:" + self.user,))

    def originals(self):
        path = Path(self.tmp.name) / "files" / self.user / self.document
        return list(path.glob("original*")) if path.exists() else []

    async def run_overlapping(self, delete_before_release=False):
        first_staged, release = asyncio.Event(), asyncio.Event()
        count = 0

        async def download(*args):
            nonlocal count
            count += 1
            return b"first worker" if count == 1 else b"second worker"

        async def parse(name, data):
            return parse_bytes("txt", data)

        async def stage(user, document, ext, data, generation=None):
            await store_original(user, document, ext, data, generation=generation)
            if data == b"first worker":
                first_staged.set()
                await release.wait()

        with (
            patch("app.connectors.download_attachment", download),
            patch("app.documents.parse_async", parse),
            patch("app.documents.store_original", stage),
        ):
            first = asyncio.create_task(process_attachment(self.user, self.payload))
            try:
                await asyncio.wait_for(first_staged.wait(), 2)
                result = await process_attachment(self.user, self.payload)
                self.assertEqual(result["document_id"], self.document)
                self.assertEqual(await original(self.user, self.document, "txt"), b"second worker")
                with db(read_only=True) as c:
                    generation = c.execute(
                        "SELECT generation FROM document_originals WHERE user_id=? AND document_id=?",
                        (self.user, self.document),
                    ).fetchone()["generation"]
                if delete_before_release:
                    with db(write=True) as c:
                        revision(c, self.user)
                        apply_data(c, self.user, "document", self.document, {}, True)
                release.set()
                older_result = await asyncio.wait_for(first, 2)
            finally:
                release.set()
                if not first.done():
                    first.cancel()
                    await asyncio.gather(first, return_exceptions=True)
        return older_result, generation

    async def test_late_retry_never_overwrites_or_deletes_winning_original(self):
        result, _ = await self.run_overlapping()
        self.assertEqual(result, {"document_id": self.document})
        self.assertEqual(await original(self.user, self.document, "txt"), b"second worker")
        self.assertEqual(len(self.originals()), 1)
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT text FROM documents WHERE id=?", (self.document,)).fetchone()[
                    "text"
                ],
                "second worker",
            )
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM jobs WHERE kind='chat' AND user_id=?", (self.user,)
                ).fetchone()["n"],
                1,
            )

    async def test_delayed_retry_cannot_recreate_deleted_document(self):
        result, generation = await self.run_overlapping(delete_before_release=True)
        self.assertEqual(result, {"status": "discarded"})
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute("SELECT id FROM documents WHERE id=?", (self.document,)).fetchone()
            )
        self.assertEqual(len(self.originals()), 1)
        await delete_original(self.user, self.document, "txt", generation=generation)
        self.assertEqual(self.originals(), [])
        with patch("app.connectors.download_attachment", AsyncMock()) as download:
            self.assertEqual(
                await process_attachment(self.user, self.payload), {"status": "discarded"}
            )
            download.assert_not_awaited()

    async def test_revoking_binding_during_staging_discards_and_cleans_original(self):
        async def download(*args):
            return b"temporary"

        async def parse(name, data):
            return parse_bytes("txt", data)

        async def stage(user, document, ext, data, generation=None):
            await store_original(user, document, ext, data, generation=generation)
            with db(write=True) as c:
                revision(c, self.user)
                c.execute(
                    "UPDATE source_options SET agent_channels='[]' WHERE source_id=?",
                    (self.source,),
                )

        with (
            patch("app.connectors.download_attachment", download),
            patch("app.documents.parse_async", parse),
            patch("app.documents.store_original", stage),
        ):
            self.assertEqual(
                await process_attachment(self.user, self.payload), {"status": "discarded"}
            )
        self.assertEqual(self.originals(), [])
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute("SELECT id FROM documents WHERE id=?", (self.document,)).fetchone()
            )

    async def test_cancelled_attempt_cleans_only_its_staged_generation(self):
        staged = asyncio.Event()

        async def download(*args):
            return b"temporary"

        async def parse(name, data):
            return parse_bytes("txt", data)

        async def stage(user, document, ext, data, generation=None):
            await store_original(user, document, ext, data, generation=generation)
            staged.set()
            await asyncio.Event().wait()

        with (
            patch("app.connectors.download_attachment", download),
            patch("app.documents.parse_async", parse),
            patch("app.documents.store_original", stage),
        ):
            task = asyncio.create_task(process_attachment(self.user, self.payload))
            await asyncio.wait_for(staged.wait(), 2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(self.originals(), [])
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute("SELECT id FROM documents WHERE id=?", (self.document,)).fetchone()
            )

    async def test_failed_immediate_cleanup_is_retried_durably(self):
        from app.worker import claim, complete, dispatch

        async def download(*args):
            return b"temporary"

        async def parse(name, data):
            return parse_bytes("txt", data)

        async def broken_upload(user, document, ext, data, generation=None):
            await store_original(user, document, ext, data, generation=generation)
            raise RuntimeError("synthetic upload failure")

        with (
            patch("app.connectors.download_attachment", download),
            patch("app.documents.parse_async", parse),
            patch("app.documents.store_original", broken_upload),
            patch(
                "app.documents.delete_original",
                AsyncMock(side_effect=RuntimeError("synthetic cleanup failure")),
            ),
            self.assertRaisesRegex(RuntimeError, "synthetic upload failure"),
        ):
            await process_attachment(self.user, self.payload)
        self.assertEqual(len(self.originals()), 1)
        with db(write=True) as c:
            job = c.execute(
                "SELECT id,status FROM jobs WHERE user_id=? AND kind='delete_original'",
                (self.user,),
            ).fetchone()
            self.assertEqual(job["status"], "pending")
            c.execute("UPDATE jobs SET available_at=0 WHERE id=?", (job["id"],))
        with db(read_only=True) as c:
            excluded = tuple(
                row["user_id"]
                for row in c.execute(
                    "SELECT DISTINCT user_id FROM jobs WHERE user_id<>?", (self.user,)
                ).fetchall()
            )
        taken = claim("service", exclude_users=excluded)
        self.assertEqual(taken["id"], job["id"])
        self.assertTrue(complete(taken, await dispatch(taken)))
        self.assertEqual(self.originals(), [])


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class AttachmentRacesPostgreSQL(AttachmentRaces):
    postgres = True

    @classmethod
    def setUpClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.tearDownClass()
