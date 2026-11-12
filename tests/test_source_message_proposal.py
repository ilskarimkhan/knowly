"""A reviewed source message can create only a confirmed, evidence-backed proposal."""

import json
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.db import db
from tests import test_source_message_qa as fixtures
from tests.test_miniapp import signed


class SourceMessageProposal(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.SourceMessageQATests.asyncSetUp
    asyncTearDown = fixtures.SourceMessageQATests.asyncTearDown
    source = fixtures.SourceMessageQATests.source
    insert = fixtures.SourceMessageQATests.insert
    preview = fixtures.SourceMessageQATests.preview

    async def body(self):
        response = await self.preview()
        self.assertEqual(response.status_code, 200, response.text)
        return {
            "init_data": self.init,
            "message_id": self.message,
            "review_token": response.json()["review_token"],
            "request_id": str(uuid4()),
            "title": "Сдать алгебру",
            "quote": "сдать алгебру в пятницу",
            "confirms_rights": True,
        }

    async def make(self, body):
        return await self.client.post(self.base + "/source-message/proposal", json=body)

    async def test_manual_proposal_to_confirmed_task_with_source(self):
        body = await self.body()
        with patch("app.source_message_qa.ai.generate", AsyncMock()) as model:
            created = await self.make(body)
            self.assertEqual(created.status_code, 200, created.text)
            self.assertEqual(created.headers["cache-control"], "private, no-store")
            self.assertFalse(created.json()["reused"])
            replay = await self.make(body)
            self.assertEqual(replay.json()["proposal_id"], created.json()["proposal_id"])
            self.assertTrue(replay.json()["reused"])
            conflict = await self.make({**body, "title": "Другое задание"})
            self.assertEqual(conflict.status_code, 409)
            model.assert_not_awaited()
        ident = created.json()["proposal_id"]
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM tasks WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )
        listed = await self.client.post(
            self.base + "/proposals", json={"init_data": self.init, "proposal_id": ident}
        )
        self.assertEqual(listed.status_code, 200, listed.text)
        item = listed.json()["items"][0]
        self.assertEqual(item["actions"][0]["evidence"], body["quote"])
        self.assertEqual(set(item["issues"][0]), {"deadline", "duration_minutes"})
        apply = {
            "init_data": self.init,
            "proposal_id": ident,
            "expected_version": item["version"],
            "indices": [0],
            "review_token": item["review_tokens"][0],
        }
        self.assertEqual(
            (await self.client.post(self.base + "/proposal/apply", json=apply)).status_code, 422
        )
        edited = await self.client.post(
            self.base + "/proposal/edit",
            json={
                "init_data": self.init,
                "proposal_id": ident,
                "expected_version": item["version"],
                "index": 0,
                "duration_minutes": 30,
                "deadline": "2030-11-14T13:00:00Z",
            },
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        item = edited.json()
        apply.update(expected_version=item["version"], review_token=item["review_tokens"][0])
        result = await self.client.post(self.base + "/proposal/apply", json=apply)
        self.assertEqual(result.status_code, 200, result.text)
        with db() as c:
            task = c.execute(
                "SELECT t.id,t.title,d.status FROM tasks t JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id WHERE t.user_id=?",
                (self.user,),
            ).fetchone()
            self.assertEqual((task["title"], task["status"]), (body["title"], "scheduled"))
            evidence = c.execute(
                "SELECT message_id,quote FROM source_task_evidence WHERE task_id=? AND user_id=?",
                (task["id"], self.user),
            ).fetchone()
            self.assertEqual(
                (evidence["message_id"], evidence["quote"]), (self.message, body["quote"])
            )
        repeat = await self.client.post(self.base + "/proposal/apply", json=apply)
        self.assertEqual(repeat.status_code, 200, repeat.text)
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM tasks WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                1,
            )

    async def test_requires_current_authorized_message_rights_and_exact_quote(self):
        body = await self.body()
        for changed in (
            {"confirms_rights": False},
            {"confirms_rights": 1},
            {"quote": "сдать к среде"},
            {"title": "   "},
        ):
            response = await self.make({**body, **changed})
            self.assertEqual(response.status_code, 422, response.text)
        denied = await self.make({**body, "init_data": signed("123:test-token", uid=88)})
        self.assertIn(denied.status_code, (401, 403))
        with db(write=True) as c:
            c.execute(
                "UPDATE messages SET text=? WHERE id=?",
                ("Преподаватель отменил задание", self.message),
            )
        self.assertEqual((await self.make(body)).status_code, 409)
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM proposals WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )

    async def test_revocation_blocks_creation_and_later_application(self):
        body = await self.body()
        created = await self.make(body)
        self.assertEqual(created.status_code, 200, created.text)
        ident = created.json()["proposal_id"]
        item = (
            await self.client.post(
                self.base + "/proposals", json={"init_data": self.init, "proposal_id": ident}
            )
        ).json()["items"][0]
        edited = await self.client.post(
            self.base + "/proposal/edit",
            json={
                "init_data": self.init,
                "proposal_id": ident,
                "expected_version": 0,
                "index": 0,
                "duration_minutes": 30,
                "deadline": "2030-11-14T13:00:00Z",
            },
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        item = edited.json()
        with db(write=True) as c:
            c.execute("UPDATE sources SET channels=? WHERE id=?", (json.dumps(["77"]), self.bot))
        self.assertEqual((await self.make({**body, "request_id": str(uuid4())})).status_code, 403)
        self.assertEqual(
            (
                await self.client.post(
                    self.base + "/proposals", json={"init_data": self.init, "proposal_id": ident}
                )
            ).json()["items"],
            [],
        )
        applied = await self.client.post(
            self.base + "/proposal/apply",
            json={
                "init_data": self.init,
                "proposal_id": ident,
                "expected_version": item["version"],
                "indices": [0],
                "review_token": item["review_tokens"][0],
            },
        )
        self.assertEqual(applied.status_code, 403, applied.text)

    async def test_targeted_proposal_is_accessible_beyond_first_twenty(self):
        body = await self.body()
        with db(write=True) as c:
            for i in range(25):
                ident = f"00000000-0000-0000-0000-{i:012d}"
                c.execute(
                    "INSERT INTO proposals VALUES(?,?,?,?,?)",
                    (
                        ident,
                        self.user,
                        0,
                        json.dumps({"actions": [], "context_origins": [], "context_documents": []}),
                        "pending",
                    ),
                )
        created = await self.make(body)
        self.assertEqual(created.status_code, 200, created.text)
        ident = created.json()["proposal_id"]
        ordinary = await self.client.post(self.base + "/proposals", json={"init_data": self.init})
        self.assertNotIn(ident, [item["proposal_id"] for item in ordinary.json()["items"]])
        selected = await self.client.post(
            self.base + "/proposals", json={"init_data": self.init, "proposal_id": ident}
        )
        self.assertEqual([item["proposal_id"] for item in selected.json()["items"]], [ident])

    async def test_existing_direct_request_data_call_stays_compatible(self):
        from app.miniapp import RequestData, proposals

        response = await proposals(self.bot, RequestData(init_data=self.init))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.body)["items"], [])

    async def test_similar_existing_task_requires_explicit_duplicate_review(self):
        from app.models import Task
        from app.service import add_task

        with db(write=True) as c:
            add_task(
                c,
                self.user,
                Task(title="Сдать алгебру", duration_minutes=30, deadline="2030-11-14T13:00:00Z"),
            )
        created = await self.make(await self.body())
        self.assertEqual(created.status_code, 200, created.text)
        ident = created.json()["proposal_id"]
        edited = await self.client.post(
            self.base + "/proposal/edit",
            json={
                "init_data": self.init,
                "proposal_id": ident,
                "expected_version": 0,
                "index": 0,
                "duration_minutes": 30,
                "deadline": "2030-11-14T13:00:00Z",
            },
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        item = edited.json()
        self.assertTrue(item["duplicate_suggestions"])
        payload = {
            "init_data": self.init,
            "proposal_id": ident,
            "expected_version": item["version"],
            "indices": [0],
            "review_token": item["review_tokens"][0],
        }
        self.assertEqual(
            (await self.client.post(self.base + "/proposal/apply", json=payload)).status_code, 409
        )
        self.assertEqual(
            (
                await self.client.post(
                    self.base + "/proposal/apply", json={**payload, "acknowledge_duplicates": True}
                )
            ).status_code,
            200,
        )

    async def test_changed_source_cannot_be_applied_after_review(self):
        created = await self.make(await self.body())
        ident = created.json()["proposal_id"]
        edited = await self.client.post(
            self.base + "/proposal/edit",
            json={
                "init_data": self.init,
                "proposal_id": ident,
                "expected_version": 0,
                "index": 0,
                "duration_minutes": 30,
                "deadline": "2030-11-14T13:00:00Z",
            },
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        item = edited.json()
        with db(write=True) as c:
            c.execute("UPDATE messages SET text=? WHERE id=?", ("Отменено", self.message))
        response = await self.client.post(
            self.base + "/proposal/apply",
            json={
                "init_data": self.init,
                "proposal_id": ident,
                "expected_version": item["version"],
                "indices": [0],
                "review_token": item["review_tokens"][0],
            },
        )
        self.assertEqual(response.status_code, 409, response.text)
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM tasks WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )
