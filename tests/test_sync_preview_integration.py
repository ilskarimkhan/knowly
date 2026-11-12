"""End-to-end public previews on separate disposable SQLite nodes."""

import json
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.db import changed, db
from app.models import StudyPack
from app.provenance import add_origins, document_origin
from app.sync import run
from tests import test_offline as fixture


class SyncPreviewIntegration(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.Offline.asyncSetUp
    asyncTearDown = fixture.Offline.asyncTearDown
    task = fixture.Offline.task
    remote_request = fixture.Offline.remote_request

    async def setup_preview(self):
        task = await self.task()
        document_response = await self.client.post(
            "/api/documents", files={"file": ("study.txt", b"Synthetic source text")}
        )
        self.assertEqual(document_response.status_code, 201, document_response.text)
        document = document_response.json()["id"]
        await run(self.user, self.remote_token, self.remote)
        resource = str(uuid4())
        pack = StudyPack(
            title="Synthetic",
            summary="Summary",
            slides=[{"title": "Practice", "bullets": ["Topic"]}],
            drills=[
                {
                    "id": "q",
                    "question": "Example?",
                    "options": ["A", "B"],
                    "answer_index": 1,
                    "explanation": "Private key explanation",
                }
            ],
        )
        with patch.dict(os.environ, self.remote_env), db(write=True) as c:
            c.execute(
                "INSERT INTO resources VALUES(?,?,?,?)",
                (resource, self.remote_user, task, pack.model_dump_json()),
            )
            add_origins(c, self.remote_user, "resource", resource, [document_origin(document)])
            changed(c, self.remote_user, "resources.ready", task)
        enabled = await self.client.put(
            "/api/sync/study-previews/settings",
            json={"enabled": True, "acknowledge_offline_copy": True},
        )
        self.assertEqual(enabled.status_code, 200, enabled.text)
        result = await run(self.user, self.remote_token, self.remote)
        self.assertEqual(result["study_previews"]["status"], "complete")
        return task, document, resource

    async def test_public_preview_offline_and_source_revocation(self):
        task, document, _ = await self.setup_preview()
        path = f"/api/sync/study-previews/cache/{task}"
        response = await self.client.get(path)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        self.assertTrue(response.json()["offline_copy"])
        self.assertNotIn("answer_index", response.text)
        self.assertNotIn("explanation", response.text)
        with patch.dict(os.environ, {"KNOWLY_OFFLINE": "1"}):
            self.assertEqual((await self.client.get(path)).status_code, 200)
        with patch.dict(os.environ, self.remote_env), db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=0 WHERE user_id=? AND document_id=?",
                (self.remote_user, document),
            )
            changed(c, self.remote_user, "document.permission", document)
        await run(self.user, self.remote_token, self.remote)
        self.assertIn((await self.client.get(path)).status_code, (403, 404))
        with db(read_only=True) as c:
            cached = c.execute(
                "SELECT payload FROM sync_entities WHERE user_id=? AND entity_type='study_preview' AND entity_id=?",
                (self.user, task),
            ).fetchone()
            self.assertNotIn("Example?", cached["payload"])

    async def test_settings_changes_hide_cache_until_fresh_scan_and_deletion(self):
        task, _, resource = await self.setup_preview()
        path = f"/api/sync/study-previews/cache/{task}"
        body = {"enabled": False, "remote_user_id": self.remote_user}
        self.assertEqual((await self.client.put("/api/sync/settings", json=body)).status_code, 200)
        self.assertEqual((await self.client.get(path)).status_code, 403)
        self.assertEqual(
            (
                await self.client.put("/api/sync/settings", json={**body, "enabled": True})
            ).status_code,
            200,
        )
        self.assertEqual((await self.client.get(path)).status_code, 403)
        await run(self.user, self.remote_token, self.remote)
        self.assertEqual((await self.client.get(path)).status_code, 200)
        with patch.dict(os.environ, self.remote_env), db(write=True) as c:
            c.execute(
                "DELETE FROM resources WHERE user_id=? AND id=?", (self.remote_user, resource)
            )
            changed(c, self.remote_user, "resources.deleted", task)
        await run(self.user, self.remote_token, self.remote)
        self.assertEqual((await self.client.get(path)).status_code, 404)

    async def test_explicit_consent_and_untrusted_answer_fields_are_rejected(self):
        denied = await self.client.put("/api/sync/study-previews/settings", json={"enabled": True})
        self.assertEqual(denied.status_code, 422)
        from app import sync_preview_cache as cache

        cache.configure(self.user, True, True)
        prepared = cache.prepare(self.user, self.remote_user)
        task, resource = str(uuid4()), str(uuid4())
        page = {
            "revision": 1,
            "items": [
                {
                    "task_id": task,
                    "resource_id": resource,
                    "allowed": True,
                    "stale": False,
                    "content": {
                        "title": "T",
                        "summary": "S",
                        "slides": [{"title": "T", "bullets": ["B"]}],
                        "drills": [
                            {"id": "q", "question": "Q", "options": ["A", "B"], "answer_index": 1}
                        ],
                    },
                    "provenance": {
                        "version": 1,
                        "policy_revision": 1,
                        "origins": [
                            {"kind": "user", "id": task, "scope": "source", "allowed": True}
                        ],
                    },
                }
            ],
            "next_after": None,
            "has_more": False,
        }
        with self.assertRaises(HTTPException) as caught:
            cache.commit(self.user, self.remote_user, prepared["ticket"], page)
        self.assertEqual(caught.exception.status_code, 502)
        self.assertFalse(cache.status(self.user)["ready"])
        self.assertNotIn("answer_index", json.dumps(cache.status(self.user)))

    async def test_disabling_previews_during_request_rejects_late_response(self):
        from app import sync_preview_cache as cache
        from app.sync_study_preview import page

        task, _, _ = await self.setup_preview()
        prepared = cache.prepare(self.user, self.remote_user)
        with patch.dict(os.environ, self.remote_env):
            old_page = page(self.remote_user)
        disabled = await self.client.put(
            "/api/sync/study-previews/settings", json={"enabled": False}
        )
        self.assertEqual(disabled.status_code, 200)
        with self.assertRaises(HTTPException) as caught:
            cache.commit(self.user, self.remote_user, prepared["ticket"], old_page)
        self.assertEqual(caught.exception.status_code, 403)
        path = f"/api/sync/study-previews/cache/{task}"
        self.assertEqual((await self.client.get(path)).status_code, 403)
        enabled = await self.client.put(
            "/api/sync/study-previews/settings",
            json={"enabled": True, "acknowledge_offline_copy": True},
        )
        self.assertEqual(enabled.status_code, 200)
        self.assertEqual((await self.client.get(path)).status_code, 403)
        await run(self.user, self.remote_token, self.remote)
        self.assertEqual((await self.client.get(path)).status_code, 200)

    async def test_late_allowed_page_cannot_restore_a_newer_denial(self):
        from app import sync_preview_cache as cache
        from app.sync_study_preview import page

        task, document, _ = await self.setup_preview()
        prepared = cache.prepare(self.user, self.remote_user)
        with patch.dict(os.environ, self.remote_env):
            old_page = page(self.remote_user)
        with patch.dict(os.environ, self.remote_env), db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=0 WHERE user_id=? AND document_id=?",
                (self.remote_user, document),
            )
            changed(c, self.remote_user, "document.permission", document)
        result = await run(self.user, self.remote_token, self.remote)
        self.assertEqual(result["study_previews"]["status"], "complete")
        stale = cache.commit(self.user, self.remote_user, prepared["ticket"], old_page)
        self.assertEqual(stale["status"], "stale")
        self.assertIn(
            (await self.client.get(f"/api/sync/study-previews/cache/{task}")).status_code,
            (403, 404),
        )

    async def test_pending_task_change_hides_stale_preview_until_resynchronized(self):
        task, _, _ = await self.setup_preview()
        path = f"/api/sync/study-previews/cache/{task}"
        self.assertEqual((await self.client.get(path)).status_code, 200)
        edited = await self.client.patch(f"/api/tasks/{task}/status", json={"status": "completed"})
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual((await self.client.get(path)).status_code, 403)
        await run(self.user, self.remote_token, self.remote)
        self.assertEqual((await self.client.get(path)).status_code, 200)

    async def test_explicit_cache_clear_keeps_originals_and_other_accounts(self):
        task, document, _ = await self.setup_preview()
        other = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO sync_entities VALUES(?,?,?,?,?,?,?)",
                (other, "study_preview", str(uuid4()), 1, 1, "private other account", 0),
            )
        result = await self.client.put(
            "/api/sync/study-previews/settings", json={"enabled": False, "clear_cached": True}
        )
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["cleared"])
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM sync_entities WHERE user_id=? AND entity_type='study_preview'",
                    (self.user,),
                ).fetchone()["n"],
                0,
            )
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM sync_entities WHERE user_id=? AND entity_type='study_preview'",
                    (other,),
                ).fetchone()["n"],
                1,
            )
            self.assertIsNotNone(
                c.execute(
                    "SELECT id FROM tasks WHERE user_id=? AND id=?", (self.user, task)
                ).fetchone()
            )
            self.assertIsNotNone(
                c.execute(
                    "SELECT id FROM documents WHERE user_id=? AND id=?", (self.user, document)
                ).fetchone()
            )

    async def test_older_server_without_preview_capability_is_reported(self):
        from app.sync import PROTOCOL

        task, _, _ = await self.setup_preview()
        path = f"/api/sync/study-previews/cache/{task}"
        self.assertEqual((await self.client.get(path)).status_code, 200)
        paths = []

        def response(request):
            paths.append(request.url.path)
            if request.url.path == "/api/sync/identity":
                return httpx.Response(200, json={"user_id": self.remote_user, "protocol": PROTOCOL})
            if request.url.path == "/api/sync/pull":
                return httpx.Response(200, json={"items": [], "next_cursor": 0, "has_more": False})
            self.fail("Unexpected network request")

        result = await run(self.user, self.remote_token, httpx.MockTransport(response))
        self.assertEqual(result["study_previews"]["status"], "server_unsupported")
        self.assertFalse(result["has_more"])
        self.assertEqual(paths, ["/api/sync/identity", "/api/sync/pull"])
        self.assertEqual((await self.client.get(path)).status_code, 403)

    async def test_equal_revision_denial_cannot_be_overridden_by_stale_grant(self):
        from app import sync_preview_cache as cache
        from app.sync_study_preview import page

        task, _, resource = await self.setup_preview()
        prepared = cache.prepare(self.user, self.remote_user)
        with patch.dict(os.environ, self.remote_env):
            allowed = page(self.remote_user)
        next_revision = allowed["revision"] + 1
        denied = {
            "revision": next_revision,
            "items": [{"task_id": task, "resource_id": resource, "allowed": False}],
            "next_after": None,
            "has_more": False,
        }
        self.assertEqual(
            cache.commit(self.user, self.remote_user, prepared["ticket"], denied)["status"],
            "complete",
        )
        later = cache.prepare(self.user, self.remote_user)
        allowed["revision"] = next_revision
        allowed["items"][0]["provenance"]["policy_revision"] = next_revision
        self.assertEqual(
            cache.commit(self.user, self.remote_user, later["ticket"], allowed)["status"],
            "complete",
        )
        self.assertEqual(
            (await self.client.get(f"/api/sync/study-previews/cache/{task}")).status_code, 404
        )

    async def test_missing_explicit_authority_cannot_fall_back_to_local_document(self):
        task, document, _ = await self.setup_preview()
        path = f"/api/sync/study-previews/cache/{task}"
        self.assertEqual((await self.client.get(path)).status_code, 200)
        with db(write=True) as c:
            c.execute(
                "DELETE FROM origin_authorizations WHERE user_id=? AND origin_kind='document' AND origin_id=?",
                (self.user, document),
            )
            self.assertEqual(
                c.execute(
                    "SELECT ai_allowed FROM document_policy WHERE user_id=? AND document_id=?",
                    (self.user, document),
                ).fetchone()["ai_allowed"],
                1,
            )
        self.assertEqual((await self.client.get(path)).status_code, 403)

    async def test_preview_read_serializes_with_permission_disable(self):
        import asyncio
        import threading
        from unittest.mock import patch as mock_patch

        from app import sync_preview_cache as cache

        task, _, _ = await self.setup_preview()
        entered, release, started = threading.Event(), threading.Event(), threading.Event()
        original = cache._origins_state

        def hold(*args):
            entered.set()
            if not release.wait(3):
                raise AssertionError("Timed out waiting to finish preview read")
            return original(*args)

        def disable():
            started.set()
            return cache.configure(self.user, False, False)

        with mock_patch("app.sync_preview_cache._origins_state", side_effect=hold):
            reading = asyncio.create_task(asyncio.to_thread(cache.read, self.user, task))
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            disabling = asyncio.create_task(asyncio.to_thread(disable))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                await asyncio.sleep(0.05)
                self.assertFalse(disabling.done())
            finally:
                release.set()
            self.assertTrue((await reading)["offline_copy"])
            self.assertFalse((await disabling)["enabled"])
        with self.assertRaises(HTTPException) as denied:
            cache.read(self.user, task)
        self.assertEqual(denied.exception.status_code, 403)
