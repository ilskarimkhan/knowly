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
