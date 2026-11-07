"""Sync transport revocation regressions on isolated SQLite nodes."""

import json
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.db import changed, db
from app.models import StudyPack
from app.provenance import add_origins, document_origin
from app.sync import run
from tests import test_offline as fixture


class LearningSyncTransport(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.Offline.asyncSetUp
    asyncTearDown = fixture.Offline.asyncTearDown
    task = fixture.Offline.task
    remote_request = fixture.Offline.remote_request

    async def test_sync_pull_never_discloses_generated_question_or_answer(self):
        task = await self.task()
        await run(self.user, self.remote_token, self.remote)
        document, resource = str(uuid4()), str(uuid4())
        secret = "Private generated question that must not leave after revocation"
        pack = StudyPack(
            title="Synthetic",
            summary="Synthetic",
            slides=[{"title": "Practice", "bullets": ["Synthetic"]}],
            drills=[
                {
                    "id": "q",
                    "question": secret,
                    "options": ["A", "B"],
                    "answer_index": 1,
                    "explanation": "B",
                }
            ],
        )
        with patch.dict(os.environ, self.remote_env), db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (document, self.remote_user, "source.txt", "txt", "{}", "source"),
            )
            c.execute(
                "INSERT INTO document_policy VALUES(?,?,1,NULL,NULL)", (self.remote_user, document)
            )
            c.execute(
                "INSERT INTO resources VALUES(?,?,?,?)",
                (resource, self.remote_user, task, pack.model_dump_json()),
            )
            add_origins(c, self.remote_user, "resource", resource, [document_origin(document)])
            changed(c, self.remote_user, "resources.ready", task)
        allowed = await self.remote_request("GET", "/api/sync/pull?after=0")
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertNotIn(secret, allowed.text)
        self.assertNotIn('"answer_index"', allowed.text)
        with patch.dict(os.environ, self.remote_env), db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=0 WHERE user_id=? AND document_id=?",
                (self.remote_user, document),
            )
            # A source-policy event forces a fresh snapshot of all derivations.
            changed(c, self.remote_user, "source.updated", str(uuid4()))
        denied = await self.remote_request("GET", "/api/sync/pull?after=0")
        self.assertIn(denied.status_code, (200, 403, 409, 503), denied.text)
        self.assertNotIn(secret, denied.text)
        self.assertNotIn('"answer_index"', denied.text)

        push = await self.remote_request(
            "POST",
            "/api/sync/push",
            json={
                "id": str(uuid4()),
                "entity_type": "resource",
                "entity_id": task,
                "base_version": 0,
                "payload": {},
                "deleted": False,
            },
        )
        self.assertEqual(push.status_code, 409)
        self.assertNotIn(secret, push.text)
        self.assertNotIn('"answer_index"', push.text)

    async def test_resource_outbox_is_retained_and_other_data_still_syncs(self):
        task, resource = await self.task(), str(uuid4())
        pack = StudyPack(
            title="Synthetic",
            summary="Summary",
            slides=[{"title": "Slide", "bullets": ["Topic"]}],
            drills=[
                {
                    "id": "q",
                    "question": "Private question",
                    "options": ["A", "B"],
                    "answer_index": 1,
                    "explanation": "B",
                }
            ],
        )
        with db(write=True) as c:
            c.execute(
                "INSERT INTO resources VALUES(?,?,?,?)",
                (resource, self.user, task, pack.model_dump_json()),
            )
            add_origins(
                c,
                self.user,
                "resource",
                resource,
                [{"kind": "user", "id": task, "scope": "source"}],
            )
            changed(c, self.user, "resources.ready", task)
        result = await run(self.user, self.remote_token, self.remote)
        self.assertEqual(result["pushed"], 1)
        status = (await self.client.get("/api/sync/status")).json()
        self.assertEqual(status["study_material_sync"], "disabled")
        self.assertEqual(status["learning_data_sync"], "not_supported")
        self.assertEqual(status["blocked_resource_pending"], 1)
        self.assertEqual((status["pending"], status["pending_total"]), (0, 1))
        with db(read_only=True) as c:
            self.assertIsNotNone(
                c.execute(
                    "SELECT id FROM resources WHERE user_id=? AND id=?", (self.user, resource)
                ).fetchone()
            )
            self.assertIsNotNone(
                c.execute(
                    "SELECT id FROM sync_outbox WHERE user_id=? AND entity_type='resource'",
                    (self.user,),
                ).fetchone()
            )
        with patch.dict(os.environ, self.remote_env), db(read_only=True) as c:
            self.assertIsNotNone(
                c.execute(
                    "SELECT id FROM tasks WHERE user_id=? AND id=?", (self.remote_user, task)
                ).fetchone()
            )
            self.assertIsNone(
                c.execute(
                    "SELECT id FROM resources WHERE user_id=? AND id=?",
                    (self.remote_user, resource),
                ).fetchone()
            )

    async def test_legacy_resource_conflict_cannot_disclose_content(self):
        secret = "private conflict answer"
        ident = str(uuid4())
        remote = {
            "entity_type": "resource",
            "entity_id": ident,
            "version": 1,
            "seq": 1,
            "deleted": False,
            "payload": {"content": secret},
        }
        with db(write=True) as c:
            c.execute(
                "INSERT INTO sync_conflicts VALUES(?,?,?,?)",
                (self.user, "resource", ident, json.dumps(remote)),
            )
        status = await self.client.get("/api/sync/status")
        self.assertEqual(status.status_code, 200)
        self.assertNotIn(secret, status.text)
        self.assertEqual(status.json()["conflicts"][0]["remote"], {"content_withheld": True})
        result = await self.client.post(
            "/api/sync/resolve",
            json={"entity_type": "resource", "entity_id": ident, "keep": "remote"},
        )
        self.assertEqual(result.status_code, 409)
        with db(read_only=True) as c:
            self.assertIsNotNone(
                c.execute(
                    "SELECT 1 FROM sync_conflicts WHERE user_id=? AND entity_type='resource'",
                    (self.user,),
                ).fetchone()
            )
