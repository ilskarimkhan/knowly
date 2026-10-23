import asyncio
import hashlib
import os
import tempfile
import unittest
from datetime import date, timedelta

import httpx

from app.main import app, db


class TestClient:
    def __init__(self, app):
        self.app = app

    def request(self, method, url, **kwargs):
        async def run():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app), base_url="http://test"
            ) as client:
                return await client.request(method, url, **kwargs)

        return asyncio.run(run())

    def get(self, url, **kwargs):
        return self.request("GET", url, **kwargs)

    def post(self, url, **kwargs):
        return self.request("POST", url, **kwargs)

    def put(self, url, **kwargs):
        return self.request("PUT", url, **kwargs)


class Flow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["KNOWLY_DB"] = self.tmp.name + "/test.db"
        self.client = TestClient(app)
        with db() as c:
            for user in ("alice", "bob"):
                c.execute(
                    "INSERT INTO users VALUES(?,?)",
                    (user, hashlib.sha256(user.encode()).hexdigest()),
                )
        self.headers = {"Authorization": "Bearer alice"}

    def tearDown(self):
        self.tmp.cleanup()
        os.environ.pop("KNOWLY_DB")

    def test_auth(self):
        self.assertEqual(self.client.get("/api/plan/today").status_code, 401)

    def test_privacy_and_deduplication(self):
        source = self.client.post(
            "/api/sources",
            headers=self.headers,
            json={"platform": "telegram", "allowed_channels": ["school"]},
        ).json()["id"]
        url = f"/api/sources/{source}/messages"
        payload = {"event_id": "1", "channel_id": "private", "text": "private secret"}
        self.assertEqual(
            self.client.post(url, headers=self.headers, json=payload).json()["status"], "discarded"
        )
        with db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM messages").fetchone()[0], 0)
        payload.update(channel_id="school", text="Write a@school.edu or +7 777 123 4567")
        first = self.client.post(url, headers=self.headers, json=payload).json()
        self.assertEqual(
            self.client.post(url, headers=self.headers, json=payload).json()["id"], first["id"]
        )
        with db() as c:
            text = c.execute("SELECT text FROM messages").fetchone()[0]
            self.assertNotIn("school.edu", text)
            self.assertNotIn("777", text)
        self.assertEqual(
            self.client.post(
                url, headers={"Authorization": "Bearer bob"}, json=payload
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                "/api/tasks",
                headers={"Authorization": "Bearer bob"},
                json={
                    "title": "x",
                    "duration_minutes": 30,
                    "deadline": "2030-01-01T00:00:00Z",
                    "message_id": first["id"],
                },
            ).status_code,
            404,
        )

    def test_plan_capacity_deadlines_and_repeatability(self):
        day = date.today() + timedelta(days=5)
        schedule = {
            "timezone": "Asia/Qyzylorda",
            "available_windows": [{"weekday": day.weekday(), "start": "16:00", "end": "17:00"}],
        }
        self.assertEqual(
            self.client.put("/api/timetable", headers=self.headers, json=schedule).status_code, 200
        )
        for i in range(3):
            response = self.client.post(
                "/api/tasks",
                headers=self.headers,
                json={"title": str(i), "duration_minutes": 30, "deadline": f"{day}T18:00:00+05:00"},
            )
            self.assertEqual(response.status_code, 201)
        url = f"/api/plan/today?plan_date={day}"
        result = self.client.get(url, headers=self.headers).json()
        self.assertEqual(len(result["steps"]), 2)
        self.assertEqual(len(result["unscheduled"]), 1)
        self.assertEqual(result["steps"][0]["end"], result["steps"][1]["start"])
        self.assertEqual(result, self.client.get(url, headers=self.headers).json())
        self.assertEqual(
            self.client.get(url, headers={"Authorization": "Bearer bob"}).status_code, 409
        )

    def test_invalid_schedule_and_naive_deadline(self):
        self.assertEqual(
            self.client.put(
                "/api/timetable",
                headers=self.headers,
                json={"timezone": "invalid", "available_windows": []},
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                "/api/tasks",
                headers=self.headers,
                json={"title": "x", "duration_minutes": 30, "deadline": "2030-01-01T12:00:00"},
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.put(
                "/api/timetable",
                headers=self.headers,
                json={
                    "available_windows": [
                        {"weekday": 0, "start": "16:00", "end": "18:00"},
                        {"weekday": 0, "start": "17:00", "end": "19:00"},
                    ]
                },
            ).status_code,
            422,
        )


if __name__ == "__main__":
    unittest.main()
