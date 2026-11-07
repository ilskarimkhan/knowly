"""Bounded preview scan behavior on isolated device and server databases."""

import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.db import changed, db
from app.models import StudyPack
from app.provenance import add_origins
from app.sync import run
from tests import test_offline as fixture


class PreviewPagination(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.Offline.asyncSetUp
    asyncTearDown = fixture.Offline.asyncTearDown
    task = fixture.Offline.task

    async def test_pages_complete_before_first_read_and_remove_deleted_previews(self):
        tasks = [await self.task() for _ in range(11)]
        await run(self.user, self.remote_token, self.remote)
        pack = StudyPack(
            title="Synthetic",
            summary="Summary",
            slides=[{"title": "T", "bullets": ["B"]}],
            drills=[
                {
                    "id": "q",
                    "question": "Q?",
                    "options": ["A", "B"],
                    "answer_index": 1,
                    "explanation": "B",
                }
            ],
        )
        with patch.dict(os.environ, self.remote_env), db(write=True) as c:
            for task in tasks:
                resource = str(uuid4())
                c.execute(
                    "INSERT INTO resources VALUES(?,?,?,?)",
                    (resource, self.remote_user, task, pack.model_dump_json()),
                )
                add_origins(
                    c,
                    self.remote_user,
                    "resource",
                    resource,
                    [{"kind": "user", "id": task, "scope": "source"}],
                )
                changed(c, self.remote_user, "resources.ready", task)
        enabled = await self.client.put(
            "/api/sync/study-previews/settings",
            json={"enabled": True, "acknowledge_offline_copy": True},
        )
        self.assertEqual(enabled.status_code, 200)
        first = await run(self.user, self.remote_token, self.remote)
        self.assertEqual(first["study_previews"]["status"], "applied")
        self.assertTrue(first["has_more"])
        self.assertEqual(
            (await self.client.get(f"/api/sync/study-previews/cache/{tasks[0]}")).status_code, 403
        )
        second = await run(self.user, self.remote_token, self.remote)
        self.assertEqual(second["study_previews"]["status"], "complete")
        self.assertEqual(
            (await self.client.get(f"/api/sync/study-previews/cache/{tasks[0]}")).status_code, 200
        )
        with patch.dict(os.environ, self.remote_env), db(write=True) as c:
            c.execute(
                "DELETE FROM resources WHERE user_id=? AND task_id=?", (self.remote_user, tasks[0])
            )
            changed(c, self.remote_user, "resources.deleted", tasks[0])
        # A complete consistent scan, not the first page alone, removes unseen previews.
        for _ in range(5):
            result = await run(self.user, self.remote_token, self.remote)
            if not result["study_previews"]["has_more"]:
                break
        else:
            self.fail("Preview scan did not finish")
        self.assertEqual(
            (await self.client.get(f"/api/sync/study-previews/cache/{tasks[0]}")).status_code, 404
        )
