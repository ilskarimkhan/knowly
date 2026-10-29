"""Mini App signatures and private per-bot account binding."""

import hashlib
import hmac
import json
import time
import unittest
from urllib.parse import urlencode

from fastapi import HTTPException

from app.db import db
from app.miniapp import verify
from tests.test_calendar import CalendarFixture


def signed(token, uid=77, stamp=None):
    values = {
        "auth_date": str(int(time.time()) if stamp is None else stamp),
        "user": json.dumps({"id": uid}, separators=(",", ":")),
    }
    data = "\n".join(k + "=" + v for k, v in sorted(values.items()))
    key = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    values["hash"] = hmac.new(key, data.encode(), hashlib.sha256).hexdigest()
    return urlencode(values)


class MiniSignatures(unittest.TestCase):
    def test_valid_expired_tampered_and_duplicate(self):
        token = "123:synthetic"
        valid = signed(token, stamp=1000)
        self.assertEqual(verify(valid, token, now=1001), "77")
        for data, now in (
            (valid, 5000),
            (valid + "&user=x", 1001),
            (valid.replace("77", "88"), 1001),
            (valid, 999),
        ):
            with self.assertRaises(HTTPException):
                verify(data, token, now=now)


class MiniAccount(CalendarFixture):
    async def test_card_creation_is_idempotent(self):
        from app.security import encrypt

        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
        url = "/mini/" + self.bot + "/card/create"
        body = {
            "init_data": signed("123:synthetic"),
            "subject": "Математика",
            "topic": "Суммы",
            "prompt": "2+2?",
            "answer": "4",
            "request_id": "once",
        }
        first = await self.client.post(url, json=body)
        self.assertEqual(first.status_code, 200, first.text)
        second = await self.client.post(url, json=body)
        self.assertEqual(first.json()["id"], second.json()["id"])
        body["answer"] = "5"
        self.assertEqual((await self.client.post(url, json=body)).status_code, 409)

    async def test_settings_require_explicit_consent_and_allow_revocation(self):
        from app.security import encrypt

        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
        url, token = "/mini/" + self.bot, signed("123:synthetic")
        body = {"init_data": token, "enabled": True, "confirms_data_processing": False}
        self.assertEqual(
            (await self.client.post(url + "/settings/consent", json=body)).status_code, 422
        )
        body["confirms_data_processing"] = True
        enabled = await self.client.post(url + "/settings/consent", json=body)
        self.assertEqual(enabled.status_code, 200, enabled.text)
        settings = (await self.client.post(url + "/settings", json={"init_data": token})).json()
        self.assertIn("chat", settings["grants"])
        self.assertEqual(
            (
                await self.client.post(
                    url + "/settings/consent",
                    json={"init_data": token, "enabled": False, "confirms_data_processing": False},
                )
            ).status_code,
            200,
        )
        self.assertEqual(
            (await self.client.post(url + "/settings", json={"init_data": token})).json()["grants"],
            {},
        )
        enabled = await self.client.post(
            url + "/settings/reminder",
            json={"init_data": token, "enabled": True, "expected_version": 0},
        )
        self.assertEqual(enabled.status_code, 200, enabled.text)
        self.assertEqual(
            (
                await self.client.post(
                    url + "/settings/reminder",
                    json={"init_data": token, "enabled": True, "expected_version": 0},
                )
            ).status_code,
            409,
        )
        disabled = await self.client.post(
            url + "/settings/reminder",
            json={"init_data": token, "enabled": False, "expected_version": 1},
        )
        self.assertEqual(disabled.status_code, 200, disabled.text)

    async def test_proposal_preview_and_explicit_apply(self):
        from uuid import uuid4

        from app.security import encrypt

        ident = str(uuid4())
        action = {
            "tool": "create_task",
            "task": {
                "title": "Geometry",
                "duration_minutes": 30,
                "deadline": "2030-01-12T12:00:00Z",
            },
        }
        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
            from app.db import revision

            base = revision(c, self.user)
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                (
                    ident,
                    self.user,
                    base,
                    json.dumps(
                        {"actions": [action], "context_documents": [], "context_origins": []}
                    ),
                    "pending",
                ),
            )
        url = "/mini/" + self.bot
        token = signed("123:synthetic")
        result = await self.client.post(url + "/proposals", json={"init_data": token})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["items"][0]["proposal_id"], ident)
        edit = await self.client.post(
            url + "/proposal/edit",
            json={
                "init_data": token,
                "proposal_id": ident,
                "expected_version": 0,
                "index": 0,
                "duration_minutes": 35,
            },
        )
        self.assertEqual(edit.status_code, 200, edit.text)
        self.assertEqual(edit.json()["version"], 1)
        body = {"init_data": token, "proposal_id": ident, "expected_version": 1, "indices": [0]}
        applied = await self.client.post(url + "/proposal/apply", json=body)
        self.assertEqual(applied.status_code, 200, applied.text)
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM tasks WHERE user_id=? AND title=?",
                    (self.user, "Geometry"),
                ).fetchone()["n"],
                1,
            )

    async def test_actions_are_account_bound_and_idempotent(self):
        from app.security import encrypt

        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
        url = "/mini/" + self.bot
        token = signed("123:synthetic")
        state = (await self.client.post(url + "/data", json={"init_data": token})).json()
        body = {
            "init_data": token,
            "task_id": self.task,
            "expected_revision": state["revision"],
            "request_id": "mini-action-1",
        }
        first = await self.client.post(url + "/task/complete", json=body)
        self.assertEqual(first.status_code, 200, first.text)
        repeat = await self.client.post(url + "/task/complete", json=body)
        self.assertEqual(repeat.status_code, 200, repeat.text)
        self.assertEqual(first.json()["action_id"], repeat.json()["action_id"])
        with db(write=True) as c:
            c.execute(
                "UPDATE source_options SET enabled=0 WHERE user_id=? AND source_id=?",
                (self.user, self.bot),
            )
        self.assertEqual(
            (await self.client.post(url + "/task/complete", json=body)).status_code, 403
        )

    async def test_card_review_and_plan(self):
        from app import learning
        from app.api_review import Card
        from app.security import encrypt

        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
        subject = learning.create_subject(self.user, "Math")["id"]
        topic = learning.create_topic(self.user, subject, "Sums")["id"]
        card = learning.create_card(
            self.user, Card(topic_id=topic, kind="mistake", prompt="2+2?", answer="4")
        )
        url = "/mini/" + self.bot
        token = signed("123:synthetic")
        state = (await self.client.post(url + "/data", json={"init_data": token})).json()
        self.assertNotIn("answer", state["cards"][0])
        revealed = await self.client.post(
            url + "/card", json={"init_data": token, "card_id": card["id"]}
        )
        self.assertEqual(revealed.json()["answer"], "4")
        body = {
            "init_data": token,
            "card_id": card["id"],
            "expected_version": 1,
            "rating": "good",
            "request_id": "review-1",
        }
        first = await self.client.post(url + "/card/review", json=body)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(
            (await self.client.post(url + "/card/review", json=body)).json(), first.json()
        )
        plan = await self.client.post(url + "/plan", json={"init_data": token})
        self.assertEqual(plan.status_code, 200, plan.text)
        self.assertEqual(len(plan.json()["days"]), 7)

    async def test_owner_scope_and_revocation(self):
        from app.security import encrypt

        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
        url = "/mini/" + self.bot + "/data"
        result = await self.client.post(url, json={"init_data": signed("123:synthetic")})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["tasks"][0]["title"], "Algebra")
        self.assertEqual(result.headers["cache-control"], "private, no-store")
        self.assertEqual(
            (
                await self.client.post(url, json={"init_data": signed("123:synthetic", uid=78)})
            ).status_code,
            403,
        )
        self.assertEqual(
            (await self.client.post(url, json={"init_data": signed("wrong-token")})).status_code,
            401,
        )
        with db(write=True) as c:
            c.execute(
                "UPDATE source_options SET enabled=0 WHERE user_id=? AND source_id=?",
                (self.user, self.bot),
            )
        self.assertEqual(
            (await self.client.post(url, json={"init_data": signed("123:synthetic")})).status_code,
            403,
        )
