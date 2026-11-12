"""Request-body limits retain capacity for independent clients."""

import asyncio
import unittest

from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.ingress import IngressGuard
from app.main import BodyLimit


def scope(method, path, peer):
    return {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [],
        "client": (peer, 1),
    }


class BodyGuard(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.received = []

        async def app(request, receive, send):
            if request["method"] != "GET":
                self.received.append((await receive())["body"])
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        self.guard = BodyLimit(app)
        self.wrapped = IngressGuard(self.guard)

    async def request(self, method, path, peer, receive):
        messages = []

        async def send(message):
            messages.append(message)

        await self.wrapped(scope(method, path, peer), receive, send)
        return next(item["status"] for item in messages if item["type"] == "http.response.start")

    async def test_slow_bodies_cannot_occupy_all_http_capacity(self):
        ready = asyncio.Queue()
        event = asyncio.Event()

        async def stalled(index):
            sent = False

            async def receive():
                nonlocal sent
                if not sent:
                    sent = True
                    ready.put_nowait(index)
                    return {"type": "http.request", "body": b"x", "more_body": True}
                await event.wait()
                return {"type": "http.disconnect"}

            return await self.request("POST", "/upload", str(index), receive)

        tasks = [asyncio.create_task(stalled(i)) for i in range(self.guard.max_readers)]
        try:
            for _ in tasks:
                await asyncio.wait_for(ready.get(), 1)

            async def empty():
                return {"type": "http.request", "body": b"", "more_body": False}

            self.assertEqual(await self.request("POST", "/upload", "new", empty), 429)
            self.assertEqual(await self.request("GET", "/ready", "new", empty), 200)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        self.assertEqual((self.guard.readers, self.guard.buffered, self.guard.peers), (0, 0, {}))

    async def test_slow_body_times_out_and_releases_its_slot(self):
        self.guard.timeout = 0.05
        event = asyncio.Event()

        async def stalled():
            await event.wait()
            return {"type": "http.disconnect"}

        self.assertEqual(await self.request("POST", "/upload", "peer", stalled), 408)
        self.assertEqual((self.guard.readers, self.guard.buffered, self.guard.peers), (0, 0, {}))

    async def test_peer_limit_and_global_buffer_budget_are_released(self):
        self.guard.max_per_peer = 1
        self.guard.max_buffered = 3
        ready, gate = asyncio.Event(), asyncio.Event()
        sent = False

        async def stalled():
            nonlocal sent
            if not sent:
                sent = True
                ready.set()
                return {"type": "http.request", "body": b"ab", "more_body": True}
            await gate.wait()
            return {"type": "http.disconnect"}

        async def body():
            return {"type": "http.request", "body": b"cd", "more_body": False}

        task = asyncio.create_task(self.request("POST", "/upload", "peer", stalled))
        try:
            await asyncio.wait_for(ready.wait(), 1)
            self.assertEqual(await self.request("POST", "/upload", "peer", body), 429)
            self.assertEqual(await self.request("POST", "/upload", "other", body), 503)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.assertEqual((self.guard.readers, self.guard.buffered, self.guard.peers), (0, 0, {}))
        self.assertEqual(await self.request("POST", "/upload", "peer", body), 200)
        self.assertEqual(self.received, [b"cd"])
        self.assertEqual(self.guard.buffered, 0)

    async def test_buffer_reservation_survives_until_handler_finishes(self):
        started, release = asyncio.Event(), asyncio.Event()

        async def app(request, receive, send):
            self.assertEqual((await receive())["body"], b"ab")
            started.set()
            await release.wait()

        guard = BodyLimit(app)

        async def body():
            return {"type": "http.request", "body": b"ab", "more_body": False}

        async def send(message):
            pass

        task = asyncio.create_task(guard(scope("POST", "/upload", "peer"), body, send))
        try:
            await asyncio.wait_for(started.wait(), 1)
            self.assertEqual(guard.readers, 0)
            self.assertEqual(guard.buffered, 2)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(guard.buffered, 0)

    async def test_forwarded_address_is_trusted_only_from_configured_proxy(self):
        observed = []

        async def app(request, receive, send):
            observed.append(request["client"][0])

        proxy = ProxyHeadersMiddleware(app, trusted_hosts="172.31.248.2")

        async def unused():
            return {"type": "http.disconnect"}

        async def send(message):
            pass

        for peer in ("172.31.248.2", "172.31.248.3"):
            request = scope("GET", "/ready", peer)
            request["headers"] = [(b"x-forwarded-for", b"198.51.100.7")]
            await proxy(request, unused, send)
        self.assertEqual(observed, ["198.51.100.7", "172.31.248.3"])
