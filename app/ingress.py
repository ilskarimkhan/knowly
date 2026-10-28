"""Bounded per-process ingress guard; distributed account quotas live in SQL."""

import os
import time
from collections import OrderedDict

from starlette.responses import JSONResponse


class IngressGuard:
    def __init__(self, app):
        self.app, self.running = app, 0
        self.peers = OrderedDict()
        self.window, self.total = 0, 0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path") == "/health":
            return await self.app(scope, receive, send)
        from app.recovery import locked

        if locked():
            return await JSONResponse(
                {"detail": {"code": "RECOVERY_LOCKED"}},
                status_code=503,
                headers={"Retry-After": "60", "Cache-Control": "no-store"},
            )(scope, receive, send)
        now = int(time.monotonic()) // 60
        if now != self.window:
            self.window, self.total = now, 0
            self.peers.clear()
        peer = (scope.get("client") or ("unknown",))[0]
        count = self.peers.pop(peer, 0) + 1
        self.peers[peer] = count
        if len(self.peers) > 4096:
            self.peers.popitem(last=False)
        self.total += 1
        if (
            self.running >= int(os.getenv("KNOWLY_MAX_HTTP_INFLIGHT", "16"))
            or count > int(os.getenv("KNOWLY_PEER_REQUESTS_PER_MINUTE", "600"))
            or self.total > int(os.getenv("KNOWLY_HTTP_REQUESTS_PER_MINUTE", "3000"))
        ):
            return await JSONResponse(
                {"detail": "Request capacity exceeded"},
                status_code=429,
                headers={"Retry-After": "60"},
            )(scope, receive, send)
        self.running += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self.running -= 1
