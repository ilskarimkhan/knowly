"""Gemini embeddings are tested through isolated HTTP, quota and SQLite fixtures."""

import asyncio
import hashlib
import json
import os
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.db import db
from app.http_client import http_client
from app.knowledge import embed, index, index_chunk, retrieve
from app.models import StudyPack, Task
from app.service import add_task, study_pack


class GeminiEmbedding(unittest.IsolatedAsyncioTestCase):
    async def test_e5_prefixes_and_index_are_separate_from_plain_embeddings(self):
        config = {"KNOWLY_EMBED_PROVIDER": "ollama", "OLLAMA_EMBED_MODEL": "example"}
        mock_embed = AsyncMock(return_value=[1, 0])
        with patch.dict(os.environ, config), patch("app.knowledge.embed", mock_embed):
            await index_chunk(self.user, self.chunk)
            with patch.dict(os.environ, {"KNOWLY_EMBED_FORMAT": "e5"}):
                await index_chunk(self.user, self.chunk)
                result = await retrieve(self.user, "сила")
        self.assertEqual(
            [call.args[1] for call in mock_embed.await_args_list],
            ["Newton force", "passage: Newton force", "query: сила"],
        )
        self.assertEqual([item["id"] for item in result["items"]], [self.chunk])
        with db() as c:
            models = {
                row["model"]
                for row in c.execute(
                    "SELECT model FROM local_vectors WHERE user_id=? AND chunk_id=?",
                    (self.user, self.chunk),
                ).fetchall()
            }
        self.assertEqual(models, {"ollama:example", "e5-v1:ollama:example"})

    async def test_e5_rejects_cloud_or_invalid_format(self):
        for config in ({"KNOWLY_EMBED_FORMAT": "e5"}, {"KNOWLY_EMBED_FORMAT": "invalid"}):
            with (
                self.subTest(config=config),
                patch.dict(os.environ, config),
                self.assertRaises(HTTPException) as error,
            ):
                await retrieve(self.user, "question")
            self.assertEqual(error.exception.status_code, 503)

    async def test_optional_similarity_threshold_filters_and_does_not_fallback(self):
        with db(write=True) as c:
            c.execute(
                "INSERT INTO local_vectors VALUES(?,?,?,?)",
                (self.user, self.chunk, "test-model", "[0,1]"),
            )
            c.execute(
                "INSERT INTO chunks VALUES(?,?,?,?,?)",
                ("good-vector", self.user, self.document, 2, "relevant"),
            )
            c.execute(
                "INSERT INTO local_vectors VALUES(?,?,?,?)",
                (self.user, "good-vector", "test-model", "[1,0]"),
            )
        config = {
            "KNOWLY_SEMANTIC_MIN_SIMILARITY": "0.5",
            "KNOWLY_SEMANTIC_THRESHOLD_MODEL": "test-model",
        }
        with (
            patch.dict(os.environ, config),
            patch("app.knowledge.embed", AsyncMock(return_value=[1, 0])),
        ):
            result = await retrieve(self.user, "Newton")
        self.assertEqual([item["id"] for item in result["items"]], ["good-vector"])
        with (
            patch.dict(os.environ, config),
            patch("app.knowledge.embed", AsyncMock(return_value=[-1, -1])),
        ):
            result = await retrieve(self.user, "Newton")
        self.assertEqual(result["items"], [])
        self.assertEqual(result["method"], "local_cosine")
        self.assertTrue(result["threshold_filtered"])

    async def test_invalid_or_wrong_model_threshold_fails_closed(self):
        for value, model in (
            ("nan", "test-model"),
            ("1.1", "test-model"),
            ("-2", "test-model"),
            ("0.5", "wrong-model"),
        ):
            with (
                self.subTest(value=value, model=model),
                patch.dict(
                    os.environ,
                    {
                        "KNOWLY_SEMANTIC_MIN_SIMILARITY": value,
                        "KNOWLY_SEMANTIC_THRESHOLD_MODEL": model,
                    },
                ),
                self.assertRaises(HTTPException) as error,
            ):
                await retrieve(self.user, "question")
            self.assertEqual(error.exception.status_code, 503)

    async def test_semantic_search_rejects_zero_query_vector(self):
        with patch("app.knowledge.embed", AsyncMock(return_value=[0, 0])):
            result = await retrieve(self.user, "question")
        self.assertEqual(result["items"], [])
        self.assertEqual(result["method"], "local_cosine")
        self.assertTrue(result["query_vector_unusable"])

    async def test_semantic_search_excludes_zero_document_vectors(self):
        with db(write=True) as c:
            c.execute(
                "INSERT INTO local_vectors VALUES(?,?,?,?)",
                (self.user, self.chunk, "test-model", "[0,0]"),
            )
        with patch("app.knowledge.embed", AsyncMock(return_value=[1, 0])):
            result = await retrieve(self.user, "question")
        self.assertEqual(result["items"], [])
        self.assertEqual(result["method"], "local_cosine")
        self.assertTrue(result["no_usable_vectors"])

        with db(write=True) as c:
            c.execute(
                "INSERT INTO chunks VALUES(?,?,?,?,?)",
                ("valid-vector", self.user, self.document, 2, "valid"),
            )
            c.execute(
                "INSERT INTO local_vectors VALUES(?,?,?,?)",
                (self.user, "valid-vector", "test-model", "[1,0]"),
            )
        with patch("app.knowledge.embed", AsyncMock(return_value=[1, 0])):
            result = await retrieve(self.user, "question")
        self.assertEqual([item["id"] for item in result["items"]], ["valid-vector"])

    async def test_local_semantic_search_ranks_beyond_2000_and_filters_denied(self):
        denied = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (denied, self.user, "private.txt", "txt", "{}", ""),
            )
            c.execute(
                "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,0)",
                (self.user, denied),
            )
            for index in range(2001):
                ident = f"semantic-{index:04}"
                c.execute(
                    "INSERT INTO chunks VALUES(?,?,?,?,?)",
                    (ident, self.user, self.document, index + 1, "other"),
                )
                c.execute(
                    "INSERT INTO local_vectors VALUES(?,?,?,?)",
                    (self.user, ident, "test-model", "[0,1]"),
                )
            c.execute(
                "INSERT INTO chunks VALUES(?,?,?,?,?)",
                ("semantic-z", self.user, self.document, 3000, "relevant"),
            )
            c.execute(
                "INSERT INTO local_vectors VALUES(?,?,?,?)",
                (self.user, "semantic-z", "test-model", "[1,0]"),
            )
            c.execute(
                "INSERT INTO chunks VALUES(?,?,?,?,?)",
                ("semantic-private", self.user, denied, 0, "secret"),
            )
            c.execute(
                "INSERT INTO local_vectors VALUES(?,?,?,?)",
                (self.user, "semantic-private", "test-model", "[1,0]"),
            )
        with patch("app.knowledge.embed", AsyncMock(return_value=[1, 0])):
            result = await retrieve(self.user, "question", limit=1)
        self.assertEqual(result["items"][0]["id"], "semantic-z")
        self.assertFalse(result["scan_truncated"])

    async def test_local_semantic_search_reports_truncated_scan(self):
        with db(write=True) as c:
            for index in range(3):
                ident = f"semantic-{index}"
                c.execute(
                    "INSERT INTO chunks VALUES(?,?,?,?,?)",
                    (ident, self.user, self.document, index + 1, "other"),
                )
                c.execute(
                    "INSERT INTO local_vectors VALUES(?,?,?,?)",
                    (self.user, ident, "test-model", "[0,1]"),
                )
        with (
            patch("app.knowledge.embed", AsyncMock(return_value=[1, 0])),
            patch("app.knowledge.SEMANTIC_SCAN_LIMIT", 2),
            patch("app.knowledge.SEMANTIC_PAGE_SIZE", 1),
        ):
            result = await retrieve(self.user, "question")
        self.assertTrue(result["scan_truncated"])

    async def test_lexical_search_reaches_later_chunks_and_respects_permissions(self):
        denied = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (denied, self.user, "private.txt", "txt", "{}", ""),
            )
            c.execute(
                "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,0)",
                (self.user, denied),
            )
            for index in range(2001):
                c.execute(
                    "INSERT INTO chunks VALUES(?,?,?,?,?)",
                    (f"a-{index:04}", self.user, self.document, index + 1, "irrelevant"),
                )
            c.execute(
                "INSERT INTO chunks VALUES(?,?,?,?,?)",
                ("z-match", self.user, self.document, 3000, "квадрат гипотенузы"),
            )
            c.execute(
                "INSERT INTO chunks VALUES(?,?,?,?,?)",
                ("z-private", self.user, denied, 0, "квадрат гипотенузы секрет"),
            )
        with patch.dict(os.environ, {"KNOWLY_EMBED_PROVIDER": "auto", "GEMINI_EMBED_MODEL": ""}):
            result = await retrieve(self.user, "гипотенузы")
        self.assertEqual([item["id"] for item in result["items"]], ["z-match"])
        self.assertFalse(result["scan_truncated"])

    async def test_lexical_search_reports_scan_limit(self):
        with db(write=True) as c:
            for index in range(5):
                c.execute(
                    "INSERT INTO chunks VALUES(?,?,?,?,?)",
                    (f"b-{index}", self.user, self.document, index + 1, "Newton"),
                )
        with (
            patch.dict(os.environ, {"KNOWLY_EMBED_PROVIDER": "auto", "GEMINI_EMBED_MODEL": ""}),
            patch("app.knowledge.LEXICAL_SCAN_LIMIT", 2),
            patch("app.knowledge.LEXICAL_PAGE_SIZE", 1),
        ):
            result = await retrieve(self.user, "Newton")
        self.assertTrue(result["scan_truncated"])

    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.user, self.document, self.chunk = (str(uuid4()) for _ in range(3))
        self.env = patch.dict(
            os.environ,
            {
                "DATABASE_URL": "",
                "KNOWLY_DB": self.folder.name + "/db",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_EMBED_PROVIDER": "gemini",
                "KNOWLY_GEMINI_ENABLED": "1",
                "GEMINI_EMBED_MODEL": "test-model",
                "GEMINI_API_KEY": "test-key",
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
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                (self.user, "gemini", "embedding", time.time() + 3600),
            )
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                (self.user, "groq", "study", time.time() + 3600),
            )
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (self.document, self.user, "physics.txt", "txt", "{}", "Newton force"),
            )
            c.execute(
                "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,1)",
                (self.user, self.document),
            )
            c.execute(
                "INSERT INTO chunks VALUES(?,?,?,?,?)",
                (self.chunk, self.user, self.document, 0, "Newton force"),
            )

    async def asyncTearDown(self):
        self.env.stop()
        self.folder.cleanup()

    def transport(self, responder):
        return patch(
            "app.knowledge.http_client",
            lambda: http_client(transport=httpx.MockTransport(responder)),
        )

    def usages(self):
        with db() as c:
            return [
                dict(r)
                for r in c.execute(
                    "SELECT * FROM ai_usage WHERE user_id=? ORDER BY started_at", (self.user,)
                ).fetchall()
            ]

    async def test_embed_success_reserves_and_finalizes_without_invented_usage(self):
        requests = []

        def respond(request):
            requests.append(request)
            return httpx.Response(200, json={"embedding": {"values": [0.5, 1, -0.5]}})

        with self.transport(respond):
            self.assertEqual(await embed(self.user, "Ньютон"), [0.5, 1, -0.5])
        self.assertEqual(requests[0].url.path, "/v1beta/models/test-model:embedContent")
        self.assertEqual(json.loads(requests[0].content)["content"]["parts"][0]["text"], "Ньютон")
        row = self.usages()[0]
        self.assertEqual(
            (row["provider"], row["model"], row["purpose"], row["status"]),
            ("gemini", "test-model", "embedding", "ok"),
        )
        self.assertGreaterEqual(row["reserved_tokens"], len("Ньютон".encode()))
        self.assertIsNone(row["input_tokens"])
        self.assertIsNone(row["cost_usd"])

    async def test_error_paths_close_reservations_and_return_lexical_fallback(self):
        for outcome, expected in (
            (403, 502),
            (429, 503),
            (500, 502),
            ("timeout", 504),
            ("invalid", 502),
        ):

            def respond(request, outcome=outcome):
                if outcome == "timeout":
                    raise httpx.ReadTimeout("timeout", request=request)
                if outcome == "invalid":
                    return httpx.Response(200, json={"embedding": {"values": [True]}})
                return httpx.Response(outcome, json={"error": "test"})

            with self.subTest(outcome=outcome), self.transport(respond):
                with self.assertRaises(HTTPException) as caught:
                    await embed(self.user, "Newton")
                self.assertEqual(caught.exception.status_code, expected)
                result = await retrieve(self.user, "Newton")
                self.assertEqual(result["method"], "lexical")
                self.assertTrue(result["semantic_unavailable"])
                self.assertEqual(result["items"][0]["id"], self.chunk)
        self.assertEqual(len(self.usages()), 10)
        self.assertTrue(all(row["status"] == "failed" for row in self.usages()))

    async def test_local_quota_and_expired_consent_cannot_send(self):
        sends = []
        with self.transport(
            lambda request: (
                sends.append(request) or httpx.Response(200, json={"embedding": {"values": [1]}})
            )
        ):
            with patch.dict(os.environ, {"KNOWLY_AI_DAILY_TOKENS": "1"}):
                with self.assertRaises(HTTPException) as caught:
                    await embed(self.user, "Newton")
                self.assertEqual(caught.exception.status_code, 429)
                self.assertTrue((await retrieve(self.user, "Newton"))["semantic_unavailable"])
            with db(write=True) as c:
                c.execute(
                    "UPDATE cloud_grants SET expires_at=0 WHERE user_id=? AND provider='gemini' AND purpose='embedding'",
                    (self.user,),
                )
            with self.assertRaises(HTTPException) as caught:
                await embed(self.user, "Newton")
            self.assertEqual(caught.exception.status_code, 403)
        self.assertEqual(sends, [])
        self.assertEqual(self.usages(), [])

    async def test_permission_revoked_after_reservation_is_recorded_failed(self):
        from app.runtime import require_cloud_grant

        calls = 0

        def grant(user, provider, purpose):
            nonlocal calls
            calls += 1
            if calls == 1:
                with db(write=True) as c:
                    c.execute(
                        "DELETE FROM cloud_grants WHERE user_id=? AND provider='gemini'", (user,)
                    )
            return require_cloud_grant(user, provider, purpose)

        sends = []
        with (
            patch("app.knowledge.require_cloud_grant", side_effect=grant),
            self.transport(lambda request: sends.append(request)),
        ):
            with self.assertRaises(HTTPException) as caught:
                await embed(self.user, "Newton")
        self.assertEqual(caught.exception.status_code, 403)
        self.assertEqual(sends, [])
        self.assertEqual(self.usages()[0]["status"], "failed")

    async def test_index_and_semantic_search_with_mock_provider(self):
        with self.transport(
            lambda request: httpx.Response(200, json={"embedding": {"values": [1, 0, 0]}})
        ):
            self.assertEqual((await index(self.user, self.document))["chunks_queued"], 1)
            self.assertEqual(await index_chunk(self.user, self.chunk), {"chunk_id": self.chunk})
            self.assertEqual(
                (await index_chunk(self.user, self.chunk))["status"], "already_indexed"
            )
            result = await retrieve(self.user, "force")
        self.assertEqual(result["method"], "local_cosine")
        self.assertEqual(result["items"][0]["id"], self.chunk)
        self.assertEqual([r["status"] for r in self.usages()], ["ok", "ok"])

    async def test_failed_index_is_not_saved_and_cancelled_call_is_finalized(self):
        with self.transport(lambda request: httpx.Response(503)):
            with self.assertRaises(HTTPException) as caught:
                await index_chunk(self.user, self.chunk)
            self.assertEqual(caught.exception.status_code, 502)
        with db() as c:
            self.assertIsNone(
                c.execute("SELECT 1 FROM local_vectors WHERE chunk_id=?", (self.chunk,)).fetchone()
            )

        def cancel(request):
            raise asyncio.CancelledError()

        with self.transport(cancel), self.assertRaises(asyncio.CancelledError):
            await embed(self.user, "Newton")
        self.assertEqual([row["status"] for row in self.usages()], ["failed", "failed"])

    async def test_invalid_or_oversized_vector_response_is_rejected(self):
        for response in (
            httpx.Response(200, content=b"{"),
            httpx.Response(200, content=b"x" * 500001),
            httpx.Response(200, json={"embedding": {"values": []}}),
            httpx.Response(200, content=b'{"embedding":{"values":[NaN]}}'),
            httpx.Response(200, json={"embedding": {"values": [0] * 4097}}),
        ):
            with (
                self.subTest(length=len(response.content)),
                self.transport(lambda request, response=response: response),
            ):
                with self.assertRaises(HTTPException) as caught:
                    await embed(self.user, "Newton")
                self.assertEqual(caught.exception.status_code, 502)
        self.assertTrue(all(row["status"] == "failed" for row in self.usages()))

    async def test_index_discards_changed_or_revoked_chunk_after_inference(self):
        for operation in ("change", "revoke"):

            def respond(request, operation=operation):
                with db(write=True) as c:
                    if operation == "change":
                        c.execute("UPDATE chunks SET text='Changed' WHERE id=?", (self.chunk,))
                    else:
                        c.execute(
                            "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?",
                            (self.document,),
                        )
                return httpx.Response(200, json={"embedding": {"values": [1, 0]}})

            with self.subTest(operation=operation), self.transport(respond):
                self.assertEqual(await index_chunk(self.user, self.chunk), {"status": "discarded"})
            with db(write=True) as c:
                self.assertIsNone(
                    c.execute(
                        "SELECT 1 FROM local_vectors WHERE chunk_id=?", (self.chunk,)
                    ).fetchone()
                )
                c.execute(
                    "UPDATE document_policy SET ai_allowed=1 WHERE document_id=?", (self.document,)
                )

    async def test_study_uses_lexical_results_when_embedding_unavailable(self):
        with db(write=True) as c:
            task = add_task(
                c,
                self.user,
                Task(title="Newton", duration_minutes=30, deadline="2030-01-01T12:00:00Z"),
            )
        pack = StudyPack(
            title="Newton",
            summary="Force",
            slides=[{"title": "Force", "bullets": ["Newton"]}],
            drills=[
                {
                    "id": "1",
                    "question": "Force?",
                    "options": ["Yes", "No"],
                    "answer_index": 0,
                    "explanation": "Yes",
                }
            ],
        )
        generated = AsyncMock(return_value=pack)
        with (
            self.transport(lambda request: httpx.Response(429)),
            patch("app.service.ai.generate", generated),
        ):
            self.assertEqual(await study_pack(self.user, task, "groq"), {"task_id": task})
        self.assertEqual(generated.await_args.args[4]["supplementary_sources"][0]["id"], self.chunk)
        self.assertEqual(self.usages()[0]["status"], "failed")
