"""Learning transfers are additive, explicit and never restore linked text."""

import json
import unittest
from uuid import uuid4

from app.db import db
from app.learning_linked import LINKED_PROMPT
from tests import test_learning_review as fixture


class LearningTransfer(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.LearningReview.asyncSetUp
    asyncTearDown = fixture.LearningReview.asyncTearDown
    setup_card = fixture.LearningReview.setup_card

    async def test_preview_confirm_retry_and_ownership(self):
        _, topic, card, _ = await self.setup_card()
        with db(write=True) as c:
            ident = str(uuid4())
            c.execute(
                "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
                (ident, self.user, topic, "mistake", LINKED_PROMPT, "private", "private", 0, 0),
            )
            c.execute(
                "INSERT INTO learning_linked_cards VALUES(?,?,?,?,?)",
                (self.user, ident, self.task, str(uuid4()), "hash"),
            )
        rated = await self.client.post(
            f"/api/learning/cards/{card['id']}/review",
            json={"rating": "good", "expected_version": 1, "request_id": "transfer-review"},
        )
        self.assertEqual(rated.status_code, 200, rated.text)
        data = (await self.client.get("/api/learning/export")).content
        files = {"file": ("learning.json", data, "application/json")}
        response = await self.other_client.post("/api/learning/import/preview", files=files)
        self.assertEqual(response.status_code, 200, response.text)
        value = response.json()
        self.assertEqual(value["manual_cards"], 1)
        self.assertEqual(value["skipped_linked_cards"], 1)
        self.assertEqual(value["skipped_reviews"], 1)
        self.assertTrue(value["schedule_reset"])
        request = {
            "expected_hash": value["sha256"],
            "expected_revision": str(value["revision"]),
            "request_id": str(uuid4()),
            "confirm_import": "true",
        }
        absent = await self.other_client.post(
            "/api/learning/import",
            files=files,
            data={k: v for k, v in request.items() if k != "confirm_import"},
        )
        self.assertEqual(absent.status_code, 422)
        declined = await self.other_client.post(
            "/api/learning/import", files=files, data={**request, "confirm_import": "false"}
        )
        self.assertEqual(declined.status_code, 422)
        changed_file = await self.other_client.post(
            "/api/learning/import",
            files={"file": ("learning.json", data + b" ", "application/json")},
            data=request,
        )
        self.assertEqual(changed_file.status_code, 409)
        imported = await self.other_client.post("/api/learning/import", files=files, data=request)
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()["imported_manual_cards"], 1)
        self.assertFalse(imported.json()["replayed"])
        again = await self.other_client.post("/api/learning/import", files=files, data=request)
        self.assertEqual(again.status_code, 200, again.text)
        self.assertTrue(again.json()["replayed"])
        newer = data + b" "
        from hashlib import sha256

        conflict = await self.other_client.post(
            "/api/learning/import",
            files={"file": ("learning.json", newer, "application/json")},
            data={**request, "expected_hash": sha256(newer).hexdigest()},
        )
        self.assertEqual(conflict.status_code, 409)
        target = (await self.other_client.get("/api/learning/export")).json()
        self.assertEqual(len(target["cards"]), 1)
        self.assertEqual(target["cards"][0]["prompt"], "2 + 2?")
        self.assertEqual(target["reviews"], [])
        self.assertNotIn("private", json.dumps(target))
        self.assertNotEqual(target["cards"][0]["id"], card["id"])

    async def test_stale_preview_and_malformed_files_do_not_mutate(self):
        await self.setup_card()
        data = (await self.client.get("/api/learning/export")).content
        files = {"file": ("learning.json", data, "application/json")}
        preview = (await self.other_client.post("/api/learning/import/preview", files=files)).json()
        await self.other_client.post("/api/learning/subjects", json={"name": "New subject"})
        result = await self.other_client.post(
            "/api/learning/import",
            files=files,
            data={
                "expected_hash": preview["sha256"],
                "expected_revision": str(preview["revision"]),
                "request_id": str(uuid4()),
                "confirm_import": "true",
            },
        )
        self.assertEqual(result.status_code, 409)
        target = (await self.other_client.get("/api/learning/export")).json()
        self.assertEqual(target["cards"], [])
        self.assertEqual(len(target["subjects"]), 1)
        invalid = await self.other_client.post(
            "/api/learning/import/preview",
            files={"file": ("bad.json", b'{"version": NaN}', "application/json")},
        )
        self.assertEqual(invalid.status_code, 422)

    async def test_archived_cards_stay_archived_and_invalid_limits_are_rejected(self):
        _, _, card, _ = await self.setup_card()
        archived = await self.client.put(
            f"/api/learning/cards/{card['id']}/archive",
            json={"archived": True, "expected_version": 1},
        )
        self.assertEqual(archived.status_code, 200, archived.text)
        data = (await self.client.get("/api/learning/export")).content
        files = {"file": ("learning.json", data, "application/json")}
        value = (await self.other_client.post("/api/learning/import/preview", files=files)).json()
        self.assertEqual(value["archived_manual_cards"], 1)
        request = {
            "expected_hash": value["sha256"],
            "expected_revision": str(value["revision"]),
            "request_id": str(uuid4()),
            "confirm_import": "true",
        }
        from unittest.mock import patch

        with patch("app.learning_import.MAX_ROWS", 0):
            rejected = await self.other_client.post(
                "/api/learning/import", files=files, data=request
            )
        self.assertEqual(rejected.status_code, 422)
        result = await self.other_client.post("/api/learning/import", files=files, data=request)
        self.assertEqual(result.status_code, 200, result.text)
        target = (await self.other_client.get("/api/learning/export")).json()
        self.assertEqual(target["cards"][0]["archived"], 1)

    async def test_import_limit_failure_rolls_back_all_changes(self):
        await self.setup_card()
        await self.client.post("/api/learning/subjects", json={"name": "Physics"})
        data = (await self.client.get("/api/learning/export")).content
        with db(write=True) as c:
            for number in range(99):
                c.execute(
                    "INSERT INTO learning_subjects VALUES(?,?,?,?,1,0)",
                    (str(uuid4()), self.other, f"Existing {number}", f"existing {number}"),
                )
        files = {"file": ("learning.json", data, "application/json")}
        value = (await self.other_client.post("/api/learning/import/preview", files=files)).json()
        result = await self.other_client.post(
            "/api/learning/import",
            files=files,
            data={
                "expected_hash": value["sha256"],
                "expected_revision": str(value["revision"]),
                "request_id": str(uuid4()),
                "confirm_import": "true",
            },
        )
        self.assertEqual(result.status_code, 429)
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM learning_subjects WHERE user_id=?", (self.other,)
                ).fetchone()["n"],
                99,
            )
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM learning_cards WHERE user_id=?", (self.other,)
                ).fetchone()["n"],
                0,
            )
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM sync_receipts WHERE user_id=?", (self.other,)
                ).fetchone()["n"],
                0,
            )
