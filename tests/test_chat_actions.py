"""Tests for conversational task creation and updates in Telegram chat."""

from datetime import datetime
from zoneinfo import ZoneInfo

from app.db import db
from tests.test_calendar import CalendarFixture


class TestChatActions(CalendarFixture):
    def test_parse_create_intent(self):
        from app.chat_actions import parse_task_intent

        tz = ZoneInfo("Asia/Qyzylorda")
        now = datetime(2030, 1, 8, 10, 0, tzinfo=tz)

        # 1. Direct plan command
        intent = parse_task_intent(
            "Запланируй подготовку к физике на завтра в 16:00 на 45 минут", tz=tz, now=now
        )
        self.assertIsNotNone(intent)
        self.assertEqual(intent["action"], "create")
        self.assertIn("физик", intent["title"].lower())
        self.assertEqual(intent["subject"], "Физика")
        self.assertEqual(intent["duration_minutes"], 45)
        self.assertEqual(intent["deadline"].hour, 16)
        self.assertEqual(intent["deadline"].day, 9)

        # 2. Shorter add command
        intent2 = parse_task_intent(
            "Добавь задачу: выучить формулы по алгебре на 30 мин", tz=tz, now=now
        )
        self.assertIsNotNone(intent2)
        self.assertEqual(intent2["action"], "create")
        self.assertEqual(intent2["subject"], "Математика")
        self.assertEqual(intent2["duration_minutes"], 30)

    def test_parse_complete_intent(self):
        from app.chat_actions import parse_task_intent

        intent = parse_task_intent("Я сделал физику")
        self.assertIsNotNone(intent)
        self.assertEqual(intent["action"], "complete")
        self.assertIn("физик", intent["query"].lower())

        intent2 = parse_task_intent("Выполнил домашку по геометрии")
        self.assertIsNotNone(intent2)
        self.assertEqual(intent2["action"], "complete")
        self.assertIn("геометр", intent2["query"].lower())

    def test_parse_notes_intent(self):
        from app.chat_actions import parse_task_intent

        intent1 = parse_task_intent("Подготовь конспект по закону Кулона")
        self.assertIsNotNone(intent1)
        self.assertEqual(intent1["action"], "notes")
        self.assertIn("кулон", intent1["topic"].lower())
        self.assertEqual(intent1["subject"], "Физика")

        intent2 = parse_task_intent("Сделай шпаргалку по алгебре")
        self.assertIsNotNone(intent2)
        self.assertEqual(intent2["action"], "notes")
        self.assertEqual(intent2["subject"], "Математика")

        intent_audio = parse_task_intent("Озвучь конспект по физике")
        self.assertIsNotNone(intent_audio)
        self.assertEqual(intent_audio["action"], "notes")
        self.assertEqual(intent_audio["format"], "audio")

        intent_audio2 = parse_task_intent("Аудио по закону Кулона")
        self.assertIsNotNone(intent_audio2)
        self.assertEqual(intent_audio2["action"], "notes")
        self.assertEqual(intent_audio2["format"], "audio")

    def test_no_intent_for_general_questions(self):
        from app.chat_actions import parse_task_intent

        # Educational queries must NOT be falsely captured as task actions
        queries = [
            "Подскажи, какие формулы кинематики нужно повторить?",
            "Что такое закон Кулона и как он работает?",
            "Привет, как дела?",
            "Помоги решить уравнение x^2 + 5x + 6 = 0",
        ]
        for q in queries:
            self.assertIsNone(parse_task_intent(q), f"Failed for query: {q}")

    def test_execute_chat_action_create_and_complete(self):
        from app.chat_actions import execute_chat_action

        tz = ZoneInfo("Asia/Qyzylorda")
        now = datetime(2030, 1, 8, 10, 0, tzinfo=tz)

        with db(write=True) as c:
            # 1. Create task via natural text
            result = execute_chat_action(
                c,
                self.user,
                "Запланируй подготовку к физике на завтра в 17:00 на 45 минут",
                timezone_name="Asia/Qyzylorda",
                now=now,
            )
            self.assertIsNotNone(result)
            self.assertIn("Задача запланирована", result["text"])
            self.assertIn("reply_markup", result)
            task_id = result["task_id"]

            # Verify in DB
            row = c.execute("SELECT title, minutes FROM tasks WHERE id=?", (task_id,)).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["minutes"], 45)

            # 2. Complete task via natural text
            comp_result = execute_chat_action(
                c,
                self.user,
                "Сделал физику",
                timezone_name="Asia/Qyzylorda",
                now=now,
            )
            self.assertIsNotNone(comp_result)
            self.assertIn("выполнена", comp_result["text"].lower())

            # Verify status in DB
            status = c.execute(
                "SELECT status FROM task_details WHERE task_id=?", (task_id,)
            ).fetchone()["status"]
            self.assertEqual(status, "completed")

    def test_telegram_task_action_callbacks(self):
        import json
        from uuid import uuid4

        from app.models import Task
        from app.service import add_task
        from app.telegram_task_actions import handle, recognizes

        source_id = str(uuid4())
        channel_id = "test-chat-1001"
        binding = (source_id, channel_id)

        with db(write=True) as c:
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (source_id, self.user, "telegram", json.dumps([channel_id])),
            )
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,?)",
                (source_id, self.user, json.dumps([channel_id]), 1),
            )
            task_id = add_task(
                c,
                self.user,
                Task(
                    title="Подготовка к физике",
                    duration_minutes=45,
                    deadline="2030-01-09T18:00:00+05:00",
                    subject="Физика",
                ),
            )

        # 1. Recognizes callbacks
        self.assertTrue(recognizes(f"tc:{task_id}"))
        self.assertTrue(recognizes(f"tp:{task_id}"))
        self.assertTrue(recognizes(f"tx:{task_id}"))
        self.assertTrue(recognizes(f"tu:{task_id}"))

        # 2. Test complete callback tc:<id>
        text, markup = handle(self.user, f"tc:{task_id}", binding)
        self.assertIn("выполнена", text.lower())
        with db() as c:
            status = c.execute(
                "SELECT status FROM task_details WHERE task_id=?", (task_id,)
            ).fetchone()["status"]
            self.assertEqual(status, "completed")

        # 3. Test undo callback tu:<id>
        text, markup = handle(self.user, f"tu:{task_id}", binding)
        self.assertIn("возвращена в план", text.lower())
        with db() as c:
            status = c.execute(
                "SELECT status FROM task_details WHERE task_id=?", (task_id,)
            ).fetchone()["status"]
            self.assertEqual(status, "scheduled")

        # 4. Test postpone callback tp:<id>
        text, markup = handle(self.user, f"tp:{task_id}", binding)
        self.assertIn("перенесён на 1 час", text.lower())
        self.assertIn("19:00", text)
        with db() as c:
            dl = c.execute("SELECT deadline FROM tasks WHERE id=?", (task_id,)).fetchone()[
                "deadline"
            ]
            self.assertIn("14:00:00", dl)

        # 5. Test cancel callback tx:<id>
        text, markup = handle(self.user, f"tx:{task_id}", binding)
        self.assertIn("отменена", text.lower())
        with db() as c:
            status = c.execute(
                "SELECT status FROM task_details WHERE task_id=?", (task_id,)
            ).fetchone()["status"]
            self.assertEqual(status, "cancelled")

        # 6. Test study note callback sn:<id>
        text_sn, markup_sn = handle(self.user, f"sn:{task_id}", binding)
        self.assertIn("Подготовка к физике", text_sn)
        btns_sn = markup_sn["inline_keyboard"][0]
        self.assertTrue(any(b["callback_data"].startswith("k:fc:q:") for b in btns_sn))

    async def test_worker_processes_conversational_task_intent(self):
        import json
        from uuid import uuid4

        from app.worker import dispatch

        source_id = str(uuid4())
        channel_id = "test-chat-2002"
        message_id = str(uuid4())

        with db(write=True) as c:
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (source_id, self.user, "telegram", json.dumps([channel_id])),
            )
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,?)",
                (source_id, self.user, json.dumps([channel_id]), 1),
            )
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (
                    message_id,
                    self.user,
                    source_id,
                    "ev-1",
                    "Запланируй физику на завтра в 15:00 на 45 минут",
                ),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (
                    message_id,
                    self.user,
                    channel_id,
                    "ext-1",
                    "2030-01-08T10:00:00+00:00",
                    "incoming",
                ),
            )

        job = {
            "id": str(uuid4()),
            "user_id": self.user,
            "kind": "chat",
            "payload": json.dumps({"message_id": message_id}),
        }

        res = await dispatch(job)
        self.assertEqual(res, {"status": "reply_queued"})

        with db() as c:
            reply_job = c.execute(
                "SELECT payload FROM jobs WHERE user_id=? AND kind='reply'",
                (self.user,),
            ).fetchone()
            self.assertIsNotNone(reply_job)
            payload = json.loads(reply_job["payload"])
            self.assertIn("Задача запланирована", payload["text"])
            self.assertIn("inline_keyboard", payload["reply_markup"])
            callbacks = [
                b["callback_data"]
                for row in payload["reply_markup"]["inline_keyboard"]
                for b in row
            ]
            self.assertTrue(any(cb.startswith("k:tc:") for cb in callbacks))
            self.assertTrue(any(cb.startswith("k:tp:") for cb in callbacks))
            self.assertTrue(any(cb.startswith("k:tx:") for cb in callbacks))
            self.assertTrue(any(cb.startswith("k:sn:") for cb in callbacks))

    async def test_worker_processes_conversational_note_intent(self):
        import json
        from uuid import uuid4

        from app.worker import dispatch

        source_id = str(uuid4())
        channel_id = "test-chat-3003"
        message_id = str(uuid4())

        with db(write=True) as c:
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (source_id, self.user, "telegram", json.dumps([channel_id])),
            )
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,?)",
                (source_id, self.user, json.dumps([channel_id]), 1),
            )
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (message_id, self.user, source_id, "ev-2", "Подготовь конспект по закону Кулона"),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (
                    message_id,
                    self.user,
                    channel_id,
                    "ext-2",
                    "2030-01-08T10:00:00+00:00",
                    "incoming",
                ),
            )

        job = {
            "id": str(uuid4()),
            "user_id": self.user,
            "kind": "chat",
            "payload": json.dumps({"message_id": message_id}),
        }

        res = await dispatch(job)
        self.assertEqual(res, {"status": "reply_queued"})

        with db() as c:
            reply_job = c.execute(
                "SELECT payload FROM jobs WHERE user_id=? AND kind='reply' ORDER BY available_at DESC LIMIT 1",
                (self.user,),
            ).fetchone()
            self.assertIsNotNone(reply_job)
            payload = json.loads(reply_job["payload"])
            self.assertIn("Закон Кулона", payload["text"])
            self.assertIn("study_note_doc_id", payload)
            self.assertIn("context_origins", payload)
            self.assertTrue(payload.get("ai_response"))
            buttons = payload["reply_markup"]["inline_keyboard"][0]
            callbacks = [b["callback_data"] for b in buttons]
            self.assertTrue(any(cb.startswith("k:fc:q:") for cb in callbacks))

    def test_parse_notes_intent_with_specific_formats(self):
        from app.chat_actions import parse_task_intent

        intent_pdf = parse_task_intent("Подготовь конспект по закону Кулона в pdf")
        self.assertIsNotNone(intent_pdf)
        self.assertEqual(intent_pdf["action"], "notes")
        self.assertEqual(intent_pdf["format"], "pdf")
        self.assertIn("кулон", intent_pdf["topic"].lower())

        intent_docx = parse_task_intent("Сделай шпаргалку по физике в docx")
        self.assertIsNotNone(intent_docx)
        self.assertEqual(intent_docx["format"], "docx")

        intent_img = parse_task_intent("Инфографика по закону Кулона")
        self.assertIsNotNone(intent_img)
        self.assertEqual(intent_img["format"], "img")

        intent_html = parse_task_intent("Сделай конспект в html по геометрии")
        self.assertIsNotNone(intent_html)
        self.assertEqual(intent_html["format"], "html")

    def test_execute_chat_action_with_formats(self):
        from app.chat_actions import execute_chat_action

        with db(write=True) as c:
            # 1. Test PDF format
            res_pdf = execute_chat_action(c, self.user, "Подготовь конспект по закону Кулона в pdf")
            self.assertIsNotNone(res_pdf)
            self.assertEqual(res_pdf["document_export"]["format"], "pdf")
            all_buttons = [
                b["callback_data"]
                for row in res_pdf["reply_markup"]["inline_keyboard"]
                for b in row
            ]
            self.assertTrue(any(cb.startswith("k:fc:q:") for cb in all_buttons))

            # 2. Test Infographic format (no clutter buttons, photo export set)
            res_img = execute_chat_action(c, self.user, "Инфографика по закону Кулона")
            self.assertIsNotNone(res_img)
            self.assertIn("photo_export", res_img)
            self.assertIsNone(res_img.get("reply_markup"))

    def test_natural_photo_and_explanation_intents(self):
        from app.chat_actions import parse_task_intent

        # 1. Photo with application example
        intent_photo = parse_task_intent("можешь скинуть фото с примером применении кинематики")
        self.assertIsNotNone(intent_photo)
        self.assertEqual(intent_photo["action"], "notes")
        self.assertEqual(intent_photo["format"], "img")
        self.assertEqual(intent_photo["subject"], "Физика")

        # 2. Conversational variation with leading particle 'а' and 'сделать'
        intent_custom_photo = parse_task_intent(
            "а можешь сделать фото этого поезда в 2д и включить элементы кинематики"
        )
        self.assertIsNotNone(intent_custom_photo)
        self.assertEqual(intent_custom_photo["action"], "notes")
        self.assertEqual(intent_custom_photo["format"], "img")
        self.assertIn("поезда", intent_custom_photo["topic"].lower())

        # 3. Question mark at the end
        intent_q = parse_task_intent(
            "а можешь сделать фото этого поезда в 2д и включить элементы кинематики?"
        )
        self.assertIsNotNone(intent_q)
        self.assertEqual(intent_q["action"], "notes")
        self.assertEqual(intent_q["format"], "img")

        # 4. Direct drawing verb 'нарисуй'
        intent_draw = parse_task_intent("нарисуй этот поезд в 2д")
        self.assertIsNotNone(intent_draw)
        self.assertEqual(intent_draw["action"], "notes")
        self.assertEqual(intent_draw["format"], "img")

        # 5. Direct notes request
        intent_explain = parse_task_intent("сделай конспект по закону Ома")
        self.assertIsNotNone(intent_explain)
        self.assertEqual(intent_explain["action"], "notes")
        self.assertEqual(intent_explain["format"], "pdf")  # Zero-friction default!
        self.assertIn("ома", intent_explain["topic"].lower())

        # 6. Direct audio request
        intent_voice = parse_task_intent("озвучь закон Кулона")
        self.assertIsNotNone(intent_voice)
        self.assertEqual(intent_voice["action"], "notes")
        self.assertEqual(intent_voice["format"], "audio")

    async def test_deep_study_notes_with_structured_data(self):
        from app.chat_actions import execute_chat_action

        structured = {
            "title": "Закон Ома для участка цепи",
            "subject": "Физика",
            "formulas": ["I = U / R", "U = I * R"],
            "summary": "📌 Суть: Сила тока прямо пропорциональна напряжению...",
            "cards": [{"q": "Формула закона Ома?", "a": "I = U / R"}],
        }

        with db(write=True) as c:
            res = execute_chat_action(
                c,
                self.user,
                "сделай конспект по закону Ома",
                structured_data=structured,
            )
            self.assertIsNotNone(res)
            self.assertEqual(res["document_export"]["format"], "pdf")
            self.assertIn("Закон Ома", res["text"])
            self.assertIn("PDF-конспект", res["text"])
