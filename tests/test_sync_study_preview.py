"""Security and pagination tests for sync previews on disposable SQLite."""

import json
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.db import db
from app.main import app
from app.models import Task
from app.provenance import add_origins, document_origin, retire_origin
from app.service import add_task
from app.sync import PROTOCOL
from app.sync_study_preview import page
from tests import test_stage1_privacy as privacy_fixture
from tests import test_study_station as study_fixture


class SyncStudyPreviewServer(unittest.IsolatedAsyncioTestCase):
    asyncTearDown = study_fixture.StudyStation.asyncTearDown
    make_document = study_fixture.StudyStation.make_document

    async def asyncSetUp(self):
        await study_fixture.StudyStation.asyncSetUp(self)
        # A standalone document has no messenger channel dependency.
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET source_id=NULL,channel_id=NULL WHERE user_id=? AND document_id=?",
                (self.user, self.document),
            )

    def page(self, user=None, after=None, limit=10):
        with patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}):
            return page(user or self.user, after, limit)

    def create_pack(self, user):
        with db(write=True) as c:
            task = add_task(
                c,
                user,
                Task(title="Synthetic", duration_minutes=30, deadline="2030-01-10T18:00:00Z"),
            )
            resource = str(uuid4())
            c.execute(
                "INSERT INTO resources VALUES(?,?,?,?)",
                (resource, user, task, self.pack.model_dump_json()),
            )
            add_origins(
                c,
                user,
                "resource",
                resource,
                [{"kind": "user", "id": task, "scope": "source"}],
            )
        return task, resource

    async def test_local_mode_is_rechecked_before_reading_preview(self):
        with db(write=True) as c:
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET mode=excluded.mode",
                (self.user, "local", "adult", "KZ"),
            )
        with self.assertRaises(HTTPException) as error:
            self.page()
        self.assertEqual(error.exception.status_code, 403)
        self.assertEqual(error.exception.detail["code"], "OFFLINE_MODE")

    async def test_preview_hides_keys_checks_owner_and_stops_on_document_revoke(self):
        foreign_task, _ = self.create_pack(self.other)
        result = self.page()
        self.assertEqual(len(result["items"]), 1)
        item = result["items"][0]
        self.assertEqual(item["task_id"], self.task)
        self.assertTrue(item["allowed"])
        self.assertEqual(item["content"]["drills"][0]["question"], "2+2?")
        self.assertNotIn("answer_index", json.dumps(result))
        self.assertNotIn("explanation", json.dumps(result))
        self.assertNotIn(foreign_task, json.dumps(result))
        self.assertTrue(item["provenance"]["origins"])
        self.assertTrue(all(origin["allowed"] is True for origin in item["provenance"]["origins"]))
        privacy_fixture.Stage1Privacy.revoke(self)
        denied = self.page()["items"][0]
        self.assertEqual(
            denied, {"task_id": self.task, "resource_id": self.resource, "allowed": False}
        )
        self.assertNotIn("2+2?", json.dumps(denied))
        self.assertNotIn("answer_index", json.dumps(denied))
        other = self.page(self.other)
        self.assertEqual([item["task_id"] for item in other["items"]], [foreign_task])
        self.assertNotIn(self.task, json.dumps(other))

    async def test_retired_and_evidence_denials_never_return_content(self):
        evidence = self.make_document(self.user)
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET source_id=NULL,channel_id=NULL WHERE user_id=? AND document_id=?",
                (self.user, evidence),
            )
            c.execute(
                "INSERT INTO task_evidence VALUES(?,?,?,?,?,?,?)",
                (self.task, self.user, evidence, str(uuid4()), "private quote", "page 1", "[]"),
            )
        item = self.page()["items"][0]
        self.assertTrue(item["allowed"])
        self.assertIn(
            document_origin(evidence),
            [
                {k: origin[k] for k in ("kind", "id", "scope")}
                for origin in item["provenance"]["origins"]
            ],
        )
        privacy_fixture.Stage1Privacy.revoke(self, evidence)
        self.assertEqual(set(self.page()["items"][0]), {"task_id", "resource_id", "allowed"})
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=1 WHERE user_id=? AND document_id=?",
                (self.user, evidence),
            )
            retire_origin(c, self.user, "resource", self.resource)
        item = self.page()["items"][0]
        self.assertFalse(item["allowed"])
        self.assertNotIn("content", item)

    async def test_message_derived_material_is_not_sent_even_when_authorized(self):
        message = str(uuid4())
        with db(write=True) as c:
            source = c.execute(
                "SELECT id FROM sources WHERE user_id=? LIMIT 1", (self.user,)
            ).fetchone()["id"]
            c.execute(
                "UPDATE document_policy SET source_id=?,channel_id='77' WHERE user_id=? AND document_id=?",
                (source, self.user, self.document),
            )
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (message, self.user, source, message, "private message"),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (message, self.user, "77", message, "2026-01-01T00:00:00Z", "agent"),
            )
            add_origins(
                c,
                self.user,
                "resource",
                self.resource,
                [{"kind": "message", "id": message, "scope": "agent"}],
            )
        with patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}), db(read_only=True) as c:
            from app.study_station import load

            station = load(c, self.user, self.task, self.resource)
            self.assertIn("message", {origin["kind"] for origin in station["origins"]})
        item = self.page()["items"][0]
        self.assertEqual(
            item, {"task_id": self.task, "resource_id": self.resource, "allowed": False}
        )
        self.assertNotIn("2+2?", json.dumps(item))

    async def test_document_with_messenger_dependency_is_not_cached(self):
        with db(write=True) as c:
            source = c.execute(
                "SELECT id FROM sources WHERE user_id=? LIMIT 1", (self.user,)
            ).fetchone()["id"]
            c.execute(
                "UPDATE document_policy SET source_id=?,channel_id='77' WHERE user_id=? AND document_id=?",
                (source, self.user, self.document),
            )
        with patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}), db(read_only=True) as c:
            from app.study_station import load

            self.assertEqual(load(c, self.user, self.task, self.resource)["pack"].title, "Algebra")
        item = self.page()["items"][0]
        self.assertEqual(
            item, {"task_id": self.task, "resource_id": self.resource, "allowed": False}
        )
        self.assertNotIn("2+2?", json.dumps(item))

    async def test_keyset_pagination_and_invalid_cursors(self):
        expected = [self.task] + [self.create_pack(self.user)[0] for _ in range(12)]
        self.create_pack(self.other)
        found, after = [], None
        while True:
            result = self.page(after=after, limit=3)
            self.assertLessEqual(len(result["items"]), 3)
            self.assertNotIn("answer_index", json.dumps(result))
            found.extend(item["task_id"] for item in result["items"])
            if not result["has_more"]:
                self.assertIsNone(result["next_after"])
                break
            after = result["next_after"]
            self.assertEqual(after, result["items"][-1]["task_id"])
        self.assertEqual(found, sorted(expected))
        self.assertEqual(len(found), len(set(found)))
        for invalid in ("bad", "", "../other"):
            with self.subTest(cursor=invalid), self.assertRaises(HTTPException):
                self.page(after=invalid)
        for invalid in (0, 11, True):
            with self.subTest(limit=invalid), self.assertRaises(HTTPException):
                self.page(limit=invalid)

    async def test_oversized_or_corrupt_material_is_withheld_without_stalling(self):
        with db(write=True) as c:
            c.execute(
                "UPDATE resources SET content=? WHERE user_id=? AND id=?",
                ("x" * (2 * 1024 * 1024 + 1), self.user, self.resource),
            )
        result = self.page(limit=1)
        self.assertEqual(result["items"][0]["allowed"], False)
        self.assertEqual(set(result["items"][0]), {"task_id", "resource_id", "allowed"})
        with db(write=True) as c:
            c.execute(
                "UPDATE resources SET content='{}' WHERE user_id=? AND id=?",
                (self.user, self.resource),
            )
        self.assertFalse(self.page()["items"][0]["allowed"])

    async def test_api_requires_auth_and_matching_protocol(self):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("test-" + self.user, 12345)),
            base_url="http://test",
        ) as client:
            with patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}):
                no_auth = await client.get("/api/sync/study-previews")
                self.assertEqual(no_auth.status_code, 401)
                auth = {"Authorization": "Bearer " + self.user}
                old = await client.get(
                    "/api/sync/study-previews",
                    headers={**auth, "X-Knowly-Sync-Protocol": "3"},
                )
                self.assertEqual(old.status_code, 409)
                self.assertNotIn("2+2?", old.text)
                response = await client.get(
                    "/api/sync/study-previews",
                    headers={**auth, "X-Knowly-Sync-Protocol": str(PROTOCOL)},
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers["cache-control"], "private, no-store")
                self.assertNotIn("answer_index", response.text)
                foreign = await client.get(
                    "/api/sync/study-previews",
                    headers={
                        "Authorization": "Bearer " + self.other,
                        "X-Knowly-Sync-Protocol": str(PROTOCOL),
                    },
                )
                self.assertEqual(foreign.status_code, 200)
                self.assertEqual(foreign.json()["items"], [])


if __name__ == "__main__":
    unittest.main()
