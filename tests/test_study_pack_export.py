"""Tests for multi-format Study Pack and Anki card export."""

from __future__ import annotations

import hashlib
import json
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app import learning
from app.api_review import Card
from app.db import db, revision
from app.documents import export_pack
from app.learning_export import export_anki
from app.learning_linked import LINKED_PROMPT
from app.main import app
from app.models import Drill, Slide, StudyPack, Task
from app.provenance import add_origins
from app.service import add_task


class TestStudyPackAndCardsExport(unittest.TestCase):
    def setUp(self):
        self.user = str(uuid4())
        self.other = str(uuid4())
        self.raw_token = f"token-{self.user}"
        self.other_token = f"token-{self.other}"

        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_ENCRYPTION_KEY": "test-key-32-bytes-long-for-tests!!",
                "KNOWLY_STORAGE": "local",
            },
            clear=True,
        )
        self.env.start()

        with db(write=True) as c:
            for u, tok in [(self.user, self.raw_token), (self.other, self.other_token)]:
                c.execute(
                    "INSERT INTO users VALUES(?,?)", (u, hashlib.sha256(tok.encode()).hexdigest())
                )
                revision(c, u)

            self.task_id = add_task(
                c,
                self.user,
                Task(
                    title="Законы термодинамики",
                    duration_minutes=45,
                    deadline="2030-01-10T18:00:00Z",
                ),
            )

            self.resource_id = str(uuid4())
            self.pack = StudyPack(
                title="Термодинамика",
                summary="Основные начала термодинамики: сохранение энергии и возрастание энтропии.",
                slides=[
                    Slide(
                        title="Первое начало",
                        bullets=[
                            "Количество теплоты идет на изменение внутренней энергии и совершение работы",
                            "Q = Delta U + A",
                        ],
                    ),
                    Slide(
                        title="Второе начало",
                        bullets=[
                            "Теплота не может самопроизвольно переходить от холодного тела к горячему",
                            "Энтропия замкнутой системы не убывает",
                        ],
                    ),
                ],
                drills=[
                    Drill(
                        id="d_thermo_1",
                        question="Чему равно изменение внутренней энергии в изотермическом процессе?",
                        options=["Нулю", "Количеству теплоты", "Совершённой работе"],
                        answer_index=0,
                        explanation="В изотермическом процессе температура постоянна, поэтому Delta U = 0.",
                    )
                ],
            )
            c.execute(
                "INSERT INTO resources VALUES(?,?,?,?)",
                (self.resource_id, self.user, self.task_id, self.pack.model_dump_json()),
            )
            add_origins(
                c,
                self.user,
                "resource",
                self.resource_id,
                [{"kind": "user", "id": self.task_id, "scope": "source"}],
            )

        self.client = TestClient(app)

    def tearDown(self):
        self.env.stop()

    def test_export_pack_markdown(self):
        data = export_pack(self.pack, "markdown")
        text = data.decode("utf-8")

        self.assertIn("# Термодинамика", text)
        self.assertIn("Основные начала термодинамики", text)
        self.assertIn("## Первое начало", text)
        self.assertIn("- Q = Delta U + A", text)
        self.assertIn("## Вопросы для самопроверки", text)
        self.assertIn("### Вопрос 1:", text)
        self.assertIn("1. Нулю", text)
        self.assertIn("> **Пояснение:**", text)

        # "md" extension alias works identically
        data_md = export_pack(self.pack, "md")
        self.assertEqual(data, data_md)

    def test_export_pack_json(self):
        data = export_pack(self.pack, "json")
        parsed = json.loads(data.decode("utf-8"))

        self.assertEqual(parsed["title"], "Термодинамика")
        self.assertEqual(len(parsed["slides"]), 2)
        self.assertEqual(len(parsed["drills"]), 1)
        self.assertEqual(parsed["drills"][0]["id"], "d_thermo_1")

    def test_export_pack_anki(self):
        data = export_pack(self.pack, "anki")
        text = data.decode("utf-8")
        lines = [line for line in text.splitlines() if line.strip()]

        self.assertIn("#separator:tab", lines)
        self.assertIn("#tags column:3", lines)

        # Concept cards
        concept_cards = [line for line in lines if "Concept" in line]
        self.assertEqual(len(concept_cards), 2)
        self.assertIn("Первое начало", concept_cards[0])
        self.assertIn("Q = Delta U + A", concept_cards[0])

        # Drill cards
        drill_cards = [line for line in lines if "Drill" in line]
        self.assertEqual(len(drill_cards), 1)
        self.assertIn("Ответ: Нулю", drill_cards[0])
        self.assertIn("Пояснение: В изотермическом процессе", drill_cards[0])

    def test_http_study_station_export_all_formats(self):
        headers = {"Authorization": f"Bearer {self.raw_token}"}

        formats_expected = {
            "markdown": ("text/markdown; charset=utf-8", "knowly-study.md"),
            "md": ("text/markdown; charset=utf-8", "knowly-study.md"),
            "json": ("application/json", "knowly-study.json"),
            "anki": ("text/tab-separated-values; charset=utf-8", "knowly-study.tsv"),
            "tsv": ("text/tab-separated-values; charset=utf-8", "knowly-study.tsv"),
            "docx": (
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "knowly-study.docx",
            ),
            "pptx": (
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                "knowly-study.pptx",
            ),
        }

        for fmt, (expected_mime, expected_filename) in formats_expected.items():
            resp = self.client.get(
                f"/api/study-station/{self.task_id}/export/{fmt}", headers=headers
            )
            self.assertEqual(resp.status_code, 200, f"Format {fmt} failed: {resp.text}")
            self.assertEqual(resp.headers.get("Cache-Control"), "private, no-store")
            self.assertEqual(resp.headers.get("Content-Type"), expected_mime)
            self.assertIn(expected_filename, resp.headers.get("Content-Disposition", ""))

    def test_export_learning_cards_anki(self):
        # Create subjects, topics, and cards
        subj = learning.create_subject(self.user, "Физика")["id"]
        topic = learning.create_topic(self.user, subj, "Молекулярная физика")["id"]

        # Card 1: Normal flashcard
        learning.create_card(
            self.user,
            Card(
                topic_id=topic,
                kind="flashcard",
                prompt="Уравнение Менделеева-Клапейрона",
                answer="p * V = nu * R * T",
                note="R = 8.31 Дж/(моль*К)",
            ),
        )

        # Card 2: Mistake card
        learning.create_card(
            self.user,
            Card(
                topic_id=topic,
                kind="mistake",
                prompt="Постоянная Больцмана",
                answer="k = R / N_A",
                note="1.38 * 10^-23 Дж/К",
            ),
        )

        # Card 3: Linked card (should be skipped to prevent leakage of source material)
        linked_id = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO learning_cards(id, user_id, topic_id, kind, prompt, answer, note,"
                " created_at, due_at, box, version, archived) VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
                (
                    linked_id,
                    self.user,
                    topic,
                    "mistake",
                    LINKED_PROMPT,
                    "answer",
                    "note",
                    1000.0,
                    1000.0,
                ),
            )
            c.execute(
                "INSERT INTO learning_linked_cards VALUES(?,?,?,?,?)",
                (self.user, linked_id, self.task_id, self.resource_id, "hash123"),
            )

        # Export via helper
        data = export_anki(self.user)
        text = data.decode("utf-8")
        lines = [line for line in text.splitlines() if line.strip()]

        self.assertIn("#separator:tab", lines)
        self.assertIn("#tags column:3", lines)

        # Normal cards present
        self.assertTrue(any("Уравнение Менделеева-Клапейрона" in line for line in lines))
        self.assertTrue(any("Постоянная Больцмана" in line for line in lines))

        # Linked card excluded
        self.assertFalse(any(LINKED_PROMPT in line for line in lines))

        # Check tags formatting
        card_line = next(line for line in lines if "Уравнение Менделеева-Клапейрона" in line)
        parts = card_line.split("\t")
        self.assertEqual(len(parts), 3)
        self.assertIn("Knowly::Физика::Молекулярная_физика", parts[2])
        self.assertIn("flashcard", parts[2])

        # Filter by subject
        data_filtered = export_anki(self.user, subject_id=subj)
        self.assertIn("Уравнение Менделеева-Клапейрона", data_filtered.decode("utf-8"))

        # Filter by non-matching subject
        data_empty = export_anki(self.user, subject_id=str(uuid4()))
        self.assertEqual(len(data_empty.decode("utf-8").splitlines()), 3)  # Only metadata headers

    def test_http_api_export_cards_anki(self):
        subj = learning.create_subject(self.user, "Математика")["id"]
        topic = learning.create_topic(self.user, subj, "Геометрия")["id"]
        learning.create_card(
            self.user,
            Card(
                topic_id=topic,
                kind="flashcard",
                prompt="Теорема Пифагора",
                answer="a^2 + b^2 = c^2",
            ),
        )

        headers = {"Authorization": f"Bearer {self.raw_token}"}
        resp = self.client.get("/api/learning/export/anki", headers=headers)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("Cache-Control"), "private, no-store")
        self.assertEqual(
            resp.headers.get("Content-Type"), "text/tab-separated-values; charset=utf-8"
        )
        self.assertIn(
            'attachment; filename="knowly-cards.tsv"', resp.headers.get("Content-Disposition", "")
        )
        self.assertIn("Теорема Пифагора", resp.text)


if __name__ == "__main__":
    unittest.main()
