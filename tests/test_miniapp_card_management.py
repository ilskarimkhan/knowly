"""Owner-scoped management of future and archived review cards."""

import hashlib
import time
import unittest
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.db import db
from app.learning_linked import LINKED_PROMPT
from tests import test_connector_regressions as fixture
from tests.test_miniapp import signed


class MiniCardManagement(unittest.IsolatedAsyncioTestCase):
    asyncTearDown = fixture.ConnectorRegressions.asyncTearDown
    source = fixture.ConnectorRegressions.source

    async def asyncSetUp(self):
        await fixture.ConnectorRegressions.asyncSetUp(self)
        self.bot, credentials = await self.source("telegram", ["77"])
        self.init = signed(credentials["bot_token"])
        self.url = f"/mini/{self.bot}"

    async def post(self, path, **data):
        return await self.client.post(self.url + path, json={"init_data": self.init, **data})

    async def create(self, index=0):
        response = await self.post(
            "/card/create",
            subject="Математика",
            topic="Алгебра",
            prompt=f"Вопрос {index}",
            answer=f"Ответ {index}",
            request_id=str(uuid4()),
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["id"]

    async def test_manage_future_cards_pagination_edit_archive_restore_delete(self):
        cards = [await self.create(i) for i in range(7)]
        with db(write=True) as c:
            c.execute(
                "UPDATE learning_cards SET due_at=? WHERE user_id=?",
                (time.time() + 86400, self.user),
            )
        first = await self.post("/cards/manage", archived=False)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.headers["cache-control"], "private, no-store")
        body = first.json()
        self.assertEqual(len(body["items"]), 5)
        self.assertTrue(all("answer" not in item and "note" not in item for item in body["items"]))
        self.assertEqual(body["items"][0]["subject"], "Математика")
        second = await self.post("/cards/manage", archived=False, **body["next_cursor"])
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(
            {item["id"] for item in body["items"] + second.json()["items"]}, set(cards)
        )
        card = body["items"][0]
        opened = await self.post("/card/manage", card_id=card["id"])
        self.assertEqual(opened.status_code, 200, opened.text)
        old = opened.json()
        self.assertFalse(old["linked"])
        edit = dict(
            card_id=card["id"],
            expected_version=old["version"],
            prompt="Новый вопрос",
            answer="Новый ответ",
            note="Пояснение",
        )
        saved = await self.post("/card/edit", **edit)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertLessEqual(saved.json()["due_at"], time.time())
        self.assertEqual((await self.post("/card/edit", **edit)).status_code, 409)
        updated = await self.post("/card/manage", card_id=card["id"])
        self.assertEqual(updated.json()["answer"], "Новый ответ")
        version = updated.json()["version"]
        archived = await self.post(
            "/card/archive", card_id=card["id"], expected_version=version, archived=True
        )
        self.assertEqual(archived.status_code, 200, archived.text)
        archive_page = await self.post("/cards/manage", archived=True)
        self.assertEqual([item["id"] for item in archive_page.json()["items"]], [card["id"]])
        self.assertEqual((await self.post("/card", card_id=card["id"])).status_code, 404)
        self.assertEqual((await self.post("/card/manage", card_id=card["id"])).status_code, 200)
        restored = await self.post(
            "/card/archive",
            card_id=card["id"],
            expected_version=archived.json()["version"],
            archived=False,
        )
        self.assertEqual(restored.status_code, 200, restored.text)
        deletion = dict(card_id=card["id"], expected_version=restored.json()["version"])
        self.assertEqual(
            (await self.post("/card/delete", **deletion, confirm_delete=False)).status_code, 422
        )
        self.assertEqual(
            (await self.post("/card/delete", **deletion, confirm_delete=1)).status_code, 422
        )
        deleted = await self.post("/card/delete", **deletion, confirm_delete=True)
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual((await self.post("/card/manage", card_id=card["id"])).status_code, 404)

    async def test_unavailable_and_inconsistent_linked_cards_never_reveal_content(self):
        ident = await self.create()
        with db(write=True) as c:
            c.execute(
                "UPDATE learning_cards SET prompt=?,answer=? WHERE user_id=? AND id=?",
                (LINKED_PROMPT, "секрет", self.user, ident),
            )
            c.execute(
                "INSERT INTO learning_linked_cards VALUES(?,?,?,?,?)",
                (self.user, ident, str(uuid4()), str(uuid4()), "f" * 64),
            )
        listed = await self.post("/cards/manage", archived=False)
        self.assertEqual(listed.status_code, 200, listed.text)
        item = listed.json()["items"][0]
        self.assertTrue(item["linked"])
        self.assertTrue(item["source_unavailable"])
        self.assertNotIn("секрет", listed.text)
        self.assertIn((await self.post("/card/manage", card_id=ident)).status_code, (403, 404, 409))
        edit = await self.post(
            "/card/edit",
            card_id=ident,
            expected_version=item["version"],
            prompt="Новый",
            answer="Ответ",
            note="",
        )
        self.assertEqual(edit.status_code, 409, edit.text)
        with db(write=True) as c:
            c.execute(
                "UPDATE learning_cards SET prompt=? WHERE user_id=? AND id=?",
                ("скрытый исходный текст", self.user, ident),
            )
        listed = await self.post("/cards/manage", archived=False)
        self.assertTrue(listed.json()["items"][0]["source_unavailable"])
        self.assertNotIn("скрытый исходный текст", listed.text)
        self.assertEqual((await self.post("/card/manage", card_id=ident)).status_code, 403)

    async def test_linked_card_is_read_only_and_revocation_hides_its_content(self):
        from app.learning_linked import question_hash
        from app.models import StudyPack, Task
        from app.provenance import add_origins, origins_for
        from app.service import add_task

        ident = await self.create()
        resource = str(uuid4())
        pack = StudyPack(
            title="Сложение",
            summary="Практика",
            slides=[{"title": "Пример", "bullets": ["2+2=4"]}],
            drills=[
                {
                    "id": "q1",
                    "question": "Сколько будет 2+2?",
                    "options": ["3", "4"],
                    "answer_index": 1,
                    "explanation": "Четыре",
                }
            ],
        )
        with db(write=True) as c:
            task = add_task(
                c,
                self.user,
                Task(
                    title="Задача",
                    duration_minutes=30,
                    deadline=datetime.now(timezone.utc) + timedelta(days=2),
                ),
            )
            c.execute(
                "INSERT INTO resources VALUES(?,?,?,?)",
                (resource, self.user, task, pack.model_dump_json()),
            )
            add_origins(c, self.user, "resource", resource, origins_for(c, self.user, "task", task))
            c.execute(
                "UPDATE learning_cards SET prompt=?,answer='' WHERE user_id=? AND id=?",
                (LINKED_PROMPT, self.user, ident),
            )
            c.execute(
                "INSERT INTO learning_linked_cards VALUES(?,?,?,?,?)",
                (self.user, ident, task, resource, question_hash("q1")),
            )
        listed = await self.post("/cards/manage", archived=False)
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json()["items"][0]["prompt"], "Сколько будет 2+2?")
        self.assertTrue(listed.json()["items"][0]["linked"])
        self.assertNotIn('"answer"', listed.text)
        detail = await self.post("/card/manage", card_id=ident)
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["answer"], "4")
        edit = await self.post(
            "/card/edit", card_id=ident, expected_version=1, prompt="Заменить", answer="5"
        )
        self.assertEqual(edit.status_code, 409, edit.text)
        with db(write=True) as c:
            c.execute("DELETE FROM resources WHERE user_id=? AND id=?", (self.user, resource))
        after = await self.post("/cards/manage", archived=False)
        self.assertTrue(after.json()["items"][0]["source_unavailable"])
        self.assertNotIn("Сколько будет 2+2?", after.text)
        self.assertIn((await self.post("/card/manage", card_id=ident)).status_code, (403, 404, 409))

    async def test_foreign_card_and_revoked_binding_are_denied(self):
        from fastapi import HTTPException

        from app.api_review import Card, EditCard
        from app.learning import create_card, create_subject, create_topic, delete_card, update_card

        ident = await self.create()
        other = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)", (other, hashlib.sha256(other.encode()).hexdigest())
            )
            own = dict(c.execute("SELECT * FROM learning_cards WHERE id=?", (ident,)).fetchone())
        subject = create_subject(other, "Личный предмет")["id"]
        topic = create_topic(other, subject, "Личная тема")["id"]
        foreign = create_card(
            other,
            Card(topic_id=topic, kind="flashcard", prompt="Чужой вопрос", answer="Чужой ответ"),
        )["id"]
        listing = await self.post("/cards/manage", archived=False)
        self.assertNotIn(foreign, listing.text)
        self.assertEqual((await self.post("/card/manage", card_id=foreign)).status_code, 404)
        self.assertEqual(
            (
                await self.post(
                    "/card/delete", card_id=foreign, expected_version=1, confirm_delete=True
                )
            ).status_code,
            404,
        )
        with db(write=True) as c:
            c.execute("UPDATE source_options SET enabled=0 WHERE source_id=?", (self.bot,))
        self.assertEqual((await self.post("/cards/manage", archived=False)).status_code, 403)
        edit = EditCard(
            topic_id=own["topic_id"],
            kind=own["kind"],
            prompt="Изменить",
            answer="Ответ",
            note="",
            expected_version=own["version"],
        )
        with self.assertRaises(HTTPException) as error:
            update_card(self.user, ident, edit, binding=(self.bot, "77"))
        self.assertEqual(error.exception.status_code, 403)
        with self.assertRaises(HTTPException) as error:
            delete_card(self.user, ident, own["version"], binding=(self.bot, "77"))
        self.assertEqual(error.exception.status_code, 403)

    async def test_management_input_validation_rejects_unsafe_cursor_and_blank_content(self):
        ident = await self.create()
        self.assertEqual((await self.post("/cards/manage", after_id=str(uuid4()))).status_code, 422)
        self.assertEqual((await self.post("/cards/manage", archived=1)).status_code, 422)
        self.assertEqual(
            (
                await self.post(
                    "/card/edit", card_id=ident, expected_version=1, prompt=" ", answer="Ответ"
                )
            ).status_code,
            422,
        )
