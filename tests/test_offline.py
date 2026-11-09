import hashlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app.ai import AI
from app.db import db
from app.main import app
from app.models import AgentReply
from app.sync import PROTOCOL, run


class RemoteTransport(httpx.AsyncBaseTransport):
    def __init__(self, environment):
        self.environment = environment
        self.inner = httpx.ASGITransport(app=app, client=("test-remote-" + str(uuid4()), 12345))

    async def handle_async_request(self, request):
        with patch.dict(os.environ, self.environment):
            return await self.inner.handle_async_request(request)


class Offline(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user = str(uuid4())
        self.remote_user = str(uuid4())
        self.remote_token = "remote-test-token"
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_MODE": "hybrid",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_OFFLINE": "0",
                "KNOWLY_DB": self.tmp.name + "/device.db",
                "DATABASE_URL": "",
                "KNOWLY_STORAGE": "local",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_FILE_ROOT": self.tmp.name + "/device-files",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
                "KNOWLY_SYNC_URL": "http://127.0.0.1:9999",
                "KNOWLY_EMBED_PROVIDER": "auto",
                "OLLAMA_MODEL": "test-local",
                "OLLAMA_EMBED_MODEL": "",
                "LLAMACPP_EMBED_MODEL": "",
                "GEMINI_EMBED_MODEL": "",
                "KNOWLY_PARSER_SANDBOX": "limits",
            },
        )
        self.env.start()
        with db() as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
            )
        self.remote_env = {
            "KNOWLY_MODE": "cloud",
            "KNOWLY_NODE_ROLE": "server",
            "KNOWLY_DB": self.tmp.name + "/server.db",
            "KNOWLY_FILE_ROOT": self.tmp.name + "/server-files",
            "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        }
        with patch.dict(os.environ, self.remote_env), db() as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.remote_user, hashlib.sha256(self.remote_token.encode()).hexdigest()),
            )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("test-device-" + self.user, 12345)),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        )
        self.remote = RemoteTransport(self.remote_env)
        response = await self.client.put(
            "/api/sync/settings", json={"enabled": True, "remote_user_id": self.remote_user}
        )
        self.assertEqual(response.status_code, 200, response.text)

    async def asyncTearDown(self):
        await self.client.aclose()
        self.env.stop()
        self.tmp.cleanup()

    async def task(self):
        response = await self.client.post(
            "/api/tasks",
            json={"title": "Physics", "duration_minutes": 30, "deadline": "2030-01-10T12:00:00Z"},
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["id"]

    async def remote_request(self, method, path, **kwargs):
        async with httpx.AsyncClient(
            transport=self.remote,
            base_url="http://127.0.0.1:9999",
            headers={
                "Authorization": "Bearer " + self.remote_token,
                "X-Knowly-Sync-Protocol": str(PROTOCOL),
            },
        ) as client:
            return await client.request(method, path, **kwargs)

    async def test_local_mode_never_calls_cloud_or_remote_db(self):
        with patch.dict(
            os.environ,
            {
                "KNOWLY_MODE": "local",
                "DATABASE_URL": "postgresql://invalid",
                "KNOWLY_STORAGE": "supabase",
            },
        ):
            remote = AsyncMock()
            with patch("httpx.AsyncClient.post", remote):
                for provider in ("groq", "gemini"):
                    with self.assertRaises(HTTPException) as error:
                        await AI().generate(self.user, provider, AgentReply, "", {})
                    self.assertEqual(error.exception.status_code, 403)
                with self.assertRaises(HTTPException):
                    await run(self.user, self.remote_token, self.remote)
            remote.assert_not_called()
            self.assertEqual((await self.client.get("/api/tasks")).status_code, 200)
            from app.documents import storage_mode

            self.assertEqual(storage_mode(), "local")

    async def test_local_adapters_schema_cpu_options_and_no_fallback(self):
        seen = []

        def respond(request):
            body = json.loads(request.content)
            seen.append((request.url.host, body))
            if request.url.path == "/api/chat":
                return httpx.Response(
                    200, json={"message": {"content": '{"reply":"Local answer"}'}}
                )
            return httpx.Response(
                200, json={"choices": [{"message": {"content": '{"reply":"Local answer"}'}}]}
            )

        for provider in ("ollama", "llamacpp"):
            result = await AI(httpx.MockTransport(respond)).generate(
                self.user, provider, AgentReply, "system", {}
            )
            self.assertEqual(result.reply, "Local answer")
        self.assertTrue(all(host == "127.0.0.1" for host, _ in seen))
        self.assertEqual(seen[0][1]["options"]["num_thread"], 4)
        with self.assertRaises(HTTPException) as error:
            await AI(httpx.MockTransport(lambda r: httpx.Response(503))).generate(
                self.user, "auto", AgentReply, "", {}
            )
        self.assertEqual(error.exception.status_code, 503)
        with (
            patch.dict(os.environ, {"OLLAMA_URL": "https://cloud.example"}),
            self.assertRaises(HTTPException),
        ):
            await AI().generate(self.user, "ollama", AgentReply, "", {})

    async def test_cloud_permission_expiry_revocation_and_minor_policy(self):
        response = await self.client.put(
            "/api/runtime/preferences",
            json={"mode": "hybrid", "age_group": "adult", "country": "KZ"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        response = await self.client.post(
            "/api/runtime/cloud-consent",
            json={
                "provider": "groq",
                "purposes": ["chat"],
                "acknowledged_external_processing": True,
                "expires_in_seconds": 60,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        transport = httpx.MockTransport(
            lambda r: httpx.Response(
                200, json={"choices": [{"message": {"content": '{"reply":"ok"}'}}]}
            )
        )
        with patch.dict(os.environ, {"GROQ_API_KEY": "test", "GROQ_MODEL": "test"}):
            await AI(transport).generate(self.user, "groq", AgentReply, "", {})
            await self.client.delete("/api/runtime/cloud-consent")
            with self.assertRaises(HTTPException):
                await AI(transport).generate(self.user, "groq", AgentReply, "", {})
        response = await self.client.post(
            "/api/runtime/cloud-consent",
            json={
                "provider": "gemini",
                "purposes": ["chat"],
                "acknowledged_external_processing": True,
            },
        )
        self.assertEqual(response.status_code, 403)

    async def test_sync_conflict_account_binding_and_tombstones(self):
        task = await self.task()
        result = await run(self.user, self.remote_token, self.remote)
        self.assertEqual(result["pushed"], 1)
        remote = await self.remote_request("GET", "/api/tasks")
        self.assertEqual(remote.json()[0]["user_id"], self.remote_user)
        await self.client.patch(f"/api/tasks/{task}/status", json={"status": "completed"})
        await self.remote_request(
            "PATCH", f"/api/tasks/{task}/status", json={"status": "cancelled"}
        )
        await run(self.user, self.remote_token, self.remote)
        status = (await self.client.get("/api/sync/status")).json()
        self.assertEqual(len(status["conflicts"]), 1)
        self.assertEqual((await self.client.get("/api/tasks")).json()[0]["status"], "completed")
        response = await self.client.post(
            "/api/sync/resolve", json={"entity_type": "task", "entity_id": task, "keep": "remote"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((await self.client.get("/api/tasks")).json()[0]["status"], "cancelled")
        await self.client.delete(f"/api/tasks/{task}")
        await run(self.user, self.remote_token, self.remote)
        self.assertEqual((await self.remote_request("GET", "/api/tasks")).json(), [])
        status = (await self.client.get("/api/sync/status")).json()
        self.assertEqual(status["pending"], 0)
        response = await self.client.put(
            "/api/sync/settings", json={"enabled": True, "remote_user_id": str(uuid4())}
        )
        self.assertEqual(response.status_code, 409)

    async def test_sync_idempotency_and_cross_tenant_collision(self):
        task = await self.task()
        with db() as c:
            row = dict(c.execute("SELECT * FROM sync_outbox WHERE entity_id=?", (task,)).fetchone())
        body = {k: row[k] for k in ("id", "entity_type", "entity_id", "base_version")}
        body.update(payload=json.loads(row["payload"]), deleted=False)
        first = await self.remote_request("POST", "/api/sync/push", json=body)
        second = await self.remote_request("POST", "/api/sync/push", json=body)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json(), second.json())
        body["payload"]["task"]["title"] = "Changed"
        self.assertEqual(
            (await self.remote_request("POST", "/api/sync/push", json=body)).status_code, 409
        )
        other = str(uuid4())
        with patch.dict(os.environ, self.remote_env), db() as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)", (other, hashlib.sha256(other.encode()).hexdigest())
            )
        async with httpx.AsyncClient(
            transport=self.remote,
            base_url="http://127.0.0.1:9999",
            headers={"Authorization": "Bearer " + other},
        ) as client:
            body["id"] = str(uuid4())
            response = await client.post("/api/sync/push", json=body)
            self.assertEqual(response.status_code, 409, response.text)

    async def test_document_offline_preview_encryption_search_and_sync(self):
        content = b"Newton force equals mass acceleration <script>alert(1)</script>"
        response = await self.client.post(
            "/api/documents", files={"file": ("physics.txt", content)}
        )
        self.assertEqual(response.status_code, 201, response.text)
        doc = response.json()["id"]
        raw = next(Path(self.tmp.name + "/device-files").rglob("original.txt")).read_bytes()
        self.assertNotIn(b"Newton", raw)
        self.assertEqual((await self.client.get(f"/api/documents/{doc}/download")).content, content)
        view = await self.client.get(f"/api/documents/{doc}/viewer")
        self.assertIn("&lt;script&gt;", view.text)
        self.assertNotIn("<script>alert(1)", view.text)
        self.assertIn("requestFullscreen", view.text)
        self.assertEqual(
            len((await self.client.get("/api/knowledge/search?q=Newton")).json()["items"]), 1
        )
        await self.client.put(f"/api/documents/{doc}/permissions", json={"ai_allowed": False})
        self.assertEqual(
            (await self.client.get("/api/knowledge/search?q=Newton")).json()["items"], []
        )
        await run(self.user, self.remote_token, self.remote)
        response = await self.remote_request("GET", f"/api/documents/{doc}/download")
        self.assertEqual(response.content, content)
        self.assertEqual(
            (await self.remote_request("GET", "/api/knowledge/search?q=Newton")).json()["items"], []
        )

    async def test_local_vector_index_and_retrieval(self):
        from app.knowledge import index_chunk, retrieve

        response = await self.client.post(
            "/api/documents", files={"file": ("physics.txt", b"F=ma")}
        )
        doc = response.json()["id"]
        with db() as c:
            chunk = c.execute("SELECT id FROM chunks WHERE document_id=?", (doc,)).fetchone()["id"]
        with (
            patch.dict(os.environ, {"OLLAMA_EMBED_MODEL": "test-embed"}),
            patch("app.knowledge.embed", AsyncMock(return_value=[1, 0, 0])),
        ):
            await index_chunk(self.user, chunk)
            found = await retrieve(self.user, "force")
        self.assertEqual(found["method"], "local_cosine")
        self.assertEqual(found["items"][0]["document_id"], doc)

    @unittest.skipUnless(shutil.which("tesseract"), "Local Tesseract not installed")
    async def test_actual_local_ocr(self):
        from PIL import Image, ImageDraw, ImageFont

        from app.local_media import recognize

        image = Image.new("RGB", (900, 180), "white")
        font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
        if not Path(font_path).exists():
            self.skipTest("OCR test font not installed")
        ImageDraw.Draw(image).text(
            (20, 30), "KNOWLY PHYSICS 2030", fill="black", font=ImageFont.truetype(font_path, 48)
        )
        output = io.BytesIO()
        image.save(output, format="PNG")
        with patch.dict(os.environ, {"KNOWLY_OCR_LANGUAGES": "eng"}):
            result = await recognize("image.png", output.getvalue())
        self.assertIn("PHYSICS", result["text"])
        self.assertEqual(result["engine"], "tesseract-local")

    async def test_offline_state_survives_remote_outage_and_wrong_account(self):
        await self.task()
        with self.assertRaises(HTTPException):
            await run(
                self.user, self.remote_token, httpx.MockTransport(lambda r: httpx.Response(503))
            )
        self.assertEqual((await self.client.get("/api/sync/status")).json()["pending"], 1)
        requests = []

        def wrong_account(request):
            requests.append(request.url.path)
            return httpx.Response(200, json={"user_id": str(uuid4())})

        with self.assertRaises(HTTPException):
            await run(self.user, self.remote_token, httpx.MockTransport(wrong_account))
        self.assertEqual(requests, ["/api/sync/identity"])

    async def test_sync_preserves_edit_made_during_upload(self):
        from app.service import set_status

        task = await self.task()
        base_transport = self.remote
        user = self.user

        class ConcurrentEdit(httpx.AsyncBaseTransport):
            edited = False

            async def handle_async_request(self, request):
                response = await base_transport.handle_async_request(request)
                if request.url.path == "/api/sync/push" and not self.edited:
                    self.edited = True
                    with db(write=True) as c:
                        set_status(c, user, task, "completed")
                return response

        await run(self.user, self.remote_token, ConcurrentEdit())
        self.assertEqual((await self.client.get("/api/tasks")).json()[0]["status"], "completed")
        self.assertEqual((await self.client.get("/api/sync/status")).json()["pending"], 1)
        await run(self.user, self.remote_token, self.remote)
        self.assertEqual(
            (await self.remote_request("GET", "/api/tasks")).json()[0]["status"], "completed"
        )
        self.assertEqual((await self.client.get("/api/sync/status")).json()["pending"], 0)

    async def test_sync_rejects_resource_from_incompatible_server(self):
        task = str(uuid4())
        resource = str(uuid4())
        page = 0
        pack = {
            "title": "Physics",
            "summary": "F=ma",
            "slides": [{"title": "Force", "bullets": ["F=ma"]}],
            "drills": [
                {
                    "id": "q",
                    "question": "Force?",
                    "options": ["ma", "mv"],
                    "answer_index": 0,
                    "explanation": "Newton",
                }
            ],
        }

        def respond(request):
            nonlocal page
            if request.url.path == "/api/sync/identity":
                return httpx.Response(200, json={"user_id": self.remote_user, "protocol": PROTOCOL})
            page += 1
            if page == 1:
                item = {
                    "entity_type": "resource",
                    "entity_id": task,
                    "version": 1,
                    "seq": 1,
                    "payload": {
                        "id": resource,
                        "content": pack,
                        "provenance": {
                            "version": 1,
                            "policy_revision": 1,
                            "origins": [
                                {"kind": "user", "id": task, "scope": "source", "allowed": True}
                            ],
                        },
                    },
                    "deleted": False,
                }
            else:
                item = {
                    "entity_type": "task",
                    "entity_id": task,
                    "version": 1,
                    "seq": 2,
                    "payload": {
                        "progress": {"version": 1, "studied_minutes": 0, "credited_minutes": 0},
                        "task": {
                            "title": "Physics",
                            "duration_minutes": 30,
                            "deadline": "2030-01-10T12:00:00Z",
                        },
                        "status": "scheduled",
                        "not_before": None,
                        "provenance": {
                            "version": 1,
                            "policy_revision": 2,
                            "origins": [
                                {"kind": "user", "id": task, "scope": "source", "allowed": True}
                            ],
                        },
                    },
                    "deleted": False,
                }
            return httpx.Response(
                200, json={"items": [item], "next_cursor": page, "has_more": page == 1}
            )

        transport = httpx.MockTransport(respond)
        with self.assertRaises(HTTPException) as caught:
            await run(self.user, self.remote_token, transport)
        self.assertEqual(caught.exception.status_code, 409)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute(
                    "SELECT id FROM resources WHERE user_id=? AND id=?", (self.user, resource)
                ).fetchone()
            )
            self.assertEqual(
                c.execute(
                    "SELECT cursor FROM sync_settings WHERE user_id=?", (self.user,)
                ).fetchone()["cursor"],
                0,
            )

    async def test_new_device_downloads_original_and_respects_document_permission(self):
        response = await self.client.post(
            "/api/documents", files={"file": ("physics.txt", b"Newton local original")}
        )
        document = response.json()["id"]
        await run(self.user, self.remote_token, self.remote)
        second_user = str(uuid4())
        with patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/second.db",
                "KNOWLY_FILE_ROOT": self.tmp.name + "/second-files",
            },
        ):
            with db() as c:
                c.execute(
                    "INSERT INTO users VALUES(?,?)",
                    (second_user, hashlib.sha256(second_user.encode()).hexdigest()),
                )
                c.execute(
                    "INSERT INTO sync_settings VALUES(?,?,?,0)", (second_user, 1, self.remote_user)
                )
            result = await run(second_user, self.remote_token, self.remote)
            self.assertEqual(result["pulled"], 1)
            from app.documents import original

            self.assertEqual(await original(second_user, document, "txt"), b"Newton local original")

    async def test_sqlcipher_encrypts_database_and_wrong_key_fails(self):
        import importlib.util

        if importlib.util.find_spec("sqlcipher3") is None:
            self.skipTest("Optional SQLCipher driver is not installed")
        import sqlcipher3

        cipher_path = self.tmp.name + "/encrypted.db"
        with patch.dict(
            os.environ, {"KNOWLY_DB": cipher_path, "KNOWLY_SQLITE_CIPHER": "sqlcipher"}
        ):
            with db(write=True) as c:
                c.execute("INSERT INTO users VALUES(?,?)", ("encrypted-user", "test-hash"))
            self.assertNotEqual(Path(cipher_path).read_bytes()[:16], b"SQLite format 3\x00")
            with db() as c:
                self.assertEqual(
                    c.execute("SELECT id FROM users").fetchone()["id"], "encrypted-user"
                )
            with patch.dict(os.environ, {"KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode()}):
                with self.assertRaises(sqlcipher3.DatabaseError):
                    with db():
                        pass

    async def test_search_uses_local_words_when_embedding_runtime_is_unavailable(self):
        from app.knowledge import retrieve

        await self.client.post("/api/documents", files={"file": ("physics.txt", b"Newton force")})
        with (
            patch.dict(os.environ, {"OLLAMA_EMBED_MODEL": "test"}),
            patch(
                "app.knowledge.embed",
                AsyncMock(side_effect=HTTPException(503, "Local model stopped")),
            ),
        ):
            result = await retrieve(self.user, "Newton")
        self.assertEqual(result["method"], "lexical")
        self.assertTrue(result["semantic_unavailable"])
        self.assertEqual(len(result["items"]), 1)

    async def test_local_embedding_adapters_use_cpu_options_and_separate_endpoint(self):
        from app.local_ai import embed

        seen = []

        def respond(request):
            seen.append((request.url.port, json.loads(request.content)))
            return httpx.Response(
                200,
                json={"embeddings": [[1, 0, 0]]}
                if request.url.path == "/api/embed"
                else {"data": [{"embedding": [1, 0, 0]}]},
            )

        with patch.dict(
            os.environ,
            {
                "OLLAMA_EMBED_MODEL": "embed-local",
                "KNOWLY_GPU_LAYERS": "0",
                "LLAMACPP_EMBED_MODEL": "embed-local",
                "LLAMACPP_EMBED_URL": "http://127.0.0.1:8082",
            },
        ):
            for provider in ("ollama", "llamacpp"):
                self.assertEqual(
                    await embed(provider, "force", httpx.MockTransport(respond)), [1, 0, 0]
                )
            self.assertEqual(seen[0][1]["options"]["num_gpu"], 0)
            self.assertEqual(seen[1][0], 8082)
            with self.assertRaises(HTTPException):
                await embed(
                    "ollama",
                    "force",
                    httpx.MockTransport(
                        lambda r: httpx.Response(200, json={"embeddings": [[1, "invalid"]]})
                    ),
                )

    async def test_supabase_server_requires_database_and_modern_publishable_key(self):
        from app.security import owner

        with patch.dict(
            os.environ,
            {"KNOWLY_NODE_ROLE": "server", "KNOWLY_AUTH_MODE": "supabase", "DATABASE_URL": ""},
        ):
            with self.assertRaises(RuntimeError):
                with db():
                    pass

        def authenticate(request):
            self.assertEqual(request.headers["apikey"], "sb_publishable_test")
            return httpx.Response(200, json={"id": self.user})

        client = httpx.AsyncClient(transport=httpx.MockTransport(authenticate))
        with (
            patch.dict(
                os.environ,
                {
                    "KNOWLY_AUTH_MODE": "supabase",
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_test",
                },
            ),
            patch("app.security.httpx.AsyncClient", return_value=client),
        ):
            self.assertEqual(await owner("Bearer test-user-session"), self.user)
