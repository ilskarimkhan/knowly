"""Exercise DNS pinning, TLS identity and conservative page extraction without internet."""

import asyncio
import socket
import ssl
import unittest
from unittest.mock import AsyncMock, patch

import httpcore
from fastapi import HTTPException

from app.page_fetch import (
    fetch,
    normalized_url,
    public_address,
    resolve,
    robots_allowed,
    text_from_html,
)


class FakeStream(httpcore.AsyncNetworkStream):
    def __init__(self, robots, page):
        self.robots, self.page = robots, page
        self.pending = b""
        self.requests = []
        self.tls = None

    async def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        self.tls = (ssl_context.check_hostname, ssl_context.verify_mode, server_hostname)
        return self

    async def write(self, buffer, timeout=None):
        if buffer.startswith(b"GET "):
            self.requests.append(buffer)
            path = buffer.split(b" ", 2)[1]
            status, headers, body = self.robots if path == b"/robots.txt" else self.page
            self.pending = (
                b"HTTP/1.1 "
                + str(status).encode()
                + b" Result\r\n"
                + b"Content-Length: "
                + str(len(body)).encode()
                + b"\r\n"
                + headers
                + b"\r\n"
                + body
            )

    async def read(self, max_bytes, timeout=None):
        value, self.pending = self.pending[:max_bytes], self.pending[max_bytes:]
        return value

    async def aclose(self):
        pass

    def get_extra_info(self, info):
        return None


class FakeBackend:
    def __init__(self, stream):
        self.stream, self.connections = stream, []

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        self.connections.append((host, port, local_address))
        return self.stream

    async def sleep(self, seconds):
        pass


class PageFetch(unittest.IsolatedAsyncioTestCase):
    def test_url_and_ip_validation(self):
        for url in (
            "http://example.com/",
            "https://127.0.0.1/",
            "https://127.1/",
            "https://example.com:8443/",
            "https://user:pass@example.com/",
            "https://example.com/a?token=secret",
            "https://example.com/#anchor",
            "https://example.com/%2e%2e/private",
            "https://example.com/a%2fb",
            "https://example.local/",
            "https://example.com/\\x",
            "file:///etc/passwd",
        ):
            with self.subTest(url=url), self.assertRaises(HTTPException):
                normalized_url(url)
        self.assertEqual(
            normalized_url("https://EXAMPLE.com/a%20b")[0], "https://example.com/a%20b"
        )
        for ip in (
            "127.0.0.1",
            "10.0.0.1",
            "169.254.169.254",
            "224.0.0.1",
            "::1",
            "::ffff:8.8.8.8",
            "2002:0808:0808::1",
        ):
            self.assertFalse(public_address(ip), ip)
        self.assertTrue(public_address("8.8.8.8"))

    async def test_dns_rejects_even_one_private_answer(self):
        loop = asyncio.get_running_loop()
        answers = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443)),
        ]
        with (
            patch.object(loop, "getaddrinfo", AsyncMock(return_value=answers)),
            self.assertRaises(HTTPException) as error,
        ):
            await resolve("example.com")
        self.assertEqual(error.exception.detail["code"], "PAGE_ADDRESS_FORBIDDEN")

    def test_robots_longest_rule_wildcards_and_agent_priority(self):
        robots = b"User-agent: *\nAllow: /\nDisallow: /private\nDisallow: /*secret$\n"
        self.assertTrue(robots_allowed(robots, "/study"))
        self.assertFalse(robots_allowed(robots, "/private/file"))
        self.assertFalse(robots_allowed(robots, "/mysecret"))
        self.assertTrue(robots_allowed(robots, "/mysecret/more"))
        self.assertFalse(robots_allowed(b"User-agent: *\nDisallow: /a%2Fb", "/a/b"))
        specific = b"User-agent: *\nDisallow: /\nUser-agent: KnowlyPageReader\nAllow: /study\n"
        self.assertTrue(robots_allowed(specific, "/study"))
        self.assertFalse(robots_allowed(b"User-agent: *\nCrawl-delay: 1", "/"))

    def test_content_removes_hidden_and_restricted_parts(self):
        html = b"<html><head><title>Study</title><script>secret</script></head><body><p>Visible lesson</p><div data-nosnippet>private</div><script>ignore</script></body></html>"
        item = text_from_html(html, "text/html", "")
        self.assertEqual(item["title"], "Study")
        self.assertEqual(item["text"], "Visible lesson")
        for header in ("noai", "max-snippet:0", "noindex"):
            with self.assertRaises(HTTPException):
                text_from_html(html, "text/html", header)
        with self.assertRaises(HTTPException):
            text_from_html(b'<meta name="robots" content="nosnippet"><p>text</p>', "text/html", "")
        with self.assertRaises(HTTPException):
            text_from_html(b"<div>" * 130 + b"text", "text/html", "")

    async def test_connection_is_pinned_and_tls_checks_original_hostname(self):
        stream = FakeStream(
            (200, b"Content-Type: text/plain\r\n", b"User-agent: *\nAllow: /"),
            (
                200,
                b"Content-Type: text/html; charset=utf-8\r\n",
                b"<title>Title</title><p>Useful text</p>",
            ),
        )
        backend = FakeBackend(stream)
        checks = AsyncMock()
        loop = asyncio.get_running_loop()
        public = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))]
        private = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
        with (
            patch.object(loop, "getaddrinfo", AsyncMock(side_effect=[public, private])) as dns,
            patch("app.page_fetch.httpcore.AnyIOBackend", return_value=backend),
        ):
            value = await fetch("https://example.com/lesson", checks)
        self.assertEqual(dns.await_count, 1)
        self.assertEqual(backend.connections, [("8.8.8.8", 443, None)])
        self.assertEqual(stream.tls, (True, ssl.CERT_REQUIRED, "example.com"))
        self.assertEqual(len(stream.requests), 2)
        self.assertIn(b"Host: example.com", stream.requests[1])
        self.assertNotIn(b"Cookie:", stream.requests[1])
        self.assertNotIn(b"Authorization:", stream.requests[1])
        self.assertEqual(checks.await_count, 3)
        self.assertEqual(value["text"], "Useful text")

    async def test_oversized_and_compressed_pages_are_rejected(self):
        for header, body in (
            (b"Content-Type: text/plain\r\n", b"x" * (256 * 1024 + 1)),
            (b"Content-Type: text/plain\r\nContent-Encoding: gzip\r\n", b"compressed"),
        ):
            stream = FakeStream(
                (200, b"Content-Type: text/plain\r\n", b"User-agent: *\nAllow: /"),
                (200, header, body),
            )
            with (
                patch("app.page_fetch.resolve", AsyncMock(return_value="8.8.8.8")),
                patch("app.page_fetch.httpcore.AnyIOBackend", return_value=FakeBackend(stream)),
                self.assertRaises(HTTPException),
            ):
                await fetch("https://example.com/lesson", AsyncMock())

    async def test_robots_denial_and_redirect_do_not_request_page(self):
        for status, rules in (
            (200, b"User-agent: *\nDisallow: /"),
            (200, b"<html>challenge</html>"),
            (302, b""),
        ):
            stream = FakeStream(
                (status, b"Content-Type: text/plain\r\n", rules),
                (200, b"Content-Type: text/plain\r\n", b"private"),
            )
            backend = FakeBackend(stream)
            with (
                patch("app.page_fetch.resolve", AsyncMock(return_value="8.8.8.8")),
                patch("app.page_fetch.httpcore.AnyIOBackend", return_value=backend),
                self.assertRaises(HTTPException),
            ):
                await fetch("https://example.com/lesson", AsyncMock())
            self.assertEqual(len(stream.requests), 1)

    async def test_page_redirect_is_not_followed(self):
        stream = FakeStream((404, b"", b""), (302, b"Location: http://169.254.169.254/\r\n", b""))
        backend = FakeBackend(stream)
        with (
            patch("app.page_fetch.resolve", AsyncMock(return_value="8.8.8.8")),
            patch("app.page_fetch.httpcore.AnyIOBackend", return_value=backend),
            self.assertRaises(HTTPException),
        ):
            await fetch("https://example.com/lesson", AsyncMock())
        self.assertEqual(len(stream.requests), 2)
        self.assertTrue(backend.connections)
        self.assertTrue(all(item == ("8.8.8.8", 443, None) for item in backend.connections))
