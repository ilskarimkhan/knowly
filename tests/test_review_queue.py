"""Large review queues remain navigable without exposing revoked sources."""

import json
import time
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException

from app import learning
from app.db import db
from app.learning_linked import LINKED_PROMPT, UNAVAILABLE, due_page, scan_due
from app.learning_reminders import allowed, configure, disable, schedule_due
from app.telegram_review import handle
from app.telegram_ui import parse_action
from tests import test_calendar as fixture
from tests import test_miniapp as mini_fixture


class ReviewQueue(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.CalendarFixture.asyncSetUp
    asyncTearDown = fixture.CalendarFixture.asyncTearDown

    def seed_queue(self, blocked, now):
        subject = learning.create_subject(self.user, "Queue test")["id"]
        topic = learning.create_topic(self.user, subject, "Review")["id"]
        ids = []
        with db(write=True) as c:
            for position in range(blocked + 1):
                ident = str(uuid4())
                ids.append(ident)
                # Missing source references must fail closed.
                prompt = LINKED_PROMPT if position < blocked else "Available question"
                answer = UNAVAILABLE if position < blocked else "Available answer"
                c.execute(
                    "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
                    (
                        ident,
                        self.user,
                        topic,
                        "mistake",
                        prompt,
                        answer,
                        "",
                        now - 1000,
                        now - 500 + position,
                    ),
                )
        return ids

    async def test_bot_and_scanner_can_continue_past_multiple_blocked_pages(self):
        now = time.time()
        ids = self.seed_queue(120, now)
        with db(read_only=True) as c:
            with patch(
                "app.learning_linked.resolve", side_effect=AssertionError("missing link lookup")
            ):
                first = scan_due(c, self.user, now)
            self.assertIsNone(first["card"])
            self.assertEqual(first["after"]["id"], ids[49])
            second = scan_due(c, self.user, now, (first["after"]["due_at"], first["after"]["id"]))
            self.assertEqual(second["after"]["id"], ids[99])
            third = scan_due(c, self.user, now, (second["after"]["due_at"], second["after"]["id"]))
            self.assertEqual(third["card"]["id"], ids[120])

        screen = handle(self.user, "review", (self.bot, "77"))
        self.assertIn("Проверена часть очереди", screen[0])
        action = parse_action(screen[1]["inline_keyboard"][0][0]["callback_data"])
        self.assertIsNotNone(action)
        second_screen = handle(self.user, action, (self.bot, "77"))
        action2 = parse_action(second_screen[1]["inline_keyboard"][0][0]["callback_data"])
        final = handle(self.user, action2, (self.bot, "77"))
        self.assertIn("Available question", final[0])
        self.assertNotIn("Available answer", final[0])
        with db(write=True) as c:
            c.execute("UPDATE learning_cards SET version=version+1 WHERE id=?", (ids[49],))
        stale = handle(self.user, action, (self.bot, "77"))
        self.assertIn("изменилась", stale[0])

    async def test_reminder_resumes_and_rechecks_exact_card_at_delivery(self):
        now = time.time() + 5
        ids = self.seed_queue(120, now)
        configure(self.user, self.bot, "77", "UTC", "00:00", None, None, 0)
        with db(write=True) as c:
            self.assertEqual(schedule_due(c, now), 0)
            self.assertEqual(schedule_due(c, now), 0)
            cursor = c.execute(
                "SELECT * FROM learning_reminder_scans WHERE user_id=?", (self.user,)
            ).fetchone()
            self.assertEqual(cursor["after_id"], ids[49])
            self.assertEqual(schedule_due(c, now + 5), 0)
            self.assertEqual(schedule_due(c, now + 10), 1)
            self.assertIsNone(
                c.execute(
                    "SELECT 1 FROM learning_reminder_scans WHERE user_id=?", (self.user,)
                ).fetchone()
            )
            day = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
            job = c.execute(
                "SELECT payload FROM jobs WHERE user_id=? AND dedupe_key=?",
                (self.user, "learning-reminder:" + day),
            ).fetchone()
            payload = json.loads(job["payload"])
            self.assertEqual(payload["learning_reminder_card"]["id"], ids[-1])
            self.assertNotIn("Available question", json.dumps(payload))
            self.assertTrue(allowed(c, self.user, payload, now + 10))
            c.execute(
                "UPDATE learning_cards SET archived=1,version=version+1 WHERE user_id=? AND id=?",
                (self.user, ids[-1]),
            )
            self.assertFalse(allowed(c, self.user, payload, now + 10))

    async def test_bot_can_restart_when_no_later_card_is_available(self):
        now = time.time()
        ids = self.seed_queue(60, now)
        with db(write=True) as c:
            c.execute("UPDATE learning_cards SET archived=1 WHERE id=?", (ids[-1],))
        first = handle(self.user, "review", (self.bot, "77"))
        action = parse_action(first[1]["inline_keyboard"][0][0]["callback_data"])
        last = handle(self.user, action, (self.bot, "77"))
        self.assertIn("До конца текущей очереди", last[0])
        self.assertEqual(parse_action(last[1]["inline_keyboard"][0][0]["callback_data"]), "review")

    async def test_disabled_or_reconfigured_reminder_clears_cursor(self):
        now = time.time() + 5
        self.seed_queue(60, now)
        configure(self.user, self.bot, "77", "UTC", "00:00", None, None, 0)
        with db(write=True) as c:
            schedule_due(c, now)
            self.assertIsNotNone(
                c.execute(
                    "SELECT 1 FROM learning_reminder_scans WHERE user_id=?", (self.user,)
                ).fetchone()
            )
        configure(self.user, self.bot, "77", "UTC", "00:00", None, None, 1)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute(
                    "SELECT 1 FROM learning_reminder_scans WHERE user_id=?", (self.user,)
                ).fetchone()
            )
        with db(write=True) as c:
            schedule_due(c, now + 5)
            self.assertIsNotNone(
                c.execute(
                    "SELECT 1 FROM learning_reminder_scans WHERE user_id=?", (self.user,)
                ).fetchone()
            )
        disable(self.user, 2)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute(
                    "SELECT 1 FROM learning_reminder_scans WHERE user_id=?", (self.user,)
                ).fetchone()
            )

    async def test_day_change_restarts_partial_scan(self):
        now = datetime(2031, 1, 1, 23, 59, 58, tzinfo=timezone.utc).timestamp()
        ids = self.seed_queue(60, now)
        configure(self.user, self.bot, "77", "UTC", "00:00", None, None, 0)
        with db(write=True) as c:
            self.assertEqual(schedule_due(c, now), 0)
            self.assertEqual(schedule_due(c, now + 5), 0)
            cursor = c.execute(
                "SELECT local_day,after_id FROM learning_reminder_scans WHERE user_id=?",
                (self.user,),
            ).fetchone()
            self.assertEqual((cursor["local_day"], cursor["after_id"]), ("2031-01-02", ids[49]))
            self.assertEqual(schedule_due(c, now + 10), 1)

    async def test_pre_send_discard_can_retry_but_unknown_delivery_cannot(self):
        now = time.time() + 5
        first_id = self.seed_queue(0, now)[0]
        configure(self.user, self.bot, "77", "UTC", "00:00", None, None, 0)
        day = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
        key = "learning-reminder:" + day
        second_id = str(uuid4())
        with db(write=True) as c:
            self.assertEqual(schedule_due(c, now), 1)
            topic = c.execute(
                "SELECT topic_id FROM learning_cards WHERE id=?", (first_id,)
            ).fetchone()["topic_id"]
            c.execute(
                "UPDATE learning_cards SET archived=1,version=version+1 WHERE id=?", (first_id,)
            )
            c.execute(
                "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
                (
                    second_id,
                    self.user,
                    topic,
                    "mistake",
                    "Second question",
                    "Answer",
                    "",
                    now,
                    now - 1,
                ),
            )
            c.execute(
                "UPDATE jobs SET status='completed',result=? WHERE user_id=? AND dedupe_key=?",
                (json.dumps({"status": "discarded"}), self.user, key),
            )
            self.assertEqual(schedule_due(c, now + 30), 1)
            retry_key = key + ":retry:1"
            retry = c.execute(
                "SELECT payload FROM jobs WHERE user_id=? AND dedupe_key=?", (self.user, retry_key)
            ).fetchone()
            self.assertEqual(
                json.loads(retry["payload"])["learning_reminder_card"]["id"], second_id
            )
            c.execute(
                "UPDATE jobs SET status='delivery_unknown' WHERE user_id=? AND dedupe_key=?",
                (self.user, retry_key),
            )
            self.assertEqual(schedule_due(c, now + 60), 0)
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM jobs WHERE user_id=? AND dedupe_key LIKE ?",
                    (self.user, key + "%"),
                ).fetchone()["n"],
                2,
            )

    async def test_worker_discards_invalid_selected_card_before_sending(self):
        from app.worker import dispatch

        now = time.time() + 1
        card_id = self.seed_queue(0, now)[0]
        configure(self.user, self.bot, "77", "UTC", "00:00", None, None, 0)
        day = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
        with db(write=True) as c:
            self.assertEqual(schedule_due(c, now), 1)
            job = dict(
                c.execute(
                    "SELECT * FROM jobs WHERE user_id=? AND dedupe_key=?",
                    (self.user, "learning-reminder:" + day),
                ).fetchone()
            )
            c.execute(
                "UPDATE learning_cards SET archived=1,version=version+1 WHERE user_id=? AND id=?",
                (self.user, card_id),
            )
        with patch("app.connectors.send_reply", new_callable=AsyncMock) as send:
            self.assertEqual(await dispatch(job), {"status": "discarded"})
            send.assert_not_awaited()

    async def test_queue_full_keeps_scan_position_for_retry(self):
        now = time.time() + 5
        ids = self.seed_queue(60, now)
        configure(self.user, self.bot, "77", "UTC", "00:00", None, None, 0)
        with db(write=True) as c:
            self.assertEqual(schedule_due(c, now), 0)
            with patch("app.service.enqueue", side_effect=HTTPException(429, "full")):
                self.assertEqual(schedule_due(c, now + 5), 0)
            saved = c.execute(
                "SELECT after_id FROM learning_reminder_scans WHERE user_id=?", (self.user,)
            ).fetchone()
            self.assertEqual(saved["after_id"], ids[49])
            self.assertEqual(schedule_due(c, now + 305), 1)

    async def test_discarded_retry_count_is_bounded(self):
        from app.learning_reminders import MAX_DISCARDED_RETRIES, reminder_key
        from app.service import enqueue

        day = "2030-01-01"
        base = "learning-reminder:" + day
        with db(write=True) as c:
            for attempt in range(MAX_DISCARDED_RETRIES + 1):
                key = base if attempt == 0 else f"{base}:retry:{attempt}"
                enqueue(c, self.user, "reply", {}, key)
                c.execute(
                    "UPDATE jobs SET status='completed',result=? WHERE user_id=? AND dedupe_key=?",
                    (json.dumps({"status": "discarded"}), self.user, key),
                )
            self.assertEqual(reminder_key(c, self.user, day), (None, False))

    async def test_keyset_pagination_preserves_equal_due_times(self):
        now = time.time()
        ids = self.seed_queue(7, now)
        with db(write=True) as c:
            c.execute("UPDATE learning_cards SET due_at=? WHERE user_id=?", (now - 1, self.user))
        with db(read_only=True) as c:
            first = due_page(c, self.user, now)
            cursor = first["next_cursor"]
            second = due_page(c, self.user, now, (cursor["after_due"], cursor["after_id"]))
        seen = [row["id"] for row in first["items"] + second["items"]]
        self.assertEqual(seen, sorted(ids))
        self.assertEqual(len(set(seen)), len(ids))

    async def test_reminder_account_batch_progresses_fairly(self):
        now = time.time() + 5
        with db(write=True) as c:
            for _ in range(21):
                user, source, subject, topic, card = (str(uuid4()) for _ in range(5))
                c.execute(
                    "INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", '["77"]')
                )
                c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (source, user, '["77"]'))
                c.execute(
                    "INSERT INTO learning_subjects VALUES(?,?,?,?,1,?)",
                    (subject, user, "Math", "math", now),
                )
                c.execute(
                    "INSERT INTO learning_topics VALUES(?,?,?,?,?,1,?)",
                    (topic, user, subject, "Topic", "topic", now),
                )
                c.execute(
                    "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
                    (card, user, topic, "mistake", "Question", "Answer", "", now, now - 1),
                )
                c.execute(
                    "INSERT INTO learning_reminders VALUES(?,1,?,?,?,?,?,?,?,?)",
                    (user, source, "77", "UTC", "00:00", None, None, 1, 0),
                )
            self.assertEqual(schedule_due(c, now), 20)
            self.assertEqual(schedule_due(c, now), 1)

    async def test_mini_app_pages_are_owner_scoped_and_do_not_reveal_answers(self):
        now = time.time()
        ids = self.seed_queue(7, now)
        token = mini_fixture.signed("synthetic")
        url = "/mini/" + self.bot
        first = await self.client.post(url + "/data", json={"init_data": token})
        self.assertEqual(first.status_code, 200, first.text)
        value = first.json()
        self.assertEqual([card["id"] for card in value["cards"]], ids[:5])
        self.assertTrue(all(card["source_unavailable"] for card in value["cards"]))
        with db(write=True) as c:
            c.execute("DELETE FROM learning_cards WHERE user_id=? AND id=?", (self.user, ids[4]))
        page = await self.client.post(
            url + "/cards/page", json={"init_data": token, **value["cards_next_cursor"]}
        )
        self.assertEqual(page.status_code, 200, page.text)
        self.assertEqual(page.headers["cache-control"], "private, no-store")
        self.assertEqual([card["id"] for card in page.json()["items"]], ids[5:])
        self.assertEqual(page.json()["items"][-1]["prompt"], "Available question")
        self.assertNotIn("answer", page.json()["items"][-1])
        self.assertIsNone(page.json()["next_cursor"])
        bad = await self.client.post(
            url + "/cards/page", json={"init_data": token, "after_due": now}
        )
        self.assertEqual(bad.status_code, 422)
        other = await self.client.post(
            url + "/cards/page",
            json={
                "init_data": mini_fixture.signed("synthetic", uid=88),
                **value["cards_next_cursor"],
            },
        )
        self.assertEqual(other.status_code, 403)
        with db(read_only=True) as c:
            self.assertEqual(due_page(c, self.other, now)["items"], [])
