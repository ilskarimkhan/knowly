"""Study Station webhook flow with providers and Telegram replaced by mocks."""

import time
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.db import changed, db
from app.models import StudyPack
from app.provenance import add_origins
from app.telegram_ui import parse_action
from tests import test_telegram_partial_actions as actions
from tests import test_telegram_ui as fixtures


class StudyUI(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.TelegramUI.asyncSetUp
    asyncTearDown = fixtures.TelegramUI.asyncTearDown
    post = fixtures.TelegramUI.post
    message = fixtures.TelegramUI.message
    callback = fixtures.TelegramUI.callback
    drain = fixtures.TelegramUI.drain
    task = actions.PartialActionsUI.task
    control = actions.PartialActionsUI.control

    def pack(self, **overrides):
        return StudyPack.model_validate(
            {
                "title": "Теорема Пифагора",
                "summary": "Квадрат гипотенузы равен сумме квадратов катетов.",
                "slides": [{"title": "Формула", "bullets": ["a² + b² = c²"]}],
                "drills": [
                    {
                        "id": "not-a-uuid/" + "q" * 100,
                        "question": "Катеты 3 и 4. Гипотенуза?",
                        "options": ["5", "7"],
                        "answer_index": 0,
                        "explanation": "3² + 4² = 25, √25 = 5.",
                    },
                    {
                        "id": "second",
                        "question": "Катеты 6 и 8. Гипотенуза?",
                        "options": ["10", "14"],
                        "answer_index": 0,
                        "explanation": "36 + 64 = 100.",
                    },
                ],
                **overrides,
            }
        )

    def resource(self, task, pack=None, origins=None):
        ident = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO resources VALUES(?,?,?,?)",
                (ident, self.user, task, (pack or self.pack()).model_dump_json()),
            )
            add_origins(
                c,
                self.user,
                "resource",
                ident,
                origins
                if origins is not None
                else [{"kind": "user", "id": task, "scope": "source"}],
            )
            changed(c, self.user, "resources.ready", task)
        return ident

    def text(self):
        return self.sent.call_args.args[3]

    def controls(self):
        values = []
        for row in self.sent.call_args.kwargs["reply_markup"]["inline_keyboard"]:
            for button in row:
                value = button["callback_data"]
                self.assertLessEqual(len(value.encode()), 64)
                self.assertIsNotNone(parse_action(value), value)
                values.append(value[2:])
        return values

    async def test_mindmap_navigation_and_revoked_resource(self):
        task = await self.task()
        resource = self.resource(task)
        await self.callback("st:" + task)
        self.assertIn(f"sm:0:0:{resource}", self.controls())
        await self.callback(f"sm:0:0:{resource}")
        self.assertIn("Формула", self.text())
        self.assertIn("a² + b² = c²", self.text())
        with db(write=True) as c:
            c.execute("DELETE FROM resources WHERE user_id=? AND id=?", (self.user, resource))
        await self.callback(f"sm:0:0:{resource}")
        self.assertIn("недоступна", self.text())

    async def test_open_read_quiz_duplicate_answer_and_next_question_no_ai(self):
        task = await self.task()
        resource = self.resource(task)
        with patch("app.ai.ai.generate", new_callable=AsyncMock) as ai:
            await self.callback("t:" + task)
            self.assertIn("st:" + task, self.controls())
            await self.callback("st:" + task)
            await self.callback(self.control("s:m:"))
            self.assertIn("Квадрат гипотенузы", self.text())
            await self.callback(f"s:l:0:{resource}")
            self.assertIn("a² + b²", self.text())
            await self.callback(f"s:q:0:0:{resource}")
            self.assertNotIn("Правильный ответ", self.text())
            self.assertNotIn("3² + 4² = 25", self.text())
            answer = self.control("sa:")
            self.controls()
            await self.callback(answer)
            await self.drain()
            self.assertIn("✅ Ответ верный", self.text())
            await self.callback(answer)
            await self.drain()
            await self.callback(f"sa:0:1:{resource}")
            await self.drain()
            self.assertIn("✅ Ответ верный", self.text())
            with db() as c:
                self.assertEqual(
                    c.execute(
                        "SELECT count(*) AS n FROM attempts WHERE user_id=?", (self.user,)
                    ).fetchone()["n"],
                    1,
                )
            await self.callback(f"s:q:1:0:{resource}")
            self.assertIn("Катеты 6 и 8", self.text())
            ai.assert_not_awaited()

    async def test_generation_explicit_separate_consent_and_one_compute_job(self):
        task = await self.task()
        with db(write=True) as c:
            for purpose in ("chat", "extraction"):
                c.execute(
                    "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                    (self.user, "groq", purpose, time.time() + 3600),
                )
        with (
            patch(
                "app.service.ai.generate", new_callable=AsyncMock, return_value=self.pack()
            ) as ai,
            patch("app.knowledge.retrieve", new_callable=AsyncMock, return_value={"items": []}),
        ):
            await self.callback("st:" + task)
            await self.callback(self.control("sg:"))
            await self.drain()
            ai.assert_not_awaited()
            self.assertIn("отдельное разрешение", self.text())
            await self.callback("sr:" + task)
            await self.callback(self.control("sy:"))
            await self.drain()
            with db() as c:
                self.assertIsNotNone(
                    c.execute(
                        "SELECT 1 FROM cloud_grants WHERE user_id=? AND purpose='study'",
                        (self.user,),
                    ).fetchone()
                )
            generation = self.control("sg:")
            await self.callback(generation)
            await self.callback(generation)
            await self.drain()
            ai.assert_awaited_once()
            self.assertIn("Учебные материалы готовы", self.text())
            with db() as c:
                self.assertEqual(
                    c.execute(
                        "SELECT count(*) AS n FROM jobs WHERE user_id=? AND kind='study'",
                        (self.user,),
                    ).fetchone()["n"],
                    1,
                )
            await self.callback("st:" + task)
            self.assertIn("Теорема Пифагора", self.text())

    async def test_resource_callback_account_binding_and_version_guards(self):
        task = await self.task()
        resource = self.resource(task)
        await self.callback(f"s:f:0:0:{resource}")
        self.assertNotIn("Правильный ответ", self.text())
        await self.callback(f"s:q:0:0:{resource}")
        self.sent.reset_mock()
        await self.callback(f"s:q:0:0:{resource}", actor=88, channel=88)
        self.sent.assert_not_awaited()
        with db(write=True) as c:
            c.execute("DELETE FROM resources WHERE id=?", (resource,))
        await self.callback(f"sa:0:0:{resource}")
        await self.drain()
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM attempts WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )

    async def test_revocation_blocks_read_answer_export_and_queued_delivery(self):
        task = await self.task()
        resource = self.resource(task)
        from app.telegram_study import handle
        from app.telegram_ui import delivery_allowed
        from app.worker import reply_context

        screen = handle(self.user, "st:" + task, (self.source, "77"))
        with db(write=True) as c:
            c.execute("INSERT INTO origin_tombstones VALUES(?,?,?)", (self.user, "user", task))
        self.assertFalse(delivery_allowed(self.user, screen))
        self.assertIsNone(
            reply_context(
                self.user,
                {
                    "source_id": self.source,
                    "channel_id": "77",
                    "context_origins": screen.context_origins,
                },
            )
        )
        for path in (f"/api/study-station/{task}", f"/api/study-station/{task}/export/docx"):
            response = await self.client.get(path)
            self.assertEqual(response.status_code, 403, response.text)
        await self.callback(f"sa:0:0:{resource}")
        await self.drain()
        with db() as c:
            self.assertIsNone(
                c.execute("SELECT id FROM attempts WHERE user_id=?", (self.user,)).fetchone()
            )

    async def test_pagination_preserves_unicode_and_stale_warning(self):
        from app.telegram_study import pages

        original = "📚" * 3500 + "конец"
        split = pages(original)
        self.assertEqual("".join(split), original)
        self.assertTrue(all(len(value.encode("utf-16-le")) // 2 <= 2800 for value in split))
        task = await self.task()
        resource = self.resource(task, self.pack(summary=original))
        current = (await self.client.get("/api/tasks/" + task)).json()
        response = await self.client.patch(
            "/api/tasks/" + task,
            json={"expected_revision": current["revision"], "title": "Новая тема"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        await self.callback(f"s:m:0:{resource}")
        self.assertIn("могут быть устаревшими", self.text())
        self.assertLess(len(self.text().encode("utf-16-le")) // 2, 4096)
        self.controls()
        await self.callback(self.control("s:m:1:"))
        self.assertIn("страница 2", self.text())

    async def test_resource_removed_after_render_is_not_delivered(self):
        from app.telegram_study import handle
        from app.telegram_ui import delivery_allowed
        from app.worker import reply_context

        task = await self.task()
        resource = self.resource(task)
        screen = handle(self.user, f"s:m:0:{resource}", (self.source, "77"))
        with db(write=True) as c:
            c.execute("DELETE FROM resources WHERE id=? AND user_id=?", (resource, self.user))
        self.assertFalse(delivery_allowed(self.user, screen))
        self.assertIsNone(
            reply_context(
                self.user,
                {
                    "source_id": self.source,
                    "channel_id": "77",
                    "context_origins": screen.context_origins,
                    "study_resource": screen.study_resource,
                },
            )
        )

    async def test_expired_grant_cannot_create_materials_or_self_renew(self):
        from fastapi import HTTPException

        from app.telegram_study import handle

        task = await self.task()
        with self.assertRaises(HTTPException) as caught:
            handle(
                self.user,
                "sy:" + task,
                (self.source, "77"),
                job_id="old",
                requested_at=time.time() - 700,
            )
        self.assertEqual(caught.exception.status_code, 409)
        with db(write=True) as c:
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                (self.user, "groq", "study", time.time() - 1),
            )
        with patch("app.service.ai.generate", new_callable=AsyncMock) as ai:
            await self.callback("st:" + task)
            await self.callback(self.control("sg:"))
            await self.drain()
            ai.assert_not_awaited()
            with db() as c:
                self.assertIsNone(
                    c.execute(
                        "SELECT id FROM jobs WHERE user_id=? AND kind='study'", (self.user,)
                    ).fetchone()
                )

    async def test_new_denied_origin_blocks_previously_rendered_screen(self):
        from fastapi import HTTPException

        from app.study_station import load
        from app.telegram_study import handle
        from app.telegram_ui import delivery_allowed
        from app.worker import reply_context

        task = await self.task()
        resource = self.resource(task)
        screen = handle(self.user, f"s:m:0:{resource}", (self.source, "77"))
        with db(write=True) as c:
            add_origins(
                c,
                self.user,
                "resource",
                resource,
                [{"kind": "unverified", "id": "new-origin", "scope": "source"}],
            )
            with self.assertRaises(HTTPException):
                load(c, self.user, task)
        self.assertFalse(delivery_allowed(self.user, screen))
        self.assertIsNone(
            reply_context(
                self.user,
                {
                    "source_id": self.source,
                    "channel_id": "77",
                    "context_origins": screen.context_origins,
                    "study_resource": screen.study_resource,
                },
            )
        )

    async def test_legacy_resource_explains_block_without_inference(self):
        task = await self.task()
        self.resource(task, origins=[])
        with patch("app.service.ai.generate", new_callable=AsyncMock) as ai:
            await self.callback("st:" + task)
            self.assertIn("Источники этого старого учебного набора не сохранены", self.text())
            self.assertNotIn("Теорема Пифагора", self.text())
            ai.assert_not_awaited()

    async def test_study_work_is_in_typing_inventory_without_api_jobs(self):
        from app.service import enqueue
        from app.telegram_activity import active_chats

        task = await self.task()
        with db(write=True) as c:
            enqueue(
                c,
                self.user,
                "study",
                {"source_id": self.source, "channel_id": "77", "task_id": task},
                "typing-study",
            )
            enqueue(c, self.user, "study", {"task_id": task}, "api-study")
        self.assertEqual(
            active_chats(), [{"user_id": self.user, "source_id": self.source, "channel_id": "77"}]
        )

    async def test_failure_is_visible_and_retry_is_explicit(self):
        from fastapi import HTTPException

        task = await self.task()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                (self.user, "groq", "study", time.time() + 3600),
            )
        await self.callback("st:" + task)
        with patch(
            "app.service.study_pack",
            new_callable=AsyncMock,
            side_effect=HTTPException(403, "revoked"),
        ) as ai:
            await self.callback(self.control("sg:"))
            await self.drain()
            self.assertIn("Генерация учебных материалов не завершена", self.text())
            ai.assert_awaited_once()
            await self.callback(self.control("st:"))
            await self.callback(self.control("sg:"))
            await self.drain()
            self.assertEqual(ai.await_count, 2)


class CallbackGrammar(unittest.TestCase):
    def test_malformed_callbacks_and_read_write_partition(self):
        from app.telegram_study import navigation, recognizes

        ident = str(uuid4())
        for action in (f"s:q:0:0:{ident}", f"st:{ident}", f"sg:123456:{ident}", f"sa:14:5:{ident}"):
            self.assertTrue(recognizes(action), action)
            self.assertEqual(parse_action("k:" + action), action)
        for action in (
            "s",
            "s:q",
            f"s:q:-1:0:{ident}",
            f"s:q:15:0:{ident}",
            f"sa:0:6:{ident}",
            f"s:q:00:0:{ident}",
            f"sg:1:{ident.upper()}",
        ):
            self.assertFalse(recognizes(action), action)
        self.assertTrue(navigation(f"s:q:0:0:{ident}"))
        self.assertFalse(navigation(f"sa:0:0:{ident}"))
