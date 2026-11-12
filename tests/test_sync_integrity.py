"""Revocation and replay/race guards for the versioned sync boundary."""

import asyncio
import base64
import hashlib
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.db import changed, db
from app.documents import original, store_original
from app.main import app
from app.models import Task
from app.provenance import add_origins, allowed, origins_for
from app.service import add_task
from app.sync import PROTOCOL, Operation, receive, run, snapshot


class SyncIntegrity(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user, self.remote_user = str(uuid4()), str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/device.db",
                "KNOWLY_FILE_ROOT": self.tmp.name + "/device-files",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "hybrid",
                "KNOWLY_STORAGE": "local",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_SYNC_URL": "https://sync.example",
            },
            clear=True,
        )
        self.env.start()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)", (self.user, hashlib.sha256(b"token").hexdigest())
            )
            c.execute("INSERT INTO sync_settings VALUES(?,?,?,0)", (self.user, 1, self.remote_user))

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def document_payload(self, ident, text, version=1, allow=True):
        return {
            "name": "source.txt",
            "kind": "txt",
            "text": text,
            "preview": {},
            "ai_allowed": allow,
            "provenance": {
                "version": 1,
                "policy_revision": version,
                "origins": [{"kind": "document", "id": ident, "scope": "source", "allowed": allow}],
                "policies": [{"kind": "document", "id": ident, "scope": "agent", "allowed": allow}],
            },
        }

    async def test_failed_sync_staging_cleanup_is_retried_by_worker(self):
        from app.worker import claim, complete, dispatch

        document = str(uuid4())
        op = Operation(
            id=uuid4(),
            entity_type="document",
            entity_id=document,
            base_version=0,
            payload=self.document_payload(document, "study"),
            deleted=False,
            original_b64=base64.b64encode(b"study").decode(),
        )

        async def interrupted_upload(user, ident, kind, data, generation=None):
            await store_original(user, ident, kind, data, generation=generation)
            raise RuntimeError("synthetic upload failure")

        with (
            patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}),
            patch("app.documents.store_original", interrupted_upload),
            patch(
                "app.documents.delete_original",
                AsyncMock(side_effect=RuntimeError("synthetic cleanup failure")),
            ),
            self.assertRaisesRegex(RuntimeError, "synthetic upload failure"),
        ):
            await receive(self.user, op)
        files = list(Path(self.tmp.name + "/device-files").rglob("original-*"))
        self.assertEqual(len(files), 1)
        with db(write=True) as c:
            job = c.execute(
                "SELECT id,status FROM jobs WHERE user_id=? AND kind='delete_original'",
                (self.user,),
            ).fetchone()
            self.assertEqual(job["status"], "pending")
            c.execute("UPDATE jobs SET available_at=0 WHERE id=?", (job["id"],))
        with patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}):
            taken = claim("service")
            self.assertEqual(taken["id"], job["id"])
            self.assertTrue(complete(taken, await dispatch(taken)))
        self.assertEqual(list(Path(self.tmp.name + "/device-files").rglob("original-*")), [])

    async def test_server_pull_does_not_block_event_loop_during_database_work(self):
        from app import api_sync

        original_seed = api_sync.seed
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), threading.Event()

        def slow(c, user):
            loop.call_soon_threadsafe(started.set)
            if not release.wait(2):
                raise AssertionError("event loop did not release database work")
            return original_seed(c, user)

        with (
            patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}),
            patch("app.api_sync.seed", slow),
        ):
            task = asyncio.create_task(
                api_sync.pull(after=0, user=self.user, x_knowly_sync_protocol=str(PROTOCOL))
            )
            try:
                await asyncio.wait_for(started.wait(), 1)
                await asyncio.wait_for(asyncio.sleep(0.01), 0.5)
                self.assertFalse(task.done())
            finally:
                release.set()
            self.assertIn("items", await task)

    async def test_device_initial_snapshot_does_not_block_event_loop(self):
        from app import sync

        original_seed = sync.seed
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), threading.Event()

        def slow(c, user):
            loop.call_soon_threadsafe(started.set)
            if not release.wait(2):
                raise AssertionError("event loop did not release device snapshot")
            return original_seed(c, user)

        def remote(request):
            if request.url.path == "/api/sync/identity":
                return httpx.Response(200, json={"user_id": self.remote_user, "protocol": PROTOCOL})
            if request.url.path == "/api/sync/pull":
                return httpx.Response(200, json={"items": [], "next_cursor": 0, "has_more": False})
            raise AssertionError("Unexpected request")

        with patch("app.sync.seed", slow):
            task = asyncio.create_task(run(self.user, "token", httpx.MockTransport(remote)))
            try:
                await asyncio.wait_for(started.wait(), 1)
                await asyncio.wait_for(asyncio.sleep(0.01), 0.5)
                self.assertFalse(task.done())
            finally:
                release.set()
            self.assertEqual((await task)["pulled"], 0)

    async def test_sync_seed_batches_existing_state_without_changing_pending_edits(self):
        from app.sync import seed

        class CountingConnection:
            def __init__(self, connection):
                self.connection = connection
                self.postgres = connection.postgres
                self.lookups = 0

            def execute(self, sql, args=()):
                if sql.startswith("SELECT entity_id,payload,deleted FROM sync_"):
                    self.lookups += 1
                return self.connection.execute(sql, args)

        with db(write=True) as c:
            for _ in range(205):
                ident = str(uuid4())
                c.execute(
                    "INSERT INTO tasks VALUES(?,?,NULL,?,?,?)",
                    (ident, self.user, "Synthetic task", 30, "2030-01-01T10:00:00Z"),
                )
                c.execute(
                    "INSERT INTO task_details VALUES(?,?,?,?,?,?,?)",
                    (ident, self.user, "scheduled", "", 0, 1, None),
                )
            seed(c, self.user)
            before = {
                row["entity_id"]: row["id"]
                for row in c.execute(
                    "SELECT entity_id,id FROM sync_outbox WHERE user_id=?", (self.user,)
                ).fetchall()
            }
            counted = CountingConnection(c)
            seed(counted, self.user)
            after = {
                row["entity_id"]: row["id"]
                for row in c.execute(
                    "SELECT entity_id,id FROM sync_outbox WHERE user_id=?", (self.user,)
                ).fetchall()
            }
        self.assertEqual(len(before), 205)
        self.assertEqual(before, after)
        self.assertLessEqual(counted.lookups, 6)

    async def test_cancelled_push_waits_for_commit_before_cleaning_original(self):
        from app import sync
        from app.documents import original_generation

        document = str(uuid4())
        operation = Operation(
            id=uuid4(),
            entity_type="document",
            entity_id=document,
            base_version=0,
            payload=self.document_payload(document, "private study text"),
            original_b64=base64.b64encode(b"private study text").decode(),
        )
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), threading.Event()
        apply = sync.apply_data

        def slow(*args, **kwargs):
            loop.call_soon_threadsafe(started.set)
            if not release.wait(2):
                raise AssertionError("commit was not released")
            return apply(*args, **kwargs)

        with (
            patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}),
            patch("app.sync.apply_data", slow),
        ):
            task = asyncio.create_task(receive(self.user, operation))
            try:
                await asyncio.wait_for(started.wait(), 2)
                task.cancel()
                await asyncio.sleep(0)
                task.cancel()
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
            with db(read_only=True) as c:
                self.assertIsNotNone(original_generation(c, self.user, document))
            self.assertEqual(await original(self.user, document, "txt"), b"private study text")

    async def test_cancelled_device_pull_keeps_original_after_commit(self):
        from app import sync
        from app.documents import original_generation

        document = str(uuid4())
        remote = {
            "entity_type": "document",
            "entity_id": document,
            "version": 1,
            "seq": 1,
            "payload": self.document_payload(document, "private study text"),
            "deleted": False,
        }

        def respond(request):
            if request.url.path == "/api/sync/identity":
                return httpx.Response(200, json={"user_id": self.remote_user, "protocol": PROTOCOL})
            if request.url.path == "/api/sync/pull":
                return httpx.Response(
                    200, json={"items": [remote], "next_cursor": 1, "has_more": False}
                )
            if request.url.path.endswith("/download"):
                return httpx.Response(200, content=b"private study text")
            raise AssertionError("Unexpected request")

        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), threading.Event()
        apply = sync.apply_data

        def slow(*args, **kwargs):
            loop.call_soon_threadsafe(started.set)
            if not release.wait(2):
                raise AssertionError("commit was not released")
            return apply(*args, **kwargs)

        with patch("app.sync.apply_data", slow):
            task = asyncio.create_task(run(self.user, "token", httpx.MockTransport(respond)))
            try:
                await asyncio.wait_for(started.wait(), 2)
                await asyncio.wait_for(asyncio.sleep(0.01), 0.5)
                task.cancel()
                await asyncio.sleep(0)
                task.cancel()
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        with db(read_only=True) as c:
            self.assertIsNotNone(original_generation(c, self.user, document))
        self.assertEqual(await original(self.user, document, "txt"), b"private study text")

    async def test_disabling_sync_during_push_keeps_local_pending_change(self):
        task_id = None
        with db(write=True) as c:
            task_id = add_task(
                c,
                self.user,
                Task(title="Private task", duration_minutes=30, deadline="2030-01-01T10:00:00Z"),
            )
        waiting, release = asyncio.Event(), asyncio.Event()

        async def respond(request):
            if request.url.path == "/api/sync/identity":
                return httpx.Response(200, json={"user_id": self.remote_user, "protocol": PROTOCOL})
            if request.url.path == "/api/sync/push":
                waiting.set()
                await release.wait()
                payload = json.loads(request.content)
                return httpx.Response(
                    200,
                    json={
                        "status": "accepted",
                        "current": {
                            "entity_type": "task",
                            "entity_id": task_id,
                            "version": 1,
                            "seq": 1,
                            "payload": payload["payload"],
                            "deleted": False,
                        },
                    },
                )
            raise AssertionError("Sync should stop after revocation")

        task = asyncio.create_task(run(self.user, "token", httpx.MockTransport(respond)))
        try:
            await asyncio.wait_for(waiting.wait(), 2)
            with db(write=True) as c:
                c.execute("UPDATE sync_settings SET enabled=0 WHERE user_id=?", (self.user,))
        finally:
            release.set()
        with self.assertRaises(HTTPException) as error:
            await task
        self.assertEqual(error.exception.status_code, 403)
        with db(read_only=True) as c:
            self.assertIsNotNone(
                c.execute(
                    "SELECT 1 FROM sync_outbox WHERE user_id=? AND entity_id=?",
                    (self.user, task_id),
                ).fetchone()
            )

    async def test_disabling_sync_during_download_does_not_activate_original(self):
        document = str(uuid4())
        remote = {
            "entity_type": "document",
            "entity_id": document,
            "version": 1,
            "seq": 1,
            "payload": self.document_payload(document, "private study text"),
            "deleted": False,
        }
        waiting, release = asyncio.Event(), asyncio.Event()

        async def respond(request):
            if request.url.path == "/api/sync/identity":
                return httpx.Response(200, json={"user_id": self.remote_user, "protocol": PROTOCOL})
            if request.url.path == "/api/sync/pull":
                return httpx.Response(
                    200, json={"items": [remote], "next_cursor": 1, "has_more": False}
                )
            if request.url.path.endswith("/download"):
                waiting.set()
                await release.wait()
                return httpx.Response(200, content=b"private study text")
            raise AssertionError("Unexpected request")

        task = asyncio.create_task(run(self.user, "token", httpx.MockTransport(respond)))
        try:
            await asyncio.wait_for(waiting.wait(), 2)
            with db(write=True) as c:
                c.execute("UPDATE sync_settings SET enabled=0 WHERE user_id=?", (self.user,))
        finally:
            release.set()
        with self.assertRaises(HTTPException) as error:
            await task
        self.assertEqual(error.exception.status_code, 403)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute("SELECT 1 FROM documents WHERE id=?", (document,)).fetchone()
            )
            self.assertEqual(
                c.execute(
                    "SELECT cursor FROM sync_settings WHERE user_id=?", (self.user,)
                ).fetchone()["cursor"],
                0,
            )
        self.assertEqual(list(Path(self.tmp.name + "/device-files").rglob("original-*")), [])

    def cached_document(self, document):
        from app.sync import apply_data, remember

        payload = self.document_payload(document, "previously permitted", 1)
        with db(write=True) as c:
            apply_data(c, self.user, "document", document, payload, False)
            remember(
                c,
                self.user,
                {
                    "entity_type": "document",
                    "entity_id": document,
                    "version": 1,
                    "seq": 1,
                    "payload": payload,
                    "deleted": False,
                },
            )

    async def test_stale_pull_cannot_overwrite_newer_metadata_or_original(self):
        document = str(uuid4())
        waiting, release = asyncio.Event(), asyncio.Event()
        owner = self

        class Remote(httpx.AsyncBaseTransport):
            def __init__(self, version):
                self.version = version

            async def handle_async_request(self, request):
                if request.url.path == "/api/sync/identity":
                    return httpx.Response(
                        200, json={"user_id": owner.remote_user, "protocol": PROTOCOL}
                    )
                if request.url.path == "/api/sync/pull":
                    return httpx.Response(
                        200,
                        json={
                            "items": [
                                {
                                    "entity_type": "document",
                                    "entity_id": document,
                                    "version": self.version,
                                    "seq": self.version,
                                    "payload": owner.document_payload(
                                        document, f"version {self.version}", self.version
                                    ),
                                    "deleted": False,
                                }
                            ],
                            "next_cursor": self.version,
                            "has_more": False,
                        },
                    )
                if request.url.path.endswith("/download"):
                    if self.version == 1:
                        waiting.set()
                        await release.wait()
                    return httpx.Response(200, content=f"original {self.version}".encode())
                raise AssertionError(str(request.url))

        first = asyncio.create_task(run(self.user, "token", Remote(1)))
        await asyncio.wait_for(waiting.wait(), 2)
        try:
            await run(self.user, "token", Remote(2))
        finally:
            release.set()
        await first
        with db() as c:
            self.assertEqual(
                c.execute("SELECT text FROM documents WHERE id=?", (document,)).fetchone()["text"],
                "version 2",
            )
            known = c.execute(
                "SELECT version,seq FROM sync_entities WHERE entity_id=?", (document,)
            ).fetchone()
            self.assertEqual((known["version"], known["seq"]), (2, 2))
            self.assertEqual(
                c.execute(
                    "SELECT cursor FROM sync_settings WHERE user_id=?", (self.user,)
                ).fetchone()["cursor"],
                2,
            )
        self.assertEqual(await original(self.user, document, "txt"), b"original 2")
        self.assertEqual(len(list(Path(self.tmp.name + "/device-files").rglob("original-*"))), 1)

    async def test_stale_staged_blob_cannot_activate_after_newer_pull(self):
        document = str(uuid4())
        waiting, release = asyncio.Event(), asyncio.Event()
        owner = self

        class Remote(httpx.AsyncBaseTransport):
            def __init__(self, version):
                self.version = version

            async def handle_async_request(self, request):
                if request.url.path == "/api/sync/identity":
                    return httpx.Response(
                        200, json={"user_id": owner.remote_user, "protocol": PROTOCOL}
                    )
                if request.url.path == "/api/sync/pull":
                    return httpx.Response(
                        200,
                        json={
                            "items": [
                                {
                                    "entity_type": "document",
                                    "entity_id": document,
                                    "version": self.version,
                                    "seq": self.version,
                                    "payload": owner.document_payload(
                                        document, f"v{self.version}", self.version
                                    ),
                                    "deleted": False,
                                }
                            ],
                            "next_cursor": self.version,
                            "has_more": False,
                        },
                    )
                return httpx.Response(200, content=f"original {self.version}".encode())

        async def staged(user, ident, kind, data, generation=None):
            await store_original(user, ident, kind, data, generation=generation)
            if data == b"original 1":
                waiting.set()
                await release.wait()

        with patch("app.documents.store_original", side_effect=staged):
            first = asyncio.create_task(run(self.user, "token", Remote(1)))
            await asyncio.wait_for(waiting.wait(), 2)
            try:
                await run(self.user, "token", Remote(2))
            finally:
                release.set()
            await first
        self.assertEqual(await original(self.user, document, "txt"), b"original 2")
        with db() as c:
            self.assertEqual(
                c.execute("SELECT text FROM documents WHERE id=?", (document,)).fetchone()["text"],
                "v2",
            )
        self.assertEqual(len(list(Path(self.tmp.name + "/device-files").rglob("original-*"))), 1)

    async def test_server_cas_loser_cleans_only_its_own_staged_generation(self):
        document = str(uuid4())
        waiting, release = asyncio.Event(), asyncio.Event()

        async def staged(user, ident, kind, data, generation=None):
            await store_original(user, ident, kind, data, generation=generation)
            if data == b"first":
                waiting.set()
                await release.wait()

        def operation(text):
            return Operation(
                id=uuid4(),
                entity_type="document",
                entity_id=document,
                base_version=0,
                payload=self.document_payload(document, text),
                original_b64=base64.b64encode(text.encode()).decode(),
            )

        with (
            patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}),
            patch("app.documents.store_original", side_effect=staged),
        ):
            first = asyncio.create_task(receive(self.user, operation("first")))
            await asyncio.wait_for(waiting.wait(), 2)
            try:
                second = await receive(self.user, operation("second"))
            finally:
                release.set()
            loser = await first
            self.assertEqual(second["status"], "accepted")
            self.assertEqual(loser["status"], "conflict")
            self.assertEqual(await original(self.user, document, "txt"), b"second")
        self.assertEqual(len(list(Path(self.tmp.name + "/device-files").rglob("original-*"))), 1)

    async def test_delayed_and_legacy_cleanup_leave_recreated_original_intact(self):
        from app.documents import delete_original
        from app.worker import dispatch

        document = str(uuid4())
        with patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}):

            def operation(version, deleted=False):
                return Operation(
                    id=uuid4(),
                    entity_type="document",
                    entity_id=document,
                    base_version=version,
                    payload={} if deleted else self.document_payload(document, f"v{version}"),
                    deleted=deleted,
                    original_b64=None
                    if deleted
                    else base64.b64encode(f"original {version}".encode()).decode(),
                )

            await receive(self.user, operation(0))
            await receive(self.user, operation(1, deleted=True))
            with db() as c:
                job = dict(
                    c.execute(
                        "SELECT * FROM jobs WHERE kind='delete_original' AND status='pending'"
                    ).fetchone()
                )
                old_generation = json.loads(job["payload"])["generation"]
            await receive(self.user, operation(2))
            await dispatch(job)
            await dispatch(job)  # at-least-once cleanup is safe
            await delete_original(self.user, document, "txt")  # pre-upgrade queued job
            self.assertEqual(await original(self.user, document, "txt"), b"original 2")
            with db() as c:
                current = c.execute(
                    "SELECT generation FROM document_originals WHERE document_id=?", (document,)
                ).fetchone()["generation"]
            self.assertNotEqual(current, old_generation)

    async def test_revocation_is_imported_even_when_content_has_local_conflict(self):
        document, task = str(uuid4()), str(uuid4())
        self.cached_document(document)
        with db(write=True) as c:
            task = add_task(
                c,
                self.user,
                Task(title="local task", duration_minutes=30, deadline="2030-01-10T12:00:00Z"),
            )
            add_origins(
                c, self.user, "task", task, [{"kind": "document", "id": document, "scope": "agent"}]
            )
            self.assertTrue(allowed(c, self.user, origins_for(c, self.user, "task", task)))
            changed(c, self.user, "task.updated", task)
        remote = {
            "entity_type": "task",
            "entity_id": task,
            "version": 2,
            "seq": 7,
            "payload": {
                "progress": {"version": 1, "studied_minutes": 0, "credited_minutes": 0},
                "task": {
                    "title": "server task",
                    "duration_minutes": 30,
                    "deadline": "2030-01-10T12:00:00Z",
                },
                "status": "scheduled",
                "not_before": None,
                "provenance": {
                    "version": 1,
                    "policy_revision": 7,
                    "origins": [
                        {"kind": "document", "id": document, "scope": "agent", "allowed": False},
                    ],
                },
            },
            "deleted": False,
        }

        def respond(request):
            if request.url.path == "/api/sync/identity":
                return httpx.Response(200, json={"user_id": self.remote_user, "protocol": PROTOCOL})
            if request.url.path == "/api/sync/push":
                return httpx.Response(200, json={"status": "conflict", "current": remote})
            return httpx.Response(
                200, json={"items": [remote], "next_cursor": 7, "has_more": False}
            )

        await run(self.user, "token", httpx.MockTransport(respond))
        with db() as c:
            self.assertEqual(
                c.execute("SELECT title FROM tasks WHERE id=?", (task,)).fetchone()["title"],
                "local task",
            )
            self.assertFalse(allowed(c, self.user, origins_for(c, self.user, "task", task)))
            self.assertIsNotNone(
                c.execute("SELECT 1 FROM sync_conflicts WHERE entity_id=?", (task,)).fetchone()
            )

    async def test_source_disable_publishes_policy_to_device_without_source_credentials(self):
        source, document, task = str(uuid4()), str(uuid4()), str(uuid4())
        server_env = {
            "KNOWLY_DB": self.tmp.name + "/server.db",
            "KNOWLY_FILE_ROOT": self.tmp.name + "/server-files",
            "KNOWLY_NODE_ROLE": "server",
        }
        with patch.dict(os.environ, server_env):
            with db(write=True) as c:
                c.execute(
                    "INSERT INTO users VALUES(?,?)",
                    (self.remote_user, hashlib.sha256(b"remote-token").hexdigest()),
                )
                c.execute(
                    "INSERT INTO sources VALUES(?,?,?,?)",
                    (source, self.remote_user, "telegram", '["class"]'),
                )
                c.execute(
                    "INSERT INTO source_options VALUES(?,?,?,1)",
                    (source, self.remote_user, '["class"]'),
                )
                c.execute(
                    "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                    (document, self.remote_user, "source.txt", "txt", "{}", "Newton"),
                )
                c.execute(
                    "INSERT INTO document_policy(user_id,document_id,source_id,channel_id,ai_allowed) VALUES(?,?,?,?,1)",
                    (self.remote_user, document, source, "class"),
                )
                task = add_task(
                    c,
                    self.remote_user,
                    Task(title="Newton", duration_minutes=30, deadline="2030-01-10T12:00:00Z"),
                )
                add_origins(
                    c,
                    self.remote_user,
                    "task",
                    task,
                    [{"kind": "document", "id": document, "scope": "agent"}],
                )
                changed(c, self.remote_user, "task.updated", task)
            await store_original(self.remote_user, document, "txt", b"Newton")
        inner = httpx.ASGITransport(app=app)

        class Server(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request):
                with patch.dict(os.environ, server_env):
                    return await inner.handle_async_request(request)

        await run(self.user, "remote-token", Server())
        with db() as c:
            self.assertTrue(allowed(c, self.user, origins_for(c, self.user, "task", task)))
            self.assertEqual(c.execute("SELECT count(*) AS n FROM sources").fetchone()["n"], 0)
        with patch.dict(os.environ, server_env), db(write=True) as c:
            c.execute("UPDATE source_options SET enabled=0 WHERE source_id=?", (source,))
            changed(c, self.remote_user, "source.updated", source)
        await run(self.user, "remote-token", Server())
        with db() as c:
            self.assertFalse(allowed(c, self.user, origins_for(c, self.user, "task", task)))
            self.assertTrue(snapshot(c, self.user, "document", document)["ai_allowed"])
            self.assertFalse(
                all(
                    origin["allowed"]
                    for origin in snapshot(c, self.user, "document", document)["provenance"][
                        "origins"
                    ]
                )
            )
            self.assertEqual(c.execute("SELECT count(*) AS n FROM sources").fetchone()["n"], 0)
        with patch.dict(os.environ, server_env), db(write=True) as c:
            c.execute("UPDATE source_options SET enabled=1 WHERE source_id=?", (source,))
            changed(c, self.remote_user, "source.updated", source)
        await run(self.user, "remote-token", Server())
        with db() as c:
            self.assertTrue(allowed(c, self.user, origins_for(c, self.user, "task", task)))

    async def test_revocation_survives_failed_original_download(self):
        document = str(uuid4())
        self.cached_document(document)
        with db(write=True) as c:
            self.assertTrue(
                allowed(c, self.user, [{"kind": "document", "id": document, "scope": "agent"}])
            )

        def respond(request):
            if request.url.path == "/api/sync/identity":
                return httpx.Response(200, json={"user_id": self.remote_user, "protocol": PROTOCOL})
            if request.url.path == "/api/sync/pull":
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {
                                "entity_type": "document",
                                "entity_id": document,
                                "version": 2,
                                "seq": 2,
                                "payload": self.document_payload(
                                    document, "private", 2, allow=False
                                ),
                                "deleted": False,
                            }
                        ],
                        "next_cursor": 2,
                        "has_more": False,
                    },
                )
            return httpx.Response(503)

        with self.assertRaises(HTTPException):
            await run(self.user, "token", httpx.MockTransport(respond))
        with db() as c:
            self.assertFalse(
                allowed(c, self.user, [{"kind": "document", "id": document, "scope": "agent"}])
            )
            self.assertEqual(
                c.execute(
                    "SELECT cursor FROM sync_settings WHERE user_id=?", (self.user,)
                ).fetchone()["cursor"],
                0,
            )

    async def test_rebased_stale_content_cannot_restore_canonical_grant(self):
        from app.api_learning import DocumentPermission, document_permission
        from app.sync import state

        document = str(uuid4())
        stale = self.document_payload(document, "initial")
        with patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}):
            await receive(
                self.user,
                Operation(
                    id=uuid4(),
                    entity_type="document",
                    entity_id=document,
                    base_version=0,
                    payload=stale,
                    original_b64=base64.b64encode(b"initial").decode(),
                ),
            )
            await document_permission(document, DocumentPermission(ai_allowed=False), self.user)
            with db() as c:
                version = state(c, self.user, "document", document)["version"]
            stale["text"] = "edited content from an old local copy"
            result = await receive(
                self.user,
                Operation(
                    id=uuid4(),
                    entity_type="document",
                    entity_id=document,
                    base_version=version,
                    payload=stale,
                ),
            )
            self.assertEqual(result["status"], "accepted")
            with db() as c:
                self.assertFalse(
                    c.execute(
                        "SELECT ai_allowed FROM document_policy WHERE document_id=?", (document,)
                    ).fetchone()["ai_allowed"]
                )
                self.assertFalse(snapshot(c, self.user, "document", document)["ai_allowed"])

    async def test_old_protocol_is_rejected_before_domain_data_transfer(self):
        calls = []

        def respond(request):
            calls.append(request.url.path)
            return httpx.Response(200, json={"user_id": self.remote_user, "protocol": 1})

        with self.assertRaises(HTTPException) as error:
            await run(self.user, "token", httpx.MockTransport(respond))
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(calls, ["/api/sync/identity"])
        with patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
                headers={"Authorization": "Bearer token"},
            ) as client:
                self.assertEqual((await client.get("/api/sync/pull")).status_code, 409)
                self.assertEqual(
                    (
                        await client.get("/api/sync/pull", headers={"X-Knowly-Sync-Protocol": "4"})
                    ).status_code,
                    409,
                )
                self.assertEqual(
                    (
                        await client.get("/api/sync/pull", headers={"X-Knowly-Sync-Protocol": "3"})
                    ).status_code,
                    409,
                )
                self.assertEqual(
                    (
                        await client.get(
                            "/api/sync/pull", headers={"X-Knowly-Sync-Protocol": str(PROTOCOL)}
                        )
                    ).status_code,
                    200,
                )
