import json
import time
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.db import db
from app.document_qa import DocumentAnswerDraft, SupportedFinding
from tests import test_connector_regressions as fixtures
from tests.test_miniapp import signed


class DocumentQuestionTests(unittest.IsolatedAsyncioTestCase):
    asyncTearDown = fixtures.ConnectorRegressions.asyncTearDown
    source = fixtures.ConnectorRegressions.source

    async def asyncSetUp(self):
        await fixtures.ConnectorRegressions.asyncSetUp(self)
        self.document = str(uuid4())
        self.text = "Физика. Закон Кулона: сила зависит от произведения зарядов."
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (
                    self.document,
                    self.user,
                    "physics.txt",
                    "txt",
                    json.dumps({"partial": False}),
                    self.text,
                ),
            )
            c.execute(
                "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,1)",
                (self.user, self.document),
            )
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )

    def grant(self):
        with db(write=True) as c:
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                (self.user, "groq", "chat", time.time() + 3600),
            )

    def draft(self, quote="сила зависит от произведения зарядов"):
        return DocumentAnswerDraft(
            findings=[
                SupportedFinding(statement="Сила зависит от зарядов.", quote=quote, fragment=1)
            ]
        )

    async def request(self):
        return await self.client.post(
            f"/api/documents/{self.document}/ask", json={"question": "Что говорит закон Кулона?"}
        )

    async def test_requires_consent_then_uses_only_selected_fragments(self):
        mock = AsyncMock(return_value=self.draft())
        with patch("app.document_qa.ai.generate", mock):
            denied = await self.request()
            self.assertEqual(denied.status_code, 403, denied.text)
            mock.assert_not_awaited()
            self.grant()
            response = await self.request()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        result = response.json()
        finding = result["findings"][0]
        self.assertEqual(self.text[finding["start"] : finding["end"]], finding["quote"])
        self.assertFalse(result["semantic_support_verified"])
        payload = mock.await_args.args[4]
        self.assertEqual(
            set(payload), {"question", "fragments", "document_coverage", "selection_incomplete"}
        )
        self.assertEqual(payload["fragments"][0]["text"], self.text)
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM conversations WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )

    async def test_local_excerpts_need_no_cloud_grant_and_never_invent_a_match(self):
        url = f"/api/documents/{self.document}/excerpts"
        with patch("app.document_qa.ai.generate", AsyncMock()) as model:
            response = await self.client.post(url, json={"question": "закон Кулона"})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["cache-control"], "private, no-store")
            item = response.json()["excerpts"][0]
            self.assertEqual(self.text[item["start"] : item["end"]], item["text"])
            self.assertFalse(response.json()["semantic_support_verified"])
            missing = await self.client.post(url, json={"question": "космическая музыка"})
            self.assertEqual(missing.status_code, 200, missing.text)
            self.assertEqual(missing.json()["excerpts"], [])
            self.assertEqual(
                (await self.client.post(url, json={"question": "как и это"})).status_code, 422
            )
            model.assert_not_awaited()
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (self.document,)
            )
        denied = await self.client.post(url, json={"question": "закон"})
        self.assertEqual(denied.status_code, 403, denied.text)

    async def test_mini_excerpts_recheck_binding_and_account(self):
        source, credentials = await self.source("telegram", ["77"])
        path = f"/mini/{source}/document/excerpts"
        body = {
            "init_data": signed(credentials["bot_token"]),
            "document_id": self.document,
            "question": "Кулона",
        }
        response = await self.client.post(path, json=body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["excerpts"][0]["text"], self.text)
        rejected = await self.client.post(
            path, json={**body, "init_data": signed(credentials["bot_token"], uid=88)}
        )
        self.assertEqual(rejected.status_code, 403, rejected.text)

    async def test_excerpts_are_bounded_and_recheck_revocation(self):
        from app.lexical_terms import score

        text = ("алгебра " + "x" * 1192) * 5
        with db(write=True) as c:
            c.execute("UPDATE documents SET text=? WHERE id=?", (text, self.document))
        path = f"/api/documents/{self.document}/excerpts"
        response = await self.client.post(path, json={"question": "алгебра"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()["excerpts"]), 4)
        self.assertTrue(response.json()["more_matches"])

        revoked = False

        def revoke_during_scoring(*args):
            nonlocal revoked
            if not revoked:
                with db(write=True) as c:
                    c.execute(
                        "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?",
                        (self.document,),
                    )
                revoked = True
            return score(*args)

        with patch("app.lexical_terms.score", side_effect=revoke_during_scoring):
            denied = await self.client.post(path, json={"question": "алгебра"})
        self.assertEqual(denied.status_code, 403, denied.text)

    async def test_rejects_unsupported_citation(self):
        self.grant()
        with patch(
            "app.document_qa.ai.generate", AsyncMock(return_value=self.draft("придуманная цитата"))
        ):
            response = await self.request()
        self.assertEqual(response.status_code, 502, response.text)
        self.assertEqual(response.json()["detail"]["code"], "DOCUMENT_QA_INVALID_CITATION")

    async def test_warning_does_not_claim_semantic_verification(self):
        self.grant()
        draft = DocumentAnswerDraft(
            findings=[
                SupportedFinding(
                    statement="Значение равно 42.",
                    quote="сила зависит от произведения зарядов",
                    fragment=1,
                )
            ]
        )
        with patch("app.document_qa.ai.generate", AsyncMock(return_value=draft)):
            response = await self.request()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("numbers_not_in_quote", response.json()["findings"][0]["comparison_warnings"])
        self.assertFalse(response.json()["semantic_support_verified"])

    async def test_revocation_or_document_change_during_request(self):
        self.grant()
        for mutation, expected in [
            ("UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", 403),
            ("UPDATE documents SET text='changed' WHERE id=?", 409),
            ("DELETE FROM cloud_grants WHERE user_id=?", 403),
        ]:

            async def changed(*args, mutation=mutation, **kwargs):
                with db(write=True) as c:
                    c.execute(
                        mutation, (self.user if "cloud_grants" in mutation else self.document,)
                    )
                return self.draft()

            with patch("app.document_qa.ai.generate", side_effect=changed):
                response = await self.request()
            self.assertEqual(response.status_code, expected, response.text)
            with db(write=True) as c:
                c.execute(
                    "UPDATE document_policy SET ai_allowed=1 WHERE document_id=?", (self.document,)
                )
                c.execute("UPDATE documents SET text=? WHERE id=?", (self.text, self.document))
            if "cloud_grants" in mutation:
                self.grant()

    async def test_source_revocation_blocks_pre_wire_guard(self):
        from app.ai import check_pre_wire_guards

        self.grant()

        async def revoked(*args, **kwargs):
            with db(write=True) as c:
                c.execute(
                    "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (self.document,)
                )
            check_pre_wire_guards()
            self.fail("revoked document reached provider")

        with patch("app.document_qa.ai.generate", side_effect=revoked):
            response = await self.request()
        self.assertEqual(response.status_code, 403, response.text)

    async def test_miniapp_binding_and_partial_coverage(self):
        self.grant()
        source, credentials = await self.source("telegram", ["77"])
        with db(write=True) as c:
            c.execute(
                "UPDATE documents SET preview=? WHERE id=?",
                (json.dumps({"partial": True}), self.document),
            )
        with patch("app.document_qa.ai.generate", AsyncMock(return_value=self.draft())) as mock:
            response = await self.client.post(
                f"/mini/{source}/document/ask",
                json={
                    "init_data": signed(credentials["bot_token"]),
                    "document_id": self.document,
                    "question": "закон Кулона",
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["coverage"], "partial")
            bad = await self.client.post(
                f"/mini/{source}/document/ask",
                json={
                    "init_data": signed(credentials["bot_token"], uid=88),
                    "document_id": self.document,
                    "question": "закон",
                },
            )
            self.assertEqual(bad.status_code, 403, bad.text)
            self.assertEqual(mock.await_count, 1)

    async def test_fragment_limit_and_empty_answer(self):
        self.grant()
        with db(write=True) as c:
            c.execute("UPDATE documents SET text=? WHERE id=?", ("a" * 7000, self.document))
        with patch(
            "app.document_qa.ai.generate", AsyncMock(return_value=DocumentAnswerDraft())
        ) as mock:
            response = await self.request()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "insufficient_evidence")
        self.assertTrue(response.json()["selection_incomplete"])
        self.assertFalse(response.json()["lexical_match"])
        self.assertEqual(len(mock.await_args.args[4]["fragments"]), 4)
