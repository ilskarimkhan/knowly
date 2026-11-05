"""Loop-scoped HTTP keep-alive without shared credentials or cookies."""

import asyncio
from contextlib import asynccontextmanager
from http.cookiejar import CookieJar, DefaultCookiePolicy

import httpx

_clients = {}


class ResponseTooLarge(Exception):
    pass


class UnexpectedContentEncoding(Exception):
    pass


async def read_bounded(response, limit):
    """Read an identity-encoded response without trusting its Content-Length."""
    encoding = response.headers.get("content-encoding", "").strip().lower()
    if encoding not in ("", "identity"):
        raise UnexpectedContentEncoding()
    length = response.headers.get("content-length", "")
    if length.isascii() and length.isdigit() and (len(length) > 20 or int(length) > limit):
        raise ResponseTooLarge()
    data = bytearray()
    async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
        if len(data) + len(chunk) > limit:
            raise ResponseTooLarge()
        data.extend(chunk)
    return bytes(data)


class NoCookies(DefaultCookiePolicy):
    def set_ok(self, cookie, request):
        return False

    def return_ok(self, cookie, request):
        return False


async def _lifetime(loop, client):
    try:
        await asyncio.Future()
    finally:
        if _clients.get(loop, (None,))[0] is client:
            _clients.pop(loop, None)
        await client.aclose()


@asynccontextmanager
async def http_client(transport=None):
    if transport is not None:
        async with httpx.AsyncClient(transport=transport, timeout=30) as client:
            yield client
        return
    loop = asyncio.get_running_loop()
    if loop not in _clients:
        client = httpx.AsyncClient(
            timeout=30,
            cookies=CookieJar(policy=NoCookies()),
            limits=httpx.Limits(
                max_connections=16, max_keepalive_connections=8, keepalive_expiry=30
            ),
        )
        keeper = asyncio.create_task(_lifetime(loop, client))
        _clients[loop] = client, keeper
    yield _clients[loop][0]


async def close_http_client():
    entry = _clients.pop(asyncio.get_running_loop(), None)
    if entry:
        entry[1].cancel()
        await asyncio.gather(entry[1], return_exceptions=True)
        if not entry[0].is_closed:
            await entry[0].aclose()
