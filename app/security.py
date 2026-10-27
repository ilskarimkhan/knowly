import hashlib
import os
import re
from uuid import UUID

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Header, HTTPException, Request

from app.blocking import run
from app.db import db
from app.http_client import http_client


def scrub(text):
    text = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[EMAIL]", text)
    # Require phone separators or '+'; preserve ISO dates and short exercise numbers.
    text = re.sub(
        r"(?<!\w)(?:\+\d[\d ()-]{8,}\d|\d{3}[ ()]\d{3}[ ()-]\d{4})(?!\w)", "[PHONE]", text
    )
    return text


def encrypt(value):
    key = os.getenv("KNOWLY_ENCRYPTION_KEY")
    if not key:
        raise HTTPException(503, "Configure KNOWLY_ENCRYPTION_KEY before connecting sources")
    return Fernet(key.encode()).encrypt(value.encode()).decode()


def decrypt(value):
    key = os.getenv("KNOWLY_ENCRYPTION_KEY")
    if not key:
        raise HTTPException(503, "Source encryption unavailable")
    try:
        return Fernet(key.encode()).decrypt(value.encode()).decode()
    except (InvalidToken, ValueError):
        raise HTTPException(503, "Source credentials cannot be decrypted") from None


def _local_owner(token, request):
    from app.limits import write_request

    digest = hashlib.sha256(token.encode()).hexdigest()
    with db() as c:
        row = c.execute("SELECT id FROM users WHERE token_hash=?", (digest,)).fetchone()
    if not row:
        raise HTTPException(401, "Invalid token")
    return write_request(row["id"], request)


async def owner(authorization: str = Header(default=""), request: Request = None):
    from app.limits import write_request

    if not authorization.startswith("Bearer ") or len(authorization) > 10000:
        raise HTTPException(401, "Bearer token required")
    token = authorization[7:]
    auth_mode = os.getenv("KNOWLY_AUTH_MODE", "local")
    if auth_mode not in ("local", "supabase"):
        raise HTTPException(503, "Invalid KNOWLY_AUTH_MODE")
    if auth_mode == "supabase":
        from app.runtime import require_network

        require_network()
        url = os.getenv("SUPABASE_URL", "").rstrip("/")
        key = os.getenv("SUPABASE_PUBLISHABLE_KEY") or os.getenv("SUPABASE_ANON_KEY", "")
        if not url.startswith("https://") or not key:
            raise HTTPException(503, "Supabase Auth is not configured")
        try:
            async with http_client() as client:
                response = await client.get(
                    url + "/auth/v1/user",
                    headers={"apikey": key, "Authorization": authorization},
                    timeout=10,
                )
            if response.status_code >= 500:
                raise HTTPException(503, "Supabase Auth unavailable")
            if response.status_code != 200:
                raise HTTPException(401, "Invalid or expired session")
            return await run(write_request, str(UUID(response.json()["id"])), request)
        except (httpx.HTTPError, ValueError, KeyError):
            raise HTTPException(503, "Supabase Auth unavailable") from None
    return await run(_local_owner, token, request)
