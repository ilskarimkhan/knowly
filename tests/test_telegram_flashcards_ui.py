"""Unit tests for interactive in-chat flashcards UI."""

import json
from uuid import uuid4

from app.db import db
from tests.test_calendar import CalendarFixture


class TestTelegramFlashcardsUI(CalendarFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.source_id = str(uuid4())
        self.channel_id = "test-flashcard-channel"
        self.binding = (self.source_id, self.channel_id)

        with db(write=True) as c:
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (self.source_id, self.user, "telegram", json.dumps([self.channel_id])),
            )
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,?)",
                (self.source_id, self.user, json.dumps([self.channel_id]), 1),
            )

    def test_flashcards_navigation_flow(self):
        from app.telegram_study_notes import handle, recognizes

        doc_id = str(uuid4())
        cards = [
            {"q": "Чему равна сила Кулона?", "a": "F = k * q1 * q2 / r^2"},
            {"q": "В чем измеряется заряд?", "a": "В Кулонах (Кл)"},
        ]
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (
                    doc_id,
                    self.user,
                    "Конспект: Закон Кулона",
                    "txt",
                    json.dumps({"cards": cards}, ensure_ascii=False),
                    "Текст конспекта",
                ),
            )

        # 1. Recognizes callbacks
        self.assertTrue(recognizes(f"fc:q:{doc_id}:0"))
        self.assertTrue(recognizes(f"fc:a:{doc_id}:0"))
        self.assertTrue(recognizes(f"fc:done:{doc_id}"))

        # 2. View Question 1
        text, markup = handle(self.user, f"fc:q:{doc_id}:0", self.binding)
        self.assertIn("Карточка 1 из 2", text)
        self.assertIn("Чему равна сила Кулона?", text)
        btns = markup["inline_keyboard"][0]
        self.assertEqual(btns[0]["callback_data"], f"k:fc:a:{doc_id}:0")

        # 3. Reveal Answer 1
        text_ans, markup_ans = handle(self.user, f"fc:a:{doc_id}:0", self.binding)
        self.assertIn("F = k * q1 * q2 / r^2", text_ans)
        btns_ans = markup_ans["inline_keyboard"][0]
        self.assertEqual(btns_ans[0]["callback_data"], f"k:fc:q:{doc_id}:1")

        # 4. View Question 2
        text_q2, markup_q2 = handle(self.user, f"fc:q:{doc_id}:1", self.binding)
        self.assertIn("Карточка 2 из 2", text_q2)
        self.assertIn("В чем измеряется заряд?", text_q2)

        # 5. Reveal Answer 2 (last card)
        text_ans2, markup_ans2 = handle(self.user, f"fc:a:{doc_id}:1", self.binding)
        self.assertIn("В Кулонах", text_ans2)
        btns_ans2 = markup_ans2["inline_keyboard"][0]
        self.assertEqual(btns_ans2[0]["callback_data"], f"k:fc:done:{doc_id}")

        # 6. Complete flashcard session
        text_done, markup_done = handle(self.user, f"fc:done:{doc_id}", self.binding)
        self.assertIn("повторили все 2 карточек", text_done)
        btns_done = markup_done["inline_keyboard"][0]
        self.assertEqual(btns_done[0]["callback_data"], f"k:fc:q:{doc_id}:0")
