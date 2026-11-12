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
    async def test_uncertain_teacher_update_requires_correction_then_confirmation(self):
        from uuid import uuid4

        from app.db import revision
        from app.security import encrypt

        ident = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
            base = revision(c, self.user)
            action = {
                "tool": "update_task",
                "task_id": self.task,
                "evidence": "Срок перенесён",
                "uncertain_fields": ["deadline"],
            }
            envelope = {
                "actions": [action],
                "context_documents": [],
                "context_origins": [{"kind": "user", "id": self.task, "scope": "source"}],
            }
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                (ident, self.user, base, json.dumps(envelope), "pending"),
            )
        url, token = "/mini/" + self.bot, signed("123:synthetic")
        listed = await self.client.post(url + "/proposals", json={"init_data": token})
        self.assertEqual(listed.status_code, 200, listed.text)
        item = next(item for item in listed.json()["items"] if item["proposal_id"] == ident)
        self.assertEqual(item["issues"], [["deadline"]])
        self.assertEqual(item["action_targets"][0]["title"], "Algebra")
        body = {
            "init_data": token,
            "proposal_id": ident,
            "expected_version": item["version"],
            "indices": [0],
            "review_token": item["review_tokens"][0],
        }
        blocked = await self.client.post(url + "/proposal/apply", json=body)
        self.assertEqual(blocked.status_code, 422, blocked.text)
        edited = await self.client.post(
            url + "/proposal/edit",
            json={
                "init_data": token,
                "proposal_id": ident,
                "expected_version": item["version"],
                "index": 0,
                "deadline": "2031-01-02T10:00:00Z",
            },
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["issues"], [[]])
        body["expected_version"] = edited.json()["version"]
        body["review_token"] = edited.json()["review_tokens"][0]
        applied = await self.client.post(url + "/proposal/apply", json=body)
        self.assertEqual(applied.status_code, 200, applied.text)
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT deadline FROM tasks WHERE user_id=? AND id=?", (self.user, self.task)
                ).fetchone()["deadline"],
                "2031-01-02T10:00:00+00:00",
            )

    async def test_mini_study_generation_versions_and_revocation(self):
        import os
        from unittest.mock import AsyncMock, patch

        from app.models import StudyPack
        from app.security import encrypt
        from app.worker import dispatch

        pack = StudyPack(
            title="Math",
            summary="Practice",
            slides=[{"title": "Sum", "bullets": ["2+2"]}],
            drills=[
                {
                    "id": "q",
                    "question": "2+2?",
                    "options": ["3", "4"],
                    "answer_index": 1,
                    "explanation": "4",
                }
            ],
        )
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
        consent = {"init_data": token, "enabled": True, "confirms_data_processing": True}
        with (
            patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}),
            patch("app.knowledge.retrieve", AsyncMock(return_value={"items": []})),
            patch("app.service.ai.generate", AsyncMock(return_value=pack)) as model,
        ):
            generation = {
                "init_data": token,
                "task_id": self.task,
                "request_id": "mini-pack-1",
                "confirm_generation": True,
            }
            self.assertEqual(
                (await self.client.post(url + "/study/pack/generate", json=generation)).status_code,
                403,
            )
            self.assertEqual(
                (await self.client.post(url + "/settings/study-consent", json=consent)).status_code,
                200,
            )
            queued = await self.client.post(url + "/study/pack/generate", json=generation)
            self.assertEqual(queued.status_code, 202, queued.text)
            job_id = queued.json()["job_id"]
            job_status = await self.client.post(
                url + "/study/pack/job", json={"init_data": token, "job_id": job_id}
            )
            self.assertEqual(job_status.json()["status"], "pending")
            self.assertEqual(
                (
                    await self.client.post(
                        url + "/study/pack/job",
                        json={"init_data": signed("123:synthetic", uid=88), "job_id": job_id},
                    )
                ).status_code,
                403,
            )
            self.assertEqual(
                (await self.client.post(url + "/study/pack/generate", json=generation)).json()[
                    "job_id"
                ],
                job_id,
            )
            with db(read_only=True) as c:
                job = dict(
                    c.execute(
                        "SELECT * FROM jobs WHERE id=? AND user_id=?", (job_id, self.user)
                    ).fetchone()
                )
            await dispatch(job)
            ready = (
                await self.client.post(
                    url + "/study/pack", json={"init_data": token, "task_id": self.task}
                )
            ).json()
            self.assertEqual(ready["status"], "ready")
            self.assertEqual(ready["review_question_ids"], [])
            self.assertNotIn("answer_index", ready["content"]["drills"][0])
            old = ready["resource_id"]
            answer = {
                "init_data": token,
                "task_id": self.task,
                "expected_resource": old,
                "question_id": "q",
                "answer_index": 0,
                "request_id": "attempt-1",
            }
            submitted = await self.client.post(url + "/study/pack/answer", json=answer)
            self.assertEqual(submitted.status_code, 200, submitted.text)
            self.assertFalse(submitted.json()["correct"])
            self.assertEqual(
                (await self.client.post(url + "/study/pack/answer", json=answer)).json(),
                submitted.json(),
            )
            mistakes = await self.client.post(
                url + "/study/pack", json={"init_data": token, "task_id": self.task}
            )
            self.assertEqual(mistakes.status_code, 200, mistakes.text)
            self.assertEqual(mistakes.headers["cache-control"], "private, no-store")
            self.assertEqual(mistakes.json()["review_question_ids"], ["q"])
            self.assertNotIn("answer_index", mistakes.json()["content"]["drills"][0])
            self.assertNotIn("explanation", mistakes.json()["content"]["drills"][0])
            selection = {
                "init_data": token,
                "task_id": self.task,
                "expected_resource": old,
                "question_id": "q",
            }
            preview = await self.client.post(url + "/study/pack/mistake", json=selection)
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertEqual(preview.json()["answer"], "4")
            linked = {
                **selection,
                "subject": "Math",
                "topic": "Sum",
                "request_id": "linked-1",
                "confirm_creation": True,
            }
            denied = await self.client.post(
                url + "/card/from-mistake", json={**linked, "confirm_creation": False}
            )
            self.assertEqual(denied.status_code, 422)
            created = await self.client.post(url + "/card/from-mistake", json=linked)
            self.assertEqual(created.status_code, 201, created.text)
            card_id = created.json()["id"]
            replay = await self.client.post(url + "/card/from-mistake", json=linked)
            self.assertEqual(replay.json(), {"id": card_id, "replayed": True})
            card = await self.client.post(
                url + "/card", json={"init_data": token, "card_id": card_id}
            )
            self.assertEqual(card.json()["answer"], "4")
            self.assertEqual(
                (
                    await self.client.post(
                        url + "/card",
                        json={"init_data": signed("123:synthetic", uid=88), "card_id": card_id},
                    )
                ).status_code,
                403,
            )
            corrected = {**answer, "answer_index": 1, "request_id": "attempt-corrected"}
            self.assertTrue(
                (await self.client.post(url + "/study/pack/answer", json=corrected)).json()[
                    "correct"
                ]
            )
            refreshed = await self.client.post(
                url + "/study/pack", json={"init_data": token, "task_id": self.task}
            )
            self.assertEqual(refreshed.json()["review_question_ids"], [])
            again = {**answer, "request_id": "attempt-wrong-again"}
            self.assertFalse(
                (await self.client.post(url + "/study/pack/answer", json=again)).json()["correct"]
            )
            regeneration = {
                "init_data": token,
                "task_id": self.task,
                "request_id": "mini-pack-2",
                "expected_resource": old,
                "confirm_regeneration": True,
            }
            queued = await self.client.post(url + "/study/pack/regenerate", json=regeneration)
            self.assertEqual(queued.status_code, 202, queued.text)
            with db(read_only=True) as c:
                job = dict(
                    c.execute(
                        "SELECT * FROM jobs WHERE id=? AND user_id=?",
                        (queued.json()["job_id"], self.user),
                    ).fetchone()
                )
            consent.update(enabled=False, confirms_data_processing=False)
            await self.client.post(url + "/settings/study-consent", json=consent)
            with self.assertRaises(HTTPException):
                await dispatch(job)
            consent.update(enabled=True, confirms_data_processing=True)
            await self.client.post(url + "/settings/study-consent", json=consent)
            result = await dispatch(job)
            self.assertNotEqual(result["resource_id"], old)
            new_pack = await self.client.post(
                url + "/study/pack", json={"init_data": token, "task_id": self.task}
            )
            self.assertEqual(new_pack.json()["review_question_ids"], [])
            self.assertEqual(
                (
                    await self.client.post(
                        url + "/card", json={"init_data": token, "card_id": card_id}
                    )
                ).status_code,
                409,
            )
            dashboard = await self.client.post(url + "/data", json={"init_data": token})
            unavailable = next(item for item in dashboard.json()["cards"] if item["id"] == card_id)
            self.assertTrue(unavailable["source_unavailable"])
            self.assertNotIn("2+2?", unavailable["prompt"])
            archived = await self.client.post(
                url + "/card/archive",
                json={
                    "init_data": token,
                    "card_id": card_id,
                    "expected_version": unavailable["version"],
                },
            )
            self.assertEqual(archived.status_code, 200, archived.text)
            self.assertTrue(archived.json()["archived"])
            self.assertEqual(
                (await self.client.post(url + "/study/pack/answer", json=answer)).status_code, 409
            )
            history = (
                await self.client.post(
                    url + "/study/pack", json={"init_data": token, "task_id": self.task}
                )
            ).json()["history"]
            self.assertEqual(history["items"][0]["resource_id"], old)
            previous = (
                await self.client.post(
                    url + "/study/pack",
                    json={"init_data": token, "task_id": self.task, "resource_id": old},
                )
            ).json()
            self.assertEqual(len(previous["attempts"]), 3)
            self.assertNotIn("answer_index", previous["content"]["drills"][0])
            self.assertEqual(model.await_count, 2)

    async def test_study_sessions_are_private_idempotent_and_reversible(self):
        from uuid import uuid4

        from app.security import encrypt

        other_bot = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (other_bot, self.other, "telegram", '["77"]'),
            )
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,1)", (other_bot, self.other, '["77"]')
            )
            c.execute(
                "INSERT INTO source_secrets VALUES(?,?,?)",
                (other_bot, self.other, encrypt(json.dumps({"bot_token": "456:other"}))),
            )
        url, token = "/mini/" + self.bot, signed("123:synthetic")
        snapshot = (await self.client.post(url + "/data", json={"init_data": token})).json()
        body = {
            "init_data": token,
            "task_id": self.task,
            "minutes": 25,
            "expected_revision": snapshot["revision"],
            "request_id": "session-test",
        }
        result = await self.client.post(url + "/study/record", json=body)
        self.assertEqual(result.status_code, 201, result.text)
        receipt = result.json()
        self.assertEqual(receipt["progress"]["remaining_minutes"], 65)
        self.assertEqual(
            (await self.client.post(url + "/study/record", json=body)).json()["session_id"],
            receipt["session_id"],
        )
        self.assertEqual(
            (
                await self.client.post(url + "/study/record", json={**body, "minutes": 26})
            ).status_code,
            409,
        )
        history = (
            await self.client.post(
                url + "/study/history", json={"init_data": token, "task_id": self.task}
            )
        ).json()
        self.assertEqual(len(history["sessions"]), 1)
        self.assertTrue(history["sessions"][0]["void_available"])
        foreign = {"init_data": signed("456:other"), "task_id": self.task}
        self.assertEqual(
            (
                await self.client.post("/mini/" + other_bot + "/study/history", json=foreign)
            ).status_code,
            404,
        )
        foreign_void = {
            "init_data": foreign["init_data"],
            "session_id": receipt["session_id"],
            "expected_revision": history["revision"],
        }
        self.assertEqual(
            (
                await self.client.post("/mini/" + other_bot + "/study/void", json=foreign_void)
            ).status_code,
            404,
        )
        undone = await self.client.post(
            url + "/study/void",
            json={
                "init_data": token,
                "session_id": receipt["session_id"],
                "expected_revision": history["revision"],
            },
        )
        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertEqual(undone.json()["progress"]["remaining_minutes"], 90)

    async def test_calendar_controls_use_versions_and_revoke_monitoring(self):
        from app.security import encrypt

        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
            c.execute(
                "INSERT INTO calendar_graph_watch VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    self.user,
                    self.calendar,
                    1,
                    encrypt("synthetic"),
                    1,
                    time.time(),
                    15,
                    time.time(),
                    None,
                ),
            )
            c.execute(
                "INSERT INTO calendar_graph_state VALUES(?,?,?)",
                (
                    self.user,
                    self.calendar,
                    encrypt(
                        json.dumps(
                            {
                                "start_at": 1894000000,
                                "end_at": 1895000000,
                                "delta_link": "secret-link",
                            }
                        )
                    ),
                ),
            )
        url, token = "/mini/" + self.bot, signed("123:synthetic")
        calendars = (await self.client.post(url + "/calendars", json={"init_data": token})).json()
        item = next(item for item in calendars["items"] if item["id"] == self.calendar)
        self.assertEqual(item["watch_enabled"], 1)
        self.assertFalse(item["watch_stale"])
        self.assertTrue(item["graph_connected"])
        self.assertEqual(item["graph_window"], {"start_at": 1894000000, "end_at": 1895000000})
        self.assertNotIn("secret-link", json.dumps(calendars))
        self.assertNotIn("graph_state", item)
        self.assertFalse(item["change_notice_pending"])
        with db(write=True) as c:
            c.execute(
                "INSERT INTO calendar_notifications VALUES(?,?,?,?,?,?,?,?,?,?)",
                (self.user, 1, self.bot, "77", "UTC", None, None, 30, 1, 1),
            )
            c.execute(
                "INSERT INTO calendar_change_outbox VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    self.user,
                    self.calendar,
                    item["version"],
                    1,
                    1,
                    1,
                    0,
                    0,
                    time.time(),
                    time.time() + 60,
                ),
            )
        pending = (await self.client.post(url + "/calendars", json={"init_data": token})).json()
        self.assertTrue(pending["items"][0]["change_notice_pending"])
        self.assertNotIn("notice_settings_version", pending["items"][0])
        with db(write=True) as c:
            c.execute("DELETE FROM calendar_notifications WHERE user_id=?", (self.user,))
            c.execute("DELETE FROM calendar_change_outbox WHERE user_id=?", (self.user,))
        with db(write=True) as c:
            c.execute(
                "UPDATE calendar_graph_watch SET last_success_at=? WHERE user_id=? AND source_id=?",
                (time.time() - 4000, self.user, self.calendar),
            )
            c.execute(
                "UPDATE calendar_graph_state SET ciphertext=? WHERE user_id=? AND source_id=?",
                (
                    encrypt(json.dumps({"start_at": "invalid", "end_at": 1895000000})),
                    self.user,
                    self.calendar,
                ),
            )
        invalid = (await self.client.post(url + "/calendars", json={"init_data": token})).json()
        self.assertTrue(invalid["items"][0]["graph_connected"])
        self.assertTrue(invalid["items"][0]["watch_stale"])
        self.assertIsNone(invalid["items"][0]["graph_window"])
        disable = {"init_data": token, "calendar_id": self.calendar, "expected_version": 0}
        self.assertEqual(
            (await self.client.post(url + "/calendar/watch/disable", json=disable)).status_code, 409
        )
        disable["expected_version"] = 1
        self.assertEqual(
            (await self.client.post(url + "/calendar/watch/disable", json=disable)).status_code, 200
        )
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT enabled,ciphertext,version FROM calendar_graph_watch WHERE user_id=? AND source_id=?",
                (self.user, self.calendar),
            ).fetchone()
        self.assertEqual((row["enabled"], row["ciphertext"], row["version"]), (0, "", 2))
        toggle = {
            "init_data": token,
            "calendar_id": self.calendar,
            "expected_version": item["version"],
            "enabled": False,
        }
        self.assertEqual(
            (await self.client.post(url + "/calendar/toggle", json=toggle)).status_code, 200
        )
        self.assertEqual(
            (await self.client.post(url + "/calendar/toggle", json=toggle)).status_code, 409
        )
        reminders = {
            "init_data": token,
            "enabled": True,
            "expected_version": 0,
            "lead_minutes": 15,
            "notify_changes": True,
        }
        self.assertEqual(
            (await self.client.post(url + "/calendar/reminders", json=reminders)).status_code, 200
        )
        self.assertEqual(
            (await self.client.post(url + "/calendar/reminders", json=reminders)).status_code, 409
        )
        settings = (await self.client.post(url + "/calendars", json={"init_data": token})).json()[
            "reminder"
        ]
        self.assertTrue(settings["enabled"])
        self.assertEqual(settings["timezone"], "Asia/Qyzylorda")
        self.assertEqual(
            (
                await self.client.post(
                    url + "/calendar/reminders",
                    json={
                        "init_data": token,
                        "enabled": False,
                        "expected_version": settings["version"],
                    },
                )
            ).status_code,
            200,
        )

    async def test_source_controls_preserve_binding_and_reject_stale_or_foreign_changes(self):
        from uuid import uuid4

        from app.security import encrypt

        target, foreign = str(uuid4()), str(uuid4())
        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
            for ident, owner in ((target, self.user), (foreign, self.other)):
                c.execute(
                    "INSERT INTO sources VALUES(?,?,?,?)", (ident, owner, "telegram", '["group"]')
                )
                c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (ident, owner, "[]"))
        url, token = "/mini/" + self.bot, signed("123:synthetic")
        settings = (await self.client.post(url + "/settings", json={"init_data": token})).json()
        self.assertEqual({s["id"] for s in settings["sources"]}, {self.bot, target})
        body = {
            "init_data": token,
            "target_source_id": target,
            "expected_revision": settings["revision"],
            "channels": ["group", "new-chat"],
        }
        updated = await self.client.post(url + "/settings/source-channels", json=body)
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(
            (await self.client.post(url + "/settings/source-channels", json=body)).status_code, 409
        )
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT agent_channels FROM source_options WHERE user_id=? AND source_id=?",
                (self.user, target),
            ).fetchone()
        self.assertEqual(json.loads(row["agent_channels"]), [])
        toggle = {
            "init_data": token,
            "target_source_id": foreign,
            "expected_revision": updated.json()["revision"],
            "enabled": False,
        }
        self.assertEqual(
            (await self.client.post(url + "/settings/source", json=toggle)).status_code, 404
        )
        toggle["target_source_id"] = target
        with db(write=True) as c:
            c.execute(
                "INSERT INTO link_codes VALUES(?,?,?,?)",
                ("synthetic-code", self.user, target, time.time() + 300),
            )
        self.assertEqual(
            (await self.client.post(url + "/settings/source", json=toggle)).status_code, 200
        )
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT enabled FROM source_options WHERE user_id=? AND source_id=?",
                    (self.user, target),
                ).fetchone()["enabled"],
                0,
            )
            self.assertFalse(
                c.execute(
                    "SELECT 1 FROM link_codes WHERE user_id=? AND platform=?", (self.user, target)
                ).fetchone()
            )

    async def test_disabling_source_revokes_business_settings(self):
        from uuid import uuid4

        from app.db import revision
        from app.security import encrypt

        target = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)", (target, self.user, "telegram", '["77"]')
            )
            c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (target, self.user, '["77"]'))
            c.execute(
                "INSERT INTO telegram_business_bindings VALUES(?,?,?,?,?,?,?,?,?,?)",
                (self.user, target, "hash", "secret", "rules", "77", "key", 1, 0, 0.0),
            )
            current = revision(c, self.user)
        result = await self.client.post(
            "/mini/" + self.bot + "/settings/source",
            json={
                "init_data": signed("123:synthetic"),
                "target_source_id": target,
                "expected_revision": current,
                "enabled": False,
            },
        )
        self.assertEqual(result.status_code, 200, result.text)
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT revoked,version,connection_cipher,rules_cipher FROM telegram_business_bindings WHERE user_id=? AND source_id=?",
                (self.user, target),
            ).fetchone()
            self.assertEqual(
                (row["revoked"], row["version"], row["connection_cipher"], row["rules_cipher"]),
                (1, 2, "", ""),
            )
        target2 = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (target2, self.user, "telegram", '["77","88"]'),
            )
            c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (target2, self.user, '["77"]'))
            c.execute(
                "INSERT INTO telegram_business_bindings VALUES(?,?,?,?,?,?,?,?,?,?)",
                (self.user, target2, "hash", "secret", "rules", "77", "key", 1, 0, 0.0),
            )
        changed = await self.client.post(
            "/mini/" + self.bot + "/settings/source-channels",
            json={
                "init_data": signed("123:synthetic"),
                "target_source_id": target2,
                "expected_revision": result.json()["revision"],
                "channels": ["88"],
            },
        )
        self.assertEqual(changed.status_code, 200, changed.text)
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT revoked,version FROM telegram_business_bindings WHERE user_id=? AND source_id=?",
                (self.user, target2),
            ).fetchone()
            self.assertEqual((row["revoked"], row["version"]), (1, 2))

    async def test_message_drafts_do_not_hide_task_proposals(self):
        from app.db import revision
        from app.security import encrypt

        ident = "ffffffff-ffff-ffff-ffff-ffffffffffff"
        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                (
                    ident,
                    self.user,
                    revision(c, self.user),
                    json.dumps(
                        {
                            "actions": [
                                {
                                    "tool": "create_task",
                                    "task": {
                                        "title": "Geometry",
                                        "duration_minutes": 30,
                                        "deadline": "2030-01-12T12:00:00Z",
                                    },
                                }
                            ],
                            "context_documents": [],
                            "context_origins": [],
                        }
                    ),
                    "pending",
                ),
            )
        url, token = "/mini/" + self.bot, signed("123:synthetic")
        for i in range(21):
            result = await self.client.post(
                url + "/message-draft/create",
                json={
                    "init_data": token,
                    "channel_id": "77",
                    "text": "Draft",
                    "request_id": str(i),
                },
            )
            self.assertEqual(result.status_code, 200, result.text)
        response = await self.client.post(url + "/proposals", json={"init_data": token})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([item["proposal_id"] for item in response.json()["items"]], [ident])

    async def test_message_drafts_do_not_cross_between_bots_on_same_account(self):
        from uuid import uuid4

        from app.security import encrypt

        other = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)", (other, self.user, "telegram", '["77"]')
            )
            c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (other, self.user, '["77"]'))
            c.execute(
                "INSERT INTO source_secrets VALUES(?,?,?)",
                (other, self.user, encrypt(json.dumps({"bot_token": "456:other"}))),
            )
        mine = {"init_data": signed("123:synthetic")}
        second = {
            "init_data": signed("456:other"),
            "channel_id": "77",
            "text": "Private to other bot",
            "request_id": "draft-other",
        }
        created = await self.client.post("/mini/" + other + "/message-draft/create", json=second)
        self.assertEqual(created.status_code, 200, created.text)
        draft = created.json()
        listing = await self.client.post("/mini/" + self.bot + "/message-drafts", json=mine)
        self.assertEqual(listing.json()["items"], [])
        from unittest.mock import patch

        from fastapi import HTTPException

        with patch("app.agent_message_tools.view", side_effect=HTTPException(409)):
            listing = await self.client.post("/mini/" + self.bot + "/message-drafts", json=mine)
        self.assertEqual(listing.json()["items"], [])
        response = await self.client.post(
            "/mini/" + self.bot + "/message-draft/confirm",
            json={**mine, "draft_id": draft["id"], "digest": draft["digest"]},
        )
        self.assertEqual(response.status_code, 403)

    async def test_message_list_keeps_redacted_status_when_content_changes(self):
        from unittest.mock import patch

        from fastapi import HTTPException

        from app.security import encrypt

        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
        url, token = "/mini/" + self.bot, signed("123:synthetic")
        response = await self.client.post(
            url + "/message-draft/create",
            json={
                "init_data": token,
                "channel_id": "77",
                "text": "Secret draft",
                "request_id": "redacted",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        ident = response.json()["id"]
        with patch("app.agent_message_tools.view", side_effect=HTTPException(409)):
            listing = await self.client.post(url + "/message-drafts", json={"init_data": token})
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(
            listing.json()["items"],
            [
                {
                    "id": ident,
                    "status": "pending",
                    "delivery_state": "awaiting_confirmation",
                    "content_redacted": True,
                }
            ],
        )
        self.assertNotIn("Secret draft", listing.text)

    async def test_message_draft_requires_explicit_confirmation_and_binding(self):
        from app.security import encrypt

        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
            c.execute(
                "UPDATE sources SET channels=? WHERE id=? AND user_id=?",
                (json.dumps(["77", "-100100"]), self.bot, self.user),
            )
        url, token = "/mini/" + self.bot, signed("123:synthetic")
        body = {
            "init_data": token,
            "channel_id": "-100100",
            "text": "Первая строка\nВторая строка",
            "request_id": "draft-1",
        }
        created = await self.client.post(url + "/message-draft/create", json=body)
        self.assertEqual(created.status_code, 200, created.text)
        draft = created.json()
        with db(read_only=True) as c:
            self.assertFalse(
                c.execute(
                    "SELECT 1 FROM jobs WHERE user_id=? AND kind='reply'", (self.user,)
                ).fetchone()
            )
        listing = await self.client.post(url + "/message-drafts", json={"init_data": token})
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(listing.json()["items"][0]["content"]["text"], body["text"])
        payload = {"init_data": token, "draft_id": draft["id"], "digest": "0" * 64}
        self.assertEqual(
            (await self.client.post(url + "/message-draft/confirm", json=payload)).status_code, 409
        )
        payload["digest"] = draft["digest"]
        confirmed = await self.client.post(url + "/message-draft/confirm", json=payload)
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(confirmed.json()["delivery"]["status"], "pending")
        self.assertEqual(
            (await self.client.post(url + "/message-draft/confirm", json=payload)).json()[
                "delivery"
            ]["status"],
            "pending",
        )
        with db(write=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM jobs WHERE user_id=? AND kind='reply'", (self.user,)
                ).fetchone()["n"],
                1,
            )
            c.execute(
                "UPDATE source_options SET enabled=0 WHERE user_id=? AND source_id=?",
                (self.user, self.bot),
            )
        self.assertEqual(
            (await self.client.post(url + "/message-draft/confirm", json=payload)).status_code, 403
        )

    async def test_document_extract_stops_before_send_if_binding_revoked(self):
        from unittest.mock import patch
        from uuid import uuid4

        from app.ai import check_pre_wire_guards
        from app.blocking import run
        from app.security import encrypt

        ident = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (
                    ident,
                    self.user,
                    "study.txt",
                    "txt",
                    json.dumps({"pages": [], "partial": False}),
                    "Задание.",
                ),
            )
            c.execute(
                "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,1)",
                (self.user, ident),
            )
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                (self.user, "groq", "extraction", time.time() + 3600),
            )
        sent = []

        async def revoked(*args, **kwargs):
            with db(write=True) as c:
                c.execute(
                    "UPDATE source_options SET enabled=0 WHERE user_id=? AND source_id=?",
                    (self.user, self.bot),
                )
            await run(check_pre_wire_guards)
            sent.append(True)

        with patch("app.continuation_agent.ai.generate", side_effect=revoked):
            response = await self.client.post(
                "/mini/" + self.bot + "/document/extract",
                json={
                    "init_data": signed("123:synthetic"),
                    "document_id": ident,
                    "request_id": "revoked",
                },
            )
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(sent, [])
        with db(read_only=True) as c:
            self.assertFalse(
                c.execute("SELECT 1 FROM proposals WHERE user_id=?", (self.user,)).fetchone()
            )

    async def test_extract_from_document_requires_consent_and_produces_reviewable_proposal(self):
        from unittest.mock import AsyncMock, patch
        from uuid import uuid4

        from app.models import AgentReply
        from app.security import encrypt

        ident, quote = str(uuid4()), "Решить задачи 1–5."
        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (
                    ident,
                    self.user,
                    "study.txt",
                    "txt",
                    json.dumps({"pages": [], "partial": False}),
                    quote,
                ),
            )
            c.execute(
                "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,1)",
                (self.user, ident),
            )
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
        url, token = "/mini/" + self.bot, signed("123:synthetic")
        body = {"init_data": token, "document_id": ident, "request_id": "extract-one"}
        reply = AgentReply(
            reply="Проверьте",
            actions=[
                {
                    "tool": "create_task",
                    "task": {
                        "title": "Задачи 1–5",
                        "duration_minutes": 30,
                        "deadline": "2030-01-01T18:00:00Z",
                    },
                    "evidence": quote,
                }
            ],
        )
        with patch("app.continuation_agent.ai.generate", AsyncMock(return_value=reply)) as model:
            denied = await self.client.post(url + "/document/extract", json=body)
            self.assertEqual(denied.status_code, 403, denied.text)
            model.assert_not_awaited()
            with db(write=True) as c:
                c.execute(
                    "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                    (self.user, "groq", "extraction", time.time() + 3600),
                )
            result = await self.client.post(url + "/document/extract", json=body)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertIsNotNone(result.json()["proposal_id"])
            self.assertFalse(result.json()["recall_verified"])
            replay = await self.client.post(url + "/document/extract", json=body)
            self.assertEqual(replay.json(), result.json())
            model.assert_awaited_once()
            with db(write=True) as c:
                c.execute(
                    "UPDATE source_options SET enabled=0 WHERE user_id=? AND source_id=?",
                    (self.user, self.bot),
                )
            self.assertEqual(
                (await self.client.post(url + "/document/extract", json=body)).status_code, 403
            )

    async def test_postpone_and_restore_use_revision_and_preserve_idempotence(self):
        from app.security import encrypt

        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
        url, token = "/mini/" + self.bot, signed("123:synthetic")
        state = (await self.client.post(url + "/data", json={"init_data": token})).json()
        body = {
            "init_data": token,
            "task_id": self.task,
            "expected_revision": state["revision"],
            "request_id": "postpone-1",
            "not_before": "2029-01-01T10:00:00+05:00",
        }
        moved = await self.client.post(url + "/task/postpone", json=body)
        self.assertEqual(moved.status_code, 200, moved.text)
        self.assertEqual(
            (await self.client.post(url + "/task/postpone", json=body)).json()["action_id"],
            moved.json()["action_id"],
        )
        self.assertEqual(
            (
                await self.client.post(
                    url + "/task/complete",
                    json={k: v for k, v in body.items() if k != "not_before"},
                )
            ).status_code,
            409,
        )
        complete = await self.client.post(
            url + "/task/complete",
            json={
                "init_data": token,
                "task_id": self.task,
                "expected_revision": moved.json()["revision"],
                "request_id": "complete-1",
            },
        )
        self.assertEqual(complete.status_code, 200, complete.text)
        restore = await self.client.post(
            url + "/task/restore",
            json={
                "init_data": token,
                "task_id": self.task,
                "expected_revision": complete.json()["revision"],
                "request_id": "restore-1",
            },
        )
        self.assertEqual(restore.status_code, 200, restore.text)
        cancel = await self.client.post(
            url + "/task/cancel",
            json={
                "init_data": token,
                "task_id": self.task,
                "expected_revision": restore.json()["revision"],
                "request_id": "cancel-1",
            },
        )
        self.assertEqual(cancel.status_code, 200, cancel.text)
        with db(read_only=True) as c:
            cancelled_row = c.execute(
                "SELECT status FROM task_details WHERE user_id=? AND task_id=?",
                (self.user, self.task),
            ).fetchone()
        self.assertEqual(cancelled_row["status"], "cancelled")
        restore_again = await self.client.post(
            url + "/task/restore",
            json={
                "init_data": token,
                "task_id": self.task,
                "expected_revision": cancel.json()["revision"],
                "request_id": "restore-2",
            },
        )
        self.assertEqual(restore_again.status_code, 200, restore_again.text)
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT status,not_before FROM task_details WHERE user_id=? AND task_id=?",
                (self.user, self.task),
            ).fetchone()
        self.assertEqual(row["status"], "scheduled")
        self.assertTrue(row["not_before"].startswith("2029-01-01"))

    async def test_edit_one_field_keeps_other_uncertainty_until_confirmed(self):
        from uuid import uuid4

        from app.db import revision
        from app.security import encrypt

        ident = str(uuid4())
        action = {
            "tool": "create_task",
            "task": {
                "title": "Geometry",
                "duration_minutes": None,
                "deadline": "2030-01-12T12:00:00Z",
            },
            "uncertain_fields": ["duration_minutes", "deadline"],
        }
        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                (
                    ident,
                    self.user,
                    revision(c, self.user),
                    json.dumps(
                        {"actions": [action], "context_documents": [], "context_origins": []}
                    ),
                    "pending",
                ),
            )
        url, token = "/mini/" + self.bot, signed("123:synthetic")
        edit = await self.client.post(
            url + "/proposal/edit",
            json={
                "init_data": token,
                "proposal_id": ident,
                "expected_version": 0,
                "index": 0,
                "duration_minutes": 25,
            },
        )
        self.assertEqual(edit.status_code, 200, edit.text)
        self.assertEqual(edit.json()["issues"][0], ["deadline"])
        apply = {
            "init_data": token,
            "proposal_id": ident,
            "expected_version": 1,
            "indices": [0],
            "review_token": edit.json()["review_tokens"][0],
        }
        self.assertEqual(
            (await self.client.post(url + "/proposal/apply", json=apply)).status_code, 422
        )
        confirmed = await self.client.post(
            url + "/proposal/edit",
            json={
                "init_data": token,
                "proposal_id": ident,
                "expected_version": 1,
                "index": 0,
                "deadline": "2030-01-12T12:00:00Z",
            },
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(confirmed.json()["issues"][0], [])
        apply.update(expected_version=2, review_token=confirmed.json()["review_tokens"][0])
        self.assertEqual(
            (await self.client.post(url + "/proposal/apply", json=apply)).status_code, 200
        )

    async def test_week_plan_reports_unplaced_work_with_owned_title(self):
        from app.models import Schedule
        from app.security import encrypt
        from app.service import save_schedule

        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
            save_schedule(c, self.user, Schedule(timezone="Asia/Qyzylorda", available_windows=[]))
        response = await self.client.post(
            "/mini/" + self.bot + "/plan", json={"init_data": signed("123:synthetic")}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["unplanned_count"], 1)
        item = response.json()["unplanned"][0]
        self.assertEqual(item["title"], "Algebra")
        self.assertEqual(item["remaining_minutes"], 90)
        self.assertEqual(item["reason"], "no_capacity_before_deadline_or_step_limit")

    async def test_snapshot_rechecks_link_before_disclosure(self):
        from unittest.mock import patch

        from app.security import encrypt

        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
        url = "/mini/" + self.bot + "/data"
        token = signed("123:synthetic")
        with patch("app.telegram_navigation.row_allowed", side_effect=[True, False]) as access:
            result = await self.client.post(url, json={"init_data": token})
        self.assertEqual(result.status_code, 403)
        self.assertEqual(access.call_count, 2)
        self.assertEqual(
            (
                await self.client.post(url, json={"init_data": signed("123:synthetic", stamp=0)})
            ).status_code,
            401,
        )

    async def test_revoked_task_origin_is_not_disclosed_or_modified(self):
        from uuid import uuid4

        from app.db import revision
        from app.provenance import add_origins, document_origin
        from app.security import encrypt

        ident = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
            add_origins(c, self.user, "task", self.task, [document_origin(str(uuid4()))])
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                (
                    ident,
                    self.user,
                    revision(c, self.user),
                    json.dumps(
                        {
                            "actions": [{"tool": "complete_task", "task_id": self.task}],
                            "context_documents": [],
                            "context_origins": [],
                        }
                    ),
                    "pending",
                ),
            )
        url, token = "/mini/" + self.bot, signed("123:synthetic")
        response = await self.client.post(url + "/proposals", json={"init_data": token})
        proposal = response.json()["items"][0]
        self.assertIsNone(proposal["action_targets"][0])
        self.assertNotIn("Algebra", response.text)
        result = await self.client.post(
            url + "/proposal/apply",
            json={
                "init_data": token,
                "proposal_id": ident,
                "expected_version": 0,
                "indices": [0],
                "review_token": proposal["review_tokens"][0],
            },
        )
        self.assertEqual(result.status_code, 409)

    async def test_proposals_require_review_of_duplicates_and_allow_individual_rejection(self):
        from uuid import uuid4

        from app.db import revision
        from app.security import encrypt

        ident = str(uuid4())
        actions = [
            {
                "tool": "create_task",
                "task": {
                    "title": "Algebra",
                    "duration_minutes": 30,
                    "deadline": "2030-01-12T12:00:00Z",
                },
            },
            {
                "tool": "create_task",
                "task": {
                    "title": "History essay",
                    "duration_minutes": 45,
                    "deadline": "2030-01-13T12:00:00Z",
                },
            },
        ]
        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                (
                    ident,
                    self.user,
                    revision(c, self.user),
                    json.dumps(
                        {"actions": actions, "context_documents": [], "context_origins": []}
                    ),
                    "pending",
                ),
            )
        url, token = "/mini/" + self.bot, signed("123:synthetic")
        proposal = (await self.client.post(url + "/proposals", json={"init_data": token})).json()[
            "items"
        ][0]
        self.assertEqual(proposal["duplicate_suggestions"][0]["task_id"], self.task)
        body = {
            "init_data": token,
            "proposal_id": ident,
            "expected_version": 0,
            "indices": [0],
            "review_token": proposal["review_tokens"][0],
        }
        self.assertEqual(
            (await self.client.post(url + "/proposal/apply", json=body)).status_code, 409
        )
        self.assertEqual(
            (
                await self.client.post(
                    url + "/proposal/apply",
                    json={**body, "review_token": "0" * 64, "acknowledge_duplicates": True},
                )
            ).status_code,
            409,
        )
        applied = await self.client.post(
            url + "/proposal/apply", json={**body, "acknowledge_duplicates": True}
        )
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(applied.json()["action_states"], ["applied", "pending"])
        self.assertEqual(
            (
                await self.client.post(
                    url + "/proposal/apply", json={**body, "acknowledge_duplicates": True}
                )
            ).json(),
            applied.json(),
        )
        rejected = await self.client.post(
            url + "/proposal/discard",
            json={"init_data": token, "proposal_id": ident, "expected_version": 1, "index": 1},
        )
        self.assertEqual(rejected.status_code, 200, rejected.text)
        self.assertEqual(rejected.json()["action_states"], ["applied", "rejected"])
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM tasks WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                2,
            )

    async def test_existing_task_review_checks_staleness_and_applies_one_action(self):
        from uuid import uuid4

        from app.db import revision
        from app.security import encrypt

        ident = str(uuid4())
        actions = [{"tool": "resize_task", "task_id": self.task, "duration_minutes": 40}]
        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                (
                    ident,
                    self.user,
                    revision(c, self.user),
                    json.dumps(
                        {"actions": actions, "context_documents": [], "context_origins": []}
                    ),
                    "pending",
                ),
            )
        url, token = "/mini/" + self.bot, signed("123:synthetic")
        proposal = (await self.client.post(url + "/proposals", json={"init_data": token})).json()[
            "items"
        ][0]
        self.assertEqual(proposal["action_targets"][0]["title"], "Algebra")
        body = {
            "init_data": token,
            "proposal_id": ident,
            "expected_version": 0,
            "indices": [0],
            "review_token": proposal["review_tokens"][0],
        }
        self.assertEqual(
            (
                await self.client.post(
                    url + "/proposal/apply", json={**body, "review_token": "0" * 64}
                )
            ).status_code,
            409,
        )
        # Even a change that did not advance the account revision invalidates
        # the exact task snapshot shown at review time.
        with db(write=True) as c:
            c.execute(
                "UPDATE tasks SET minutes=95 WHERE user_id=? AND id=?", (self.user, self.task)
            )
        self.assertEqual(
            (await self.client.post(url + "/proposal/apply", json=body)).status_code, 409
        )
        proposal = (await self.client.post(url + "/proposals", json={"init_data": token})).json()[
            "items"
        ][0]
        self.assertEqual(proposal["action_targets"][0]["minutes"], 95)
        body["review_token"] = proposal["review_tokens"][0]
        applied = await self.client.post(url + "/proposal/apply", json=body)
        self.assertEqual(applied.status_code, 200, applied.text)
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT minutes FROM tasks WHERE user_id=? AND id=?", (self.user, self.task)
                ).fetchone()["minutes"],
                40,
            )

    async def test_upload_finishes_consistently_when_client_cancels(self):
        import asyncio
        import os
        from pathlib import Path
        from unittest.mock import patch

        from app.documents import store_original
        from app.security import encrypt

        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
        started, release = asyncio.Event(), asyncio.Event()

        async def delayed_store(*args, **kwargs):
            started.set()
            await release.wait()
            return await store_original(*args, **kwargs)

        with (
            patch.dict(os.environ, {"KNOWLY_FILE_ROOT": self.tmp.name + "/files"}),
            patch("app.documents.store_original", delayed_store),
        ):
            request = asyncio.create_task(
                self.client.post(
                    "/mini/" + self.bot + "/document/upload",
                    data={"init_data": signed("123:synthetic")},
                    files={"file": ("cancel.txt", b"content", "text/plain")},
                )
            )
            await asyncio.wait_for(started.wait(), timeout=10)
            request.cancel()
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await request
            with db(read_only=True) as c:
                saved = c.execute(
                    "SELECT id FROM documents WHERE user_id=? AND name='cancel.txt'", (self.user,)
                ).fetchone()
            self.assertIsNotNone(saved)
            self.assertTrue(
                (Path(self.tmp.name) / "files" / self.user / saved["id"] / "original.txt").is_file()
            )

    async def test_upload_revoked_during_parsing_removes_staged_original(self):
        import os
        from pathlib import Path
        from unittest.mock import patch

        from app.documents import parse_async
        from app.security import encrypt

        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )

        async def revoke_after_parse(*args):
            result = await parse_async(*args)
            with db(write=True) as c:
                c.execute(
                    "UPDATE source_options SET enabled=0 WHERE user_id=? AND source_id=?",
                    (self.user, self.bot),
                )
            return result

        with (
            patch.dict(os.environ, {"KNOWLY_FILE_ROOT": self.tmp.name + "/files"}),
            patch("app.documents.parse_async", revoke_after_parse),
        ):
            response = await self.client.post(
                "/mini/" + self.bot + "/document/upload",
                data={"init_data": signed("123:synthetic")},
                files={"file": ("revoked.txt", b"content", "text/plain")},
            )
            self.assertEqual(response.status_code, 403)
            with db(read_only=True) as c:
                self.assertFalse(
                    c.execute("SELECT 1 FROM documents WHERE user_id=?", (self.user,)).fetchone()
                )
            self.assertFalse(any(p.is_file() for p in (Path(self.tmp.name) / "files").rglob("*")))

    async def test_calendar_preview_requires_confirmation_and_binding(self):
        from app.security import encrypt
        from tests.test_calendar import event, ics

        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
        url, token = "/mini/" + self.bot, signed("123:synthetic")
        result = await self.client.post(url + "/calendars", json={"init_data": token})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertIn(self.calendar, [item["id"] for item in result.json()["items"]])
        data = {
            "init_data": token,
            "calendar_id": self.calendar,
            "start": "2030-01-07",
            "end_exclusive": "2030-01-15",
            "mode": "replace_range",
        }
        preview = await self.client.post(
            url + "/calendar/preview",
            data=data,
            files={"file": ("schedule.ics", ics(event()), "text/calendar")},
        )
        self.assertEqual(preview.status_code, 201, preview.text)
        draft = preview.json()
        self.assertEqual(draft["added"], 1)
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM calendar_events WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )
        body = {
            "init_data": token,
            "calendar_id": self.calendar,
            "preview_id": draft["id"],
            "digest": draft["digest"],
        }
        applied = await self.client.post(url + "/calendar/apply", json=body)
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(applied.json()["added"], 1)
        self.assertEqual(
            (await self.client.post(url + "/calendar/apply", json=body)).json()["status"],
            "already_applied",
        )
        with db(write=True) as c:
            c.execute(
                "UPDATE source_options SET enabled=0 WHERE user_id=? AND source_id=?",
                (self.user, self.bot),
            )
        self.assertEqual(
            (await self.client.post(url + "/calendar/apply", json=body)).status_code, 403
        )

    async def test_upload_document_and_block_unlinked_chat(self):
        import os
        from unittest.mock import patch

        from app.security import encrypt

        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
        url, token = "/mini/" + self.bot, signed("123:synthetic")
        with patch.dict(os.environ, {"KNOWLY_FILE_ROOT": self.tmp.name + "/files"}):
            uploaded = await self.client.post(
                url + "/document/upload",
                data={"init_data": token},
                files={"file": ("note.txt", "Учебная заметка".encode(), "text/plain")},
            )
            self.assertEqual(uploaded.status_code, 201, uploaded.text)
            ident = uploaded.json()["id"]
            value = await self.client.post(
                url + "/document", json={"init_data": token, "document_id": ident}
            )
            self.assertEqual(value.status_code, 200, value.text)
            self.assertEqual(value.json()["name"], "note.txt")
            with db(write=True) as c:
                c.execute(
                    "UPDATE source_options SET enabled=0 WHERE user_id=? AND source_id=?",
                    (self.user, self.bot),
                )
            denied = await self.client.post(
                url + "/document/upload",
                data={"init_data": token},
                files={"file": ("blocked.txt", b"blocked", "text/plain")},
            )
            self.assertEqual(denied.status_code, 403)

    async def test_text_upload_can_disable_automatic_embedding(self):
        import os
        from unittest.mock import patch

        from app.security import encrypt

        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
        url, token = "/mini/" + self.bot, signed("123:synthetic")
        with (
            patch.dict(os.environ, {"KNOWLY_FILE_ROOT": self.tmp.name + "/files"}),
            patch("app.knowledge.embedding_configured", return_value=True),
        ):
            response = await self.client.post(
                url + "/document/upload",
                data={"init_data": token, "index_document": "false"},
                files={"file": ("selected-text.txt", "Срок не указан".encode(), "text/plain")},
            )
            self.assertEqual(response.status_code, 201, response.text)
            ident = response.json()["id"]
            with db(read_only=True) as c:
                self.assertIsNotNone(
                    c.execute(
                        "SELECT id FROM documents WHERE user_id=? AND id=?", (self.user, ident)
                    ).fetchone()
                )
                self.assertIsNone(
                    c.execute(
                        "SELECT id FROM jobs WHERE user_id=? AND dedupe_key=?",
                        (self.user, "embed:" + ident),
                    ).fetchone()
                )
            normal = await self.client.post(
                url + "/document/upload",
                data={"init_data": token},
                files={"file": ("ordinary.txt", b"ordinary", "text/plain")},
            )
            self.assertEqual(normal.status_code, 201, normal.text)
            with db(read_only=True) as c:
                self.assertIsNotNone(
                    c.execute(
                        "SELECT id FROM jobs WHERE user_id=? AND dedupe_key=?",
                        (self.user, "embed:" + normal.json()["id"]),
                    ).fetchone()
                )

    async def test_selected_text_requires_grant_and_confirmation_before_tasks(self):
        import os
        from unittest.mock import AsyncMock, patch

        from app.models import AgentReply
        from app.security import encrypt

        quote = "Геометрия: решить задачу 12 к 2031-01-10 18:00, длительность 25 минут."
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
        reply = AgentReply(
            reply="Проверьте",
            actions=[
                {
                    "tool": "create_task",
                    "task": {
                        "title": "Геометрия: задача 12",
                        "duration_minutes": 25,
                        "deadline": "2031-01-10T13:00:00Z",
                    },
                    "evidence": quote,
                }
            ],
        )
        with (
            patch.dict(os.environ, {"KNOWLY_FILE_ROOT": self.tmp.name + "/files"}),
            patch("app.knowledge.embedding_configured", return_value=False),
            patch("app.continuation_agent.ai.generate", AsyncMock(return_value=reply)) as model,
        ):
            uploaded = await self.client.post(
                url + "/document/upload",
                data={"init_data": token, "index_document": "false"},
                files={"file": ("selected-text.txt", quote.encode(), "text/plain")},
            )
            self.assertEqual(uploaded.status_code, 201, uploaded.text)
            ident = uploaded.json()["id"]
            body = {"init_data": token, "document_id": ident, "request_id": "chosen-text"}
            denied = await self.client.post(url + "/document/extract", json=body)
            self.assertEqual(denied.status_code, 403, denied.text)
            model.assert_not_awaited()
            with db(write=True) as c:
                c.execute(
                    "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                    (self.user, "groq", "extraction", time.time() + 3600),
                )
                before = c.execute(
                    "SELECT count(*) AS n FROM tasks WHERE user_id=?", (self.user,)
                ).fetchone()["n"]
            result = await self.client.post(url + "/document/extract", json=body)
            self.assertEqual(result.status_code, 200, result.text)
            proposal = result.json()["proposal_id"]
            self.assertIsNotNone(proposal)
            with db(read_only=True) as c:
                self.assertEqual(
                    c.execute(
                        "SELECT count(*) AS n FROM tasks WHERE user_id=?", (self.user,)
                    ).fetchone()["n"],
                    before,
                )
            confirmed = await self.client.post(f"/api/agent/proposals/{proposal}/apply")
            self.assertEqual(confirmed.status_code, 200, confirmed.text)
            with db(read_only=True) as c:
                self.assertEqual(
                    c.execute(
                        "SELECT count(*) AS n FROM tasks WHERE user_id=?", (self.user,)
                    ).fetchone()["n"],
                    before + 1,
                )

    async def test_documents_are_private_and_mutations_are_versioned(self):
        from uuid import uuid4

        from app.security import encrypt

        ident, other_id = str(uuid4()), str(uuid4())
        preview = {"pages": [{"title": "1", "blocks": [{"type": "paragraph", "text": "Test"}]}]}
        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
            for doc, owner in ((ident, self.user), (other_id, self.other)):
                c.execute(
                    "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                    (doc, owner, "test.txt", "txt", json.dumps(preview), "Test"),
                )
                c.execute(
                    "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,1)",
                    (owner, doc),
                )
        url, token = "/mini/" + self.bot, signed("123:synthetic")
        listing = await self.client.post(url + "/documents", json={"init_data": token})
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual([item["id"] for item in listing.json()["items"]], [ident])
        found = await self.client.post(
            url + "/document", json={"init_data": token, "document_id": ident}
        )
        self.assertEqual(found.json()["preview"], preview)
        self.assertEqual(
            (
                await self.client.post(
                    url + "/document", json={"init_data": token, "document_id": other_id}
                )
            ).status_code,
            404,
        )
        body = {
            "init_data": token,
            "document_id": ident,
            "expected_revision": listing.json()["revision"],
        }
        changed = await self.client.post(
            url + "/document/permission", json={**body, "ai_allowed": False}
        )
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(
            (await self.client.post(url + "/document/delete", json=body)).status_code, 409
        )
        body["expected_revision"] = changed.json()["revision"]
        deleted = await self.client.post(url + "/document/delete", json=body)
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(deleted.json()["original_cleanup"], "queued")
        with db(read_only=True) as c:
            self.assertFalse(c.execute("SELECT 1 FROM documents WHERE id=?", (ident,)).fetchone())
            self.assertTrue(c.execute("SELECT 1 FROM documents WHERE id=?", (other_id,)).fetchone())
            self.assertTrue(
                c.execute(
                    "SELECT 1 FROM jobs WHERE user_id=? AND kind='delete_original'", (self.user,)
                ).fetchone()
            )

    async def test_schedule_write_preserves_blocked_time_and_rejects_stale_changes(self):
        from app.models import Schedule
        from app.planner import load_schedule
        from app.security import encrypt
        from app.service import save_schedule

        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
            save_schedule(
                c,
                self.user,
                Schedule(
                    timezone="Asia/Qyzylorda",
                    available_windows=[{"weekday": 0, "start": "09:00", "end": "12:00"}],
                    blocked_windows=[{"weekday": 0, "start": "10:00", "end": "11:00"}],
                    exceptions=[{"date": "2030-01-07", "start": "11:00", "end": "12:00"}],
                ),
            )
        url = "/mini/" + self.bot
        token = signed("123:synthetic")
        read = await self.client.post(url + "/schedule", json={"init_data": token})
        self.assertEqual(read.status_code, 200, read.text)
        snapshot = read.json()
        body = {
            "init_data": token,
            "expected_revision": snapshot["revision"],
            "schedule": {
                "timezone": "Europe/Moscow",
                "available_windows": [{"weekday": 1, "start": "16:00", "end": "17:30"}],
            },
        }
        saved = await self.client.post(url + "/schedule/save", json=body)
        self.assertEqual(saved.status_code, 200, saved.text)
        with db(read_only=True) as c:
            current = load_schedule(c, self.user)
        self.assertEqual(current.timezone, "Europe/Moscow")
        self.assertEqual(current.available_windows[0].weekday, 1)
        self.assertEqual(len(current.blocked_windows), 1)
        self.assertEqual(len(current.exceptions), 1)
        self.assertEqual(
            (await self.client.post(url + "/schedule/save", json=body)).status_code, 409
        )
        body["expected_revision"] = saved.json()["revision"]
        body["schedule"]["available_windows"].append(
            {"weekday": 1, "start": "17:00", "end": "18:00"}
        )
        self.assertEqual(
            (await self.client.post(url + "/schedule/save", json=body)).status_code, 422
        )
        with db(write=True) as c:
            c.execute(
                "UPDATE source_options SET enabled=0 WHERE user_id=? AND source_id=?",
                (self.user, self.bot),
            )
        self.assertEqual(
            (await self.client.post(url + "/schedule", json={"init_data": token})).status_code, 403
        )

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
        body = {
            "init_data": token,
            "proposal_id": ident,
            "expected_version": 1,
            "indices": [0],
            "review_token": edit.json()["review_tokens"][0],
        }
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

    async def test_mini_task_create_idempotency_and_validation(self):
        from app.security import encrypt

        with db(write=True) as c:
            c.execute(
                "UPDATE source_secrets SET ciphertext=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps({"bot_token": "123:synthetic"})), self.user, self.bot),
            )
        base_url = "/mini/" + self.bot
        token = signed("123:synthetic")

        # 1. Valid task creation
        future_deadline = "2030-01-15T18:00:00+05:00"
        create_payload = {
            "init_data": token,
            "title": "Практикум по физике",
            "subject": "Физика",
            "duration_minutes": 60,
            "deadline": future_deadline,
            "request_id": "task-req-1",
        }
        res = await self.client.post(base_url + "/task/create", json=create_payload)
        self.assertEqual(res.status_code, 201, res.text)
        data = res.json()
        self.assertEqual(data["title"], "Практикум по физике")
        self.assertEqual(data["status"], "scheduled")
        created_id = data["id"]

        # 2. Duplicate request with same request_id -> returns same id
        res_dup = await self.client.post(base_url + "/task/create", json=create_payload)
        self.assertEqual(res_dup.status_code, 201)
        self.assertEqual(res_dup.json()["id"], created_id)

        # 3. Duplicate request_id with differing title -> 409 Conflict
        conflicting_payload = {**create_payload, "title": "Другая задача"}
        res_conflict = await self.client.post(base_url + "/task/create", json=conflicting_payload)
        self.assertEqual(res_conflict.status_code, 409)

        # 4. Past deadline -> 422
        past_payload = {
            **create_payload,
            "request_id": "task-req-past",
            "deadline": "2020-01-01T12:00:00+05:00",
        }
        res_past = await self.client.post(base_url + "/task/create", json=past_payload)
        self.assertEqual(res_past.status_code, 422)

        # 5. Invalid duration -> 422
        bad_duration = {
            **create_payload,
            "request_id": "task-req-dur",
            "duration_minutes": 2,
        }
        res_dur = await self.client.post(base_url + "/task/create", json=bad_duration)
        self.assertEqual(res_dur.status_code, 422)

        # 6. Revision mismatch -> 409
        bad_rev = {
            **create_payload,
            "request_id": "task-req-rev",
            "expected_revision": 999999,
        }
        res_rev = await self.client.post(base_url + "/task/create", json=bad_rev)
        self.assertEqual(res_rev.status_code, 409)

        # 7. Check shell renders onboarding card and presets
        shell_res = await self.client.get(base_url)
        self.assertEqual(shell_res.status_code, 200)
        self.assertIn("С чего начать", shell_res.text)
        self.assertIn("Новая задача", shell_res.text)
        self.assertIn("По будням 16:00–18:00", shell_res.text)
        self.assertIn("Ежедневно 18:00–20:00", shell_res.text)

    async def test_telegram_token_validation_and_menu_configuration(self):
        from unittest.mock import patch

        from app.connectors import configure_telegram_menu, validate_telegram_bot_token

        # Validation checks
        self.assertEqual(
            validate_telegram_bot_token("  123456789:ABCdefGHIjklMNOpqrSTUvwxYZ_1234567  "),
            "123456789:ABCdefGHIjklMNOpqrSTUvwxYZ_1234567",
        )
        with self.assertRaises(HTTPException) as ctx:
            validate_telegram_bot_token("not-a-token")
        self.assertEqual(ctx.exception.status_code, 422)

        # Menu configuration with miniapp_url
        calls = []

        async def mock_request(method, url, **kwargs):
            calls.append((method, url, kwargs))
            return {"ok": True}

        with patch("app.connectors.request_json", mock_request):
            await configure_telegram_menu(
                {"bot_token": "123456:secret"},
                miniapp_url="https://example.com/mini/source-1",
            )
            methods_called = [c[1].split("/")[-1] for c in calls]
            self.assertIn("setMyCommands", methods_called)
            self.assertIn("setChatMenuButton", methods_called)
