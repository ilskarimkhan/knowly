"""Untrusted upstream responses must not exhaust memory or bypass size limits."""

import json
import os
import tempfile
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app.connectors import download_attachment
from app.documents import delete_original, original, parse_async, parse_bytes, store_original


class Chunks(httpx.AsyncByteStream):
    def __init__(self, chunk, count):
        self.chunk, self.count, self.reads, self.closed = chunk, count, 0, False

    async def __aiter__(self):
        for _ in range(self.count):
            self.reads += 1
            yield self.chunk

    async def aclose(self):
        self.closed = True


class BrokenStream(httpx.AsyncByteStream):
    def __init__(self):
        self.closed = False

    async def __aiter__(self):
        yield b"partial"
        raise httpx.ReadError("connection interrupted")

    async def aclose(self):
        self.closed = True


class BoundedDownloads(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_NODE_ROLE": "server",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_STORAGE": "supabase",
                "SUPABASE_URL": "https://test.supabase.co",
                "SUPABASE_SECRET_KEY": "sb_secret_synthetic",
                "KNOWLY_DB": self.tmp.name + "/db",
                "KNOWLY_FILE_ROOT": self.tmp.name + "/files",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            },
            clear=True,
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.user, self.document = str(uuid4()), str(uuid4())

    async def test_storage_stops_stream_and_rejects_compression(self):
        client_class = httpx.AsyncClient
        for headers, expected_reads in (
            ({}, 2),
            ({"Content-Length": "99999999"}, 0),
            ({"Content-Encoding": "gzip"}, 0),
        ):
            stream = Chunks(b"x" * 65536, 100)

            def respond(request, headers=headers, stream=stream):
                self.assertEqual(request.headers["accept-encoding"], "identity")
                return httpx.Response(200, headers=headers, stream=stream)

            def client(**kwargs):
                return client_class(transport=httpx.MockTransport(respond), **kwargs)

            with (
                patch("app.documents.httpx.AsyncClient", side_effect=client),
                patch("app.documents.MAX_BYTES", 100000),
            ):
                with self.assertRaises(HTTPException) as caught:
                    await original(self.user, self.document, "txt")
            self.assertEqual(caught.exception.status_code, 502)
            self.assertEqual(stream.reads, expected_reads)
            self.assertTrue(stream.closed)

    async def test_storage_upload_and_delete_do_not_buffer_response_body(self):
        client_class = httpx.AsyncClient
        streams = []

        def respond(request):
            stream = Chunks(b"unneeded", 100)
            streams.append(stream)
            return httpx.Response(200, stream=stream)

        def client(**kwargs):
            return client_class(transport=httpx.MockTransport(respond), **kwargs)

        with patch("app.documents.httpx.AsyncClient", side_effect=client):
            await store_original(self.user, self.document, "txt", b"ok")
            await delete_original(self.user, self.document, "txt")
        self.assertEqual([s.reads for s in streams], [0, 0])
        self.assertTrue(all(s.closed for s in streams))

    async def test_encrypted_local_original_at_limit_and_oversized_files(self):
        with (
            patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "device"}),
            patch("app.documents.MAX_BYTES", 32),
        ):
            data = b"x" * 32
            await store_original(self.user, self.document, "txt", data)
            self.assertEqual(await original(self.user, self.document, "txt"), data)
            with self.assertRaises(HTTPException) as caught:
                await store_original(self.user, self.document, "txt", b"x" * 33)
            self.assertEqual(caught.exception.status_code, 413)
            path = os.path.join(self.tmp.name, "files", self.user, self.document, "original.txt")
            with open(path, "wb") as file:
                file.write(b"x" * 300)
            with self.assertRaises(HTTPException) as caught:
                await original(self.user, self.document, "txt")
            self.assertEqual(caught.exception.status_code, 413)

    async def test_parser_valid_and_oversized_responses_without_local_fallback(self):
        parsed = parse_bytes("txt", b"Valid assignment")
        streams = []

        @asynccontextmanager
        async def client():
            def respond(request):
                self.assertEqual(request.headers["accept-encoding"], "identity")
                stream = streams[-1]
                return httpx.Response(200, stream=stream)

            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as instance:
                yield instance

        with (
            patch.dict(
                os.environ,
                {"KNOWLY_PARSER_URL": "http://parser:8001", "KNOWLY_PARSER_TOKEN": "synthetic"},
            ),
            patch("app.http_client.http_client", client),
            patch("app.local_process.run", AsyncMock()) as local,
        ):
            streams.append(Chunks(json.dumps(parsed).encode(), 1))
            self.assertEqual(await parse_async("a.txt", b"Valid assignment"), parsed)
            streams.append(Chunks(b"x" * 65536, 100))
            with self.assertRaises(HTTPException) as caught:
                await parse_async("a.txt", b"Valid assignment")
            self.assertEqual(caught.exception.status_code, 422)
            self.assertEqual(streams[-1].reads, 65)
            self.assertTrue(streams[-1].closed)
            local.assert_not_awaited()

    async def test_parser_connection_loss_fails_closed_without_local_fallback(self):
        stream = BrokenStream()

        @asynccontextmanager
        async def client():
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(lambda request: httpx.Response(200, stream=stream))
            ) as instance:
                yield instance

        with (
            patch.dict(
                os.environ,
                {"KNOWLY_PARSER_URL": "http://parser:8001", "KNOWLY_PARSER_TOKEN": "synthetic"},
            ),
            patch("app.http_client.http_client", client),
            patch("app.local_process.run", AsyncMock()) as local,
            self.assertRaises(HTTPException) as caught,
        ):
            await parse_async("a.txt", b"Valid assignment")
        self.assertEqual(caught.exception.status_code, 503)
        self.assertTrue(stream.closed)
        local.assert_not_awaited()

    async def test_telegram_attachment_stops_oversized_stream(self):
        client_class = httpx.AsyncClient
        stream = Chunks(b"x" * 65536, 100)

        def respond(request):
            self.assertEqual(request.headers["accept-encoding"], "identity")
            return httpx.Response(200, stream=stream)

        def client(**kwargs):
            return client_class(transport=httpx.MockTransport(respond), **kwargs)

        source = {"platform": "telegram", "user_id": self.user}
        credentials = {"bot_token": "synthetic"}
        with (
            patch("app.connectors.httpx.AsyncClient", side_effect=client),
            patch(
                "app.connectors.request_json",
                AsyncMock(return_value={"result": {"file_path": "a/file.txt"}}),
            ),
            patch("app.documents.MAX_BYTES", 100000),
        ):
            with self.assertRaises(HTTPException) as caught:
                await download_attachment(source, credentials, {"file_id": "file"})
        self.assertEqual(caught.exception.status_code, 413)
        self.assertEqual(stream.reads, 2)
        self.assertTrue(stream.closed)
