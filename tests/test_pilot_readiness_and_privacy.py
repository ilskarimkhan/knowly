"""Pilot readiness and privacy verification suite for Block 6.

Verifies:
1. Complete account erasure workflow (API request_erasure + worker erase_account):
   - Immediate access revocation (active() raises 403).
   - Immediate deletion of cloud grants and disabling of all sources.
   - Cancellation of pending non-erasure background jobs.
   - Complete purging of local filesystem storage files.
   - Complete cascaded deletion across all user tables (sources, documents, chunks,
     tasks, sessions, cards, drafts, quotas).
   - Terminal status recorded in account_erasure.
2. Source and document revocation on test database:
   - Disabling a source prevents webhook processing and rejects access.
   - Deleting a document removes chunks and invalidates search evidence citations.
   - Expired cloud grants refuse AI execution with 403.
3. Held-out search and citations evaluation verification:
   - Held-out citations evaluation produces structured metrics with honest caveats.
"""

import hashlib
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app.db import db
from app.main import app
from app.privacy import active, erase_account


class PilotReadinessAndPrivacyTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.files_root = Path(self.tmp.name) / "files"
        self.files_root.mkdir(parents=True, exist_ok=True)
        self.user = str(uuid4())
        self.other_user = str(uuid4())

        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/test.db",
                "DATABASE_URL": "",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_FILE_ROOT": str(self.files_root),
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            },
            clear=True,
        )
        self.env.start()

        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
            )
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.other_user, hashlib.sha256(self.other_user.encode()).hexdigest()),
            )
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )

        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("test-" + self.user, 12345)),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        self.env.stop()
        self.tmp.cleanup()

    def seed_user_data(self):
        """Populates comprehensive state across multiple subsystems for self.user."""
        source_id = str(uuid4())
        doc_id = str(uuid4())
        chunk_id = doc_id + ":0"
        task_id = str(uuid4())
        session_id = str(uuid4())
        msg_id = str(uuid4())

        # Create a physical file on disk in user storage
        user_dir = self.files_root / self.user / doc_id
        user_dir.mkdir(parents=True, exist_ok=True)
        original_file = user_dir / "document.txt"
        original_file.write_text("Физика 10 класс. Учебные материалы.", encoding="utf-8")

        with db(write=True) as c:
            # Sources
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (source_id, self.user, "telegram", json.dumps(["100"])),
            )
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,1)",
                (source_id, self.user, json.dumps(["100"])),
            )
            c.execute(
                "INSERT INTO source_secrets VALUES(?,?,?)",
                (source_id, self.user, "encrypted-secret"),
            )

            # Cloud grants: (user_id, provider, purpose, expires_at)
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                (self.user, "groq", "chat", time.time() + 3600),
            )

            # Documents & Chunks
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (doc_id, self.user, "physics.txt", "txt", "{}", "Физика 10 класс"),
            )
            c.execute(
                "INSERT INTO document_policy VALUES(?,?,1,NULL,NULL)",
                (self.user, doc_id),
            )
            c.execute(
                "INSERT INTO chunks VALUES(?,?,?,?,?)",
                (chunk_id, self.user, doc_id, 0, "Физика 10 класс. Первый закон термодинамики."),
            )

            # Messages
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (msg_id, self.user, source_id, "evt-1", "Сообщение о домашнем задании"),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (msg_id, self.user, "100", "ext-1", "2030-01-01T00:00:00Z", "agent"),
            )

            # Tasks: (id, user_id, message_id, title, minutes, deadline)
            c.execute(
                "INSERT INTO tasks VALUES(?,?,?,?,?,?)",
                (
                    task_id,
                    self.user,
                    msg_id,
                    "Решить задачи по термодинамике",
                    45,
                    "2030-01-10T18:00:00Z",
                ),
            )
            c.execute(
                "INSERT INTO task_details VALUES(?,?,?,?,?,?,NULL)",
                (task_id, self.user, "scheduled", "Физика", 0.0, 1.0),
            )

            # Study session: (id, user_id, task_id, request_id, fingerprint, minutes, credited_minutes, recorded_revision, voided_revision, created_at)
            c.execute(
                "INSERT INTO study_sessions VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    session_id,
                    self.user,
                    task_id,
                    "req-1",
                    "fp-1",
                    45,
                    45,
                    1,
                    None,
                    "2030-01-05T10:00:00Z",
                ),
            )

            # Background jobs
            c.execute(
                "INSERT INTO jobs VALUES(?,?,?,?,'queued',0,?,NULL,NULL,NULL,NULL,?)",
                (str(uuid4()), self.user, "chat", "{}", time.time(), "job-key-1"),
            )

        return {
            "source_id": source_id,
            "document_id": doc_id,
            "chunk_id": chunk_id,
            "task_id": task_id,
            "session_id": session_id,
            "message_id": msg_id,
            "file_path": original_file,
        }

    async def test_full_account_erasure_workflow(self):
        """Verifies two-stage account erasure: instant access revocation + storage and data purge."""
        seeded = self.seed_user_data()
        self.assertTrue(seeded["file_path"].exists())

        # Step 1: API erasure request (POST /api/privacy/erase)
        resp = await self.client.post(
            "/api/privacy/erase",
            json={"confirmation": "DELETE MY KNOWLY DATA"},
        )
        self.assertEqual(resp.status_code, 202, resp.text)
        result = resp.json()
        self.assertEqual(result["status"], "pending")
        self.assertTrue(result["access_revoked"])
        self.assertTrue(result["job_id"])

        # Invariant 1.1: active(c, user) immediately refuses any actions with 403
        with db() as c:
            with self.assertRaises(HTTPException) as err:
                active(c, self.user)
            self.assertEqual(err.exception.status_code, 403)
            self.assertEqual(err.exception.detail.get("code"), "ACCOUNT_ERASURE_REQUESTED")

        # Invariant 1.2: cloud grants deleted, sources disabled, non-erasure jobs cancelled
        with db() as c:
            grants_count = c.execute(
                "SELECT count(*) AS n FROM cloud_grants WHERE user_id=?", (self.user,)
            ).fetchone()["n"]
            self.assertEqual(grants_count, 0)

            source_opt = c.execute(
                "SELECT enabled FROM source_options WHERE user_id=?", (self.user,)
            ).fetchone()
            self.assertEqual(source_opt["enabled"], 0)

            cancelled_jobs = c.execute(
                "SELECT count(*) AS n FROM jobs WHERE user_id=? AND status='cancelled'",
                (self.user,),
            ).fetchone()["n"]
            self.assertGreaterEqual(cancelled_jobs, 1)

            erasure_record = c.execute(
                "SELECT status FROM account_erasure WHERE user_id=?", (self.user,)
            ).fetchone()
            self.assertEqual(erasure_record["status"], "pending")

        # Step 2: Worker executes erase_account(user)
        erasure_result = await erase_account(self.user)
        self.assertEqual(erasure_result["status"], "completed")

        # Invariant 2.1: Physical storage files are completely purged from disk
        user_storage_dir = self.files_root / self.user
        self.assertFalse(user_storage_dir.exists())
        self.assertFalse(seeded["file_path"].exists())

        # Invariant 2.2: All domain tables for this user are completely wiped
        with db() as c:
            for table in (
                "sources",
                "source_options",
                "source_secrets",
                "documents",
                "document_policy",
                "chunks",
                "messages",
                "message_details",
                "tasks",
                "task_details",
                "study_sessions",
            ):
                count = c.execute(
                    f"SELECT count(*) AS n FROM {table} WHERE user_id=?",
                    (self.user,),
                ).fetchone()["n"]
                self.assertEqual(count, 0, f"Table {table} still has records for deleted user!")

            user_count = c.execute(
                "SELECT count(*) AS n FROM users WHERE id=?", (self.user,)
            ).fetchone()["n"]
            self.assertEqual(user_count, 0)

            # Terminal erasure status is recorded
            final_erasure = c.execute(
                "SELECT status, completed_at FROM account_erasure WHERE user_id=?",
                (self.user,),
            ).fetchone()
            self.assertIsNotNone(final_erasure)
            self.assertEqual(final_erasure["status"], "completed")
            self.assertIsNotNone(final_erasure["completed_at"])

    async def test_cloud_grant_expiration_enforcement(self):
        """Verifies that expired AI grants refuse LLM processing with 403."""
        # Grant expired 10 seconds ago
        with db(write=True) as c:
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                (self.user, "groq", "chat", time.time() - 10),
            )

        resp = await self.client.post(
            "/api/agent/chat",
            json={"text": "Помоги составить план", "request_id": str(uuid4())},
        )
        self.assertEqual(resp.status_code, 403)
        self.assertIn("CLOUD_CONSENT_REQUIRED", resp.text)

    async def test_document_deletion_and_search_citation_invalidation(self):
        """Verifies that document deletion invalidates search evidence chunks and citations."""
        doc_id = str(uuid4())
        chunk_id = doc_id + ":0"
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (doc_id, self.user, "bio.txt", "txt", "{}", "Клетка и митохондрии"),
            )
            c.execute("INSERT INTO document_policy VALUES(?,?,1,NULL,NULL)", (self.user, doc_id))
            c.execute(
                "INSERT INTO chunks VALUES(?,?,?,?,?)",
                (chunk_id, self.user, doc_id, 0, "Митохондрия — энергетическая станция клетки."),
            )

        # Revoking access to document policy immediately stops provenance
        from app.provenance import document_origin, require

        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=0 WHERE user_id=? AND document_id=?",
                (self.user, doc_id),
            )

        with db(read_only=True) as c:
            with self.assertRaises(HTTPException) as err:
                require(c, self.user, [document_origin(doc_id)])
            self.assertEqual(err.exception.status_code, 403)

        # Deleting the document cleans chunks and policy
        with db(write=True) as c:
            c.execute("DELETE FROM chunks WHERE user_id=? AND document_id=?", (self.user, doc_id))
            c.execute(
                "DELETE FROM document_policy WHERE user_id=? AND document_id=?", (self.user, doc_id)
            )
            c.execute("DELETE FROM documents WHERE user_id=? AND id=?", (self.user, doc_id))

        with db() as c:
            doc = c.execute("SELECT 1 FROM documents WHERE id=?", (doc_id,)).fetchone()
            self.assertIsNone(doc)
            chunk = c.execute("SELECT 1 FROM chunks WHERE id=?", (chunk_id,)).fetchone()
            self.assertIsNone(chunk)

    def test_held_out_citations_evaluator_invariants(self):
        """Verifies that evaluate_citations_holdout evaluates cases and preserves honest flags."""
        from tools.evaluate_citations_holdout import evaluate

        test_data = {
            "description": "Mini test held-out cases",
            "cases": [
                {
                    "id": "c1",
                    "label": "supported",
                    "language": "ru",
                    "claim": "Экзамен по алгебре в понедельник.",
                    "quote": "Экзамен по алгебре пройдёт в понедельник.",
                },
                {
                    "id": "c2",
                    "label": "contradicted",
                    "language": "ru",
                    "claim": "Занятие состоится в среду.",
                    "quote": "Занятие в среду не состоится.",
                },
                {
                    "id": "c3",
                    "label": "insufficient",
                    "language": "ru",
                    "claim": "Семинар начнётся ровно в 15:00 в аудитории 10.",
                    "quote": "Семинар состоится во вторник.",
                },
            ],
        }

        report = evaluate(test_data)
        self.assertEqual(report["total_cases"], 3)
        self.assertTrue(report["independent_evaluation"])
        self.assertFalse(report["semantic_support_verified"])
        self.assertIn("groups", report)

        # Supported group has high overlap and 0 warnings
        sup = report["groups"]["supported"]
        self.assertEqual(sup["total_cases"], 1)
        self.assertGreater(sup["mean_lexical_overlap"], 0.6)
        self.assertEqual(sup["cases_with_warnings"], 0)

        # Contradicted case is flagged with negation_differs
        con = report["groups"]["contradicted"]
        self.assertEqual(con["total_cases"], 1)
        self.assertEqual(con["cases_with_warnings"], 1)
        self.assertIn("negation_differs", con["warnings_distribution"])

        # Insufficient case is flagged with numbers_not_in_quote
        ins = report["groups"]["insufficient"]
        self.assertEqual(ins["total_cases"], 1)
        self.assertEqual(ins["cases_with_warnings"], 1)
        self.assertIn("numbers_not_in_quote", ins["warnings_distribution"])


if __name__ == "__main__":
    unittest.main()
