"""One-time Microsoft authorization, owned preview and atomic calendar activation."""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from datetime import date
from urllib.parse import urlencode, urlsplit
from uuid import UUID, uuid4

import httpx
from fastapi import HTTPException

from app.blocking import run
from app.calendar_sources import bounds, require_binding, source
from app.db import db, revision
from app.http_client import http_client
from app.privacy import active
from app.runtime import require_network
from app.security import decrypt, encrypt

CALLBACK = "/api/calendar/microsoft/callback"
LIFETIME = 900


def configuration():
    try:
        client = str(UUID(os.environ["KNOWLY_MICROSOFT_CLIENT_ID"]))
        tenant = os.getenv("KNOWLY_MICROSOFT_TENANT", "common").lower()
        if tenant not in ("common", "organizations", "consumers"):
            tenant = str(UUID(tenant))
        secret = os.environ["KNOWLY_MICROSOFT_CLIENT_SECRET"]
        redirect = os.environ["KNOWLY_MICROSOFT_REDIRECT_URI"]
        u = urlsplit(redirect)
        if (
            u.scheme != "https"
            or not u.hostname
            or u.username is not None
            or u.password is not None
            or u.query
            or u.fragment
            or u.path != CALLBACK
            or u.port not in (None, 443)
            or not 10 <= len(secret) <= 16384
            or any(x.isspace() for x in secret)
        ):
            raise ValueError()
        return client, tenant, secret, redirect
    except (KeyError, ValueError):
        raise HTTPException(503, {"code": "MICROSOFT_NOT_CONFIGURED"}) from None


def _row(c, user, session_id, binding=None, *, current=True):
    row = c.execute(
        "SELECT * FROM calendar_oauth_sessions WHERE user_id=? AND id=?", (user, session_id)
    ).fetchone()
    if not row or row["expires_at"] <= time.time():
        raise HTTPException(404, "Calendar authorization expired or not found")
    active(c, user)
    stored = (row["binding_source"], row["binding_channel"]) if row["binding_source"] else None
    if stored != binding:
        raise HTTPException(403, "Calendar authorization belongs to another session")
    require_binding(c, user, stored)
    parent = source(c, user, row["source_id"])
    if current and row["status"] != "applied":
        watch = c.execute(
            "SELECT version FROM calendar_graph_watch WHERE user_id=? AND source_id=?",
            (user, row["source_id"]),
        ).fetchone()
        if (
            not parent["enabled"]
            or parent["version"] != row["source_version"]
            or (watch["version"] if watch else 0) != row["watch_version"]
        ):
            raise HTTPException(409, "Calendar changed; restart Microsoft connection")
    return row


def start(
    user, ident, start_day, end_day, background, interval_minutes, binding=None, reset_cursor=False
):
    require_network(user)
    _, _, _, redirect = configuration()
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    pairing_code = f"{secrets.randbelow(100000000):08d}"
    ident_session, now = str(uuid4()), time.time()
    with db(write=True) as c:
        revision(c, user)
        require_binding(c, user, binding)
        parent = source(c, user, ident)
        if not parent["enabled"]:
            raise HTTPException(409, "Calendar is disabled")
        bounds(start_day, end_day, parent["timezone"])
        watch = c.execute(
            "SELECT version,enabled,last_error FROM calendar_graph_watch WHERE user_id=? AND source_id=?",
            (user, ident),
        ).fetchone()
        if watch and (watch["enabled"] or watch["last_error"]) and not background:
            raise HTTPException(409, "Stop calendar monitoring before a one-time import")
        c.execute(
            "DELETE FROM calendar_oauth_sessions WHERE user_id=? AND (source_id=? OR expires_at<=?)",
            (user, ident, now),
        )
        c.execute(
            "INSERT INTO calendar_oauth_sessions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                ident_session,
                user,
                ident,
                hashlib.sha256(state.encode()).hexdigest(),
                encrypt(
                    json.dumps(
                        {
                            "verifier": verifier,
                            "state": state,
                            "pairing_code": pairing_code,
                            "attempts": 0,
                            "interval_minutes": interval_minutes,
                            "reset_cursor": reset_cursor,
                        }
                    )
                ),
                "pending",
                now + LIFETIME,
                parent["version"],
                watch["version"] if watch else 0,
                start_day.isoformat(),
                end_day.isoformat(),
                int(background),
                binding[0] if binding else None,
                binding[1] if binding else None,
                None,
            ),
        )
    return {
        "session_id": ident_session,
        "launch_url": redirect[: -len(CALLBACK)]
        + "/api/calendar/microsoft/launch/"
        + ident_session,
        "pairing_code": pairing_code,
        "expires_in": LIFETIME,
    }


def launch(session_id, pairing_code):
    client, tenant, _, redirect = configuration()
    with db(read_only=True) as c:
        initial = c.execute(
            "SELECT user_id FROM calendar_oauth_sessions WHERE id=?", (session_id,)
        ).fetchone()
    if not initial:
        return None
    user = initial["user_id"]
    require_network(user)
    with db(write=True) as c:
        revision(c, user)
        raw = c.execute(
            "SELECT * FROM calendar_oauth_sessions WHERE id=? AND user_id=?", (session_id, user)
        ).fetchone()
        if not raw or raw["status"] != "pending":
            return None
        binding = (raw["binding_source"], raw["binding_channel"]) if raw["binding_source"] else None
        try:
            row = _row(c, user, session_id, binding)
        except HTTPException:
            return None
        data = json.loads(decrypt(row["ciphertext"]))
        if (
            not isinstance(pairing_code, str)
            or not re.fullmatch(r"[0-9]{8}", pairing_code)
            or not hmac.compare_digest(data["pairing_code"], pairing_code)
        ):
            data["attempts"] += 1
            failed = data["attempts"] >= 5
            c.execute(
                "UPDATE calendar_oauth_sessions SET status=?,ciphertext=? WHERE id=? AND status='pending'",
                (
                    "failed" if failed else "pending",
                    "" if failed else encrypt(json.dumps(data)),
                    session_id,
                ),
            )
            return None
        browser = secrets.token_urlsafe(32)
        data["browser_hash"] = hashlib.sha256(browser.encode()).hexdigest()
        data.pop("pairing_code")
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(data["verifier"].encode()).digest())
            .decode()
            .rstrip("=")
        )
        params = {
            "client_id": client,
            "response_type": "code",
            "redirect_uri": redirect,
            "response_mode": "form_post",
            "scope": "User.Read Calendars.Read" + (" offline_access" if row["background"] else ""),
            "state": data.pop("state"),
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        c.execute(
            "UPDATE calendar_oauth_sessions SET status='redirected',ciphertext=? WHERE id=? AND status='pending'",
            (encrypt(json.dumps(data)), session_id),
        )
        return f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize?" + urlencode(
            params
        ), browser


def callback(state, code, denied=False, browser=None):
    if not isinstance(state, str) or not re.fullmatch(r"[A-Za-z0-9_-]{40,100}", state):
        return False
    if not denied and (
        not isinstance(code, str) or not 1 <= len(code) <= 8192 or any(x.isspace() for x in code)
    ):
        return False
    digest = hashlib.sha256(state.encode()).hexdigest()
    with db(write=True) as c:
        row = c.execute(
            "SELECT * FROM calendar_oauth_sessions WHERE state_hash=?", (digest,)
        ).fetchone()
        if not row or row["expires_at"] <= time.time() or row["status"] != "redirected":
            return False
        binding = (row["binding_source"], row["binding_channel"]) if row["binding_source"] else None
        try:
            _row(c, row["user_id"], row["id"], binding)
        except HTTPException:
            c.execute("DELETE FROM calendar_oauth_sessions WHERE id=?", (row["id"],))
            return False
        data = json.loads(decrypt(row["ciphertext"]))
        if (
            not isinstance(browser, str)
            or len(browser) > 100
            or not hmac.compare_digest(
                data.get("browser_hash", ""), hashlib.sha256(browser.encode()).hexdigest()
            )
        ):
            return False
        data.pop("browser_hash", None)
        if not denied:
            data["code"] = code
        else:
            data = {}
        update = c.execute(
            "UPDATE calendar_oauth_sessions SET status=?,ciphertext=? WHERE id=? AND status='redirected'",
            ("denied" if denied else "received", encrypt(json.dumps(data)), row["id"]),
        )
        return update.rowcount == 1


def status(user, session_id, binding=None):
    with db(read_only=True) as c:
        row = _row(c, user, session_id, binding)
        value = {
            "status": row["status"],
            "calendar_id": row["source_id"],
            "background": bool(row["background"]),
        }
        if row["status"] == "applied":
            value["result"] = json.loads(row["result"])
        if row["status"] == "pending":
            value["pairing_code"] = json.loads(decrypt(row["ciphertext"]))["pairing_code"]
        return value


def current(user, ident, binding=None):
    with db(read_only=True) as c:
        active(c, user)
        require_binding(c, user, binding)
        source(c, user, ident)
        row = c.execute(
            "SELECT id FROM calendar_oauth_sessions WHERE user_id=? AND source_id=? AND expires_at>? ORDER BY expires_at DESC LIMIT 1",
            (user, ident, time.time()),
        ).fetchone()
        if not row:
            return {"status": "none"}
        try:
            value = _row(c, user, row["id"], binding)
        except HTTPException as error:
            if error.status_code == 409:
                return {"status": "stale"}
            raise
        result = {"status": value["status"], "session_id": value["id"]}
        if value["status"] == "pending":
            result["pairing_code"] = json.loads(decrypt(value["ciphertext"]))["pairing_code"]
            redirect = configuration()[3]
            result["launch_url"] = (
                redirect[: -len(CALLBACK)] + "/api/calendar/microsoft/launch/" + value["id"]
            )
        return result


def cancel(user, session_id, binding=None):
    with db(write=True) as c:
        revision(c, user)
        row = _row(c, user, session_id, binding, current=False)
        if row["status"] == "applied":
            raise HTTPException(409, "Connection was applied; stop monitoring separately")
        c.execute(
            "DELETE FROM calendar_oauth_sessions WHERE user_id=? AND id=?", (user, session_id)
        )
    return {"status": "cancelled"}


def review(user, session_id, binding=None):
    with db(read_only=True) as c:
        row = _row(c, user, session_id, binding)
        if row["status"] != "review":
            raise HTTPException(409, "Calendar preview is unavailable")
        data = json.loads(decrypt(row["ciphertext"]))
        draft = c.execute(
            "SELECT * FROM calendar_imports WHERE id=? AND user_id=? AND source_id=?",
            (data["preview_id"], user, row["source_id"]),
        ).fetchone()
        if not draft or draft["status"] != "pending" or draft["expires_at"] <= time.time():
            raise HTTPException(409, "Calendar preview expired")
        raw = decrypt(draft["ciphertext"])
        if (
            hashlib.sha256(raw.encode()).hexdigest() != data["digest"]
            or draft["digest"] != data["digest"]
        ):
            raise HTTPException(409, "Calendar preview integrity check failed")
        value = json.loads(raw)
        return {
            "id": draft["id"],
            "calendar_id": row["source_id"],
            "added": value["added"],
            "updated": value["updated"],
            "removed": value["removed"],
            "events": value["events"],
            "added_events": value.get("added_events", []),
            "updated_events": value.get("updated_events", []),
            "removed_events": value.get("removed_events", []),
        }


def _claim(user, session_id, previous, target, binding):
    with db(write=True) as c:
        revision(c, user)
        row = _row(c, user, session_id, binding)
        if row["status"] != previous:
            raise HTTPException(409, "Calendar authorization is not ready")
        if (
            c.execute(
                "UPDATE calendar_oauth_sessions SET status=? WHERE user_id=? AND id=? AND status=?",
                (target, user, session_id, previous),
            ).rowcount
            != 1
        ):
            raise HTTPException(409, "Calendar authorization changed")
        return dict(row), json.loads(decrypt(row["ciphertext"]))


def _save(user, session_id, previous, target, data, binding):
    with db(write=True) as c:
        revision(c, user)
        row = _row(c, user, session_id, binding)
        if row["status"] != previous:
            raise HTTPException(409, "Calendar authorization changed")
        c.execute(
            "UPDATE calendar_oauth_sessions SET status=?,ciphertext=? WHERE user_id=? AND id=? AND status=?",
            (target, encrypt(json.dumps(data)), user, session_id, previous),
        )


def _fail(user, session_id, previous, target, clear=False):
    with db(write=True) as c:
        c.execute(
            "UPDATE calendar_oauth_sessions SET status=?,ciphertext=CASE WHEN ?=1 THEN '' ELSE ciphertext END WHERE user_id=? AND id=? AND status=?",
            (target, int(clear), user, session_id, previous),
        )


def _check_exchange(user, session_id, binding):
    require_network(user)
    with db(read_only=True) as c:
        row = _row(c, user, session_id, binding)
        if row["status"] != "exchanging":
            raise HTTPException(409, "Calendar authorization changed")


async def preview(user, session_id, binding=None):
    from app.calendar_graph import prepare

    require_network(user)
    client_id, tenant, client_secret, redirect = configuration()
    current = await run(status, user, session_id, binding)
    if current["status"] == "review":
        return await run(review, user, session_id, binding)
    if current["status"] == "received":
        row, data = await run(_claim, user, session_id, "received", "exchanging", binding)
        try:
            require_network(user)
            async with http_client() as client:
                await run(_check_exchange, user, session_id, binding)
                async with client.stream(
                    "POST",
                    f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
                    data={
                        "client_id": client_id,
                        "client_secret": client_secret,
                        "grant_type": "authorization_code",
                        "code": data["code"],
                        "redirect_uri": redirect,
                        "code_verifier": data["verifier"],
                    },
                    timeout=15,
                    follow_redirects=False,
                ) as response:
                    if response.status_code != 200:
                        raise HTTPException(502, "Microsoft authorization failed; reconnect")
                    chunks, size = [], 0
                    async for chunk in response.aiter_bytes():
                        size += len(chunk)
                        if size > 65536:
                            raise HTTPException(502, "Microsoft authorization response is invalid")
                        chunks.append(chunk)
                    tokens = json.loads(b"".join(chunks))
            if not isinstance(tokens, dict):
                raise ValueError()
            access, refresh = tokens.get("access_token"), tokens.get("refresh_token")
            if (
                not isinstance(access, str)
                or not 10 <= len(access) <= 8192
                or any(x.isspace() for x in access)
            ):
                raise ValueError()
            if row["background"] and (
                not isinstance(refresh, str)
                or not 10 <= len(refresh) <= 16384
                or any(x.isspace() for x in refresh)
            ):
                raise ValueError()
            safe = {
                "access_token": access,
                "refresh_token": refresh if row["background"] else None,
                "interval_minutes": data["interval_minutes"],
                "reset_cursor": data["reset_cursor"],
            }
            await run(_save, user, session_id, "exchanging", "authorized", safe, binding)
        except (httpx.HTTPError, ValueError, KeyError, HTTPException):
            await run(_fail, user, session_id, "exchanging", "failed", True)
            raise HTTPException(502, "Microsoft authorization failed; reconnect") from None
    row, data = await run(_claim, user, session_id, "authorized", "reviewing", binding)
    try:

        def guard(c):
            checked = _row(c, user, session_id, binding)
            if checked["status"] != "reviewing":
                raise HTTPException(409, "Calendar authorization changed")

        draft = await prepare(
            user,
            row["source_id"],
            data["access_token"],
            date.fromisoformat(row["start_day"]),
            date.fromisoformat(row["end_day"]),
            binding=binding,
            extra_guard=guard,
            reset_cursor=data["reset_cursor"],
        )
        data.pop("access_token", None)
        data.update({"preview_id": draft["id"], "digest": draft["digest"]})
        await run(_save, user, session_id, "reviewing", "review", data, binding)
        return draft
    except BaseException:
        await run(_fail, user, session_id, "reviewing", "authorized")
        raise


def apply(user, session_id, binding=None):
    from pydantic import SecretStr

    from app.api_calendar import GraphWatch
    from app.calendar_graph_watch import configure_in_transaction
    from app.calendar_sources import apply_in_transaction

    require_network(user)
    client, tenant, secret, _ = configuration()
    with db(write=True) as c:
        revision(c, user)
        row = _row(c, user, session_id, binding)
        if row["status"] == "applied":
            return json.loads(row["result"])
        if row["status"] != "review":
            raise HTTPException(409, "Review calendar changes first")
        data = json.loads(decrypt(row["ciphertext"]))
        result = apply_in_transaction(
            c, user, row["source_id"], data["preview_id"], data["digest"], binding=binding
        )
        if row["background"]:
            body = GraphWatch(
                client_id=UUID(client),
                tenant=tenant,
                refresh_token=SecretStr(data["refresh_token"]),
                client_secret=SecretStr(secret),
                interval_minutes=data["interval_minutes"],
                acknowledges_background_access=True,
            )
            configure_in_transaction(
                c,
                user,
                row["source_id"],
                body,
                binding=binding,
                expected_version=row["watch_version"],
            )
        result["monitoring_enabled"] = bool(row["background"])
        c.execute(
            "UPDATE calendar_oauth_sessions SET status='applied',ciphertext='',result=?,expires_at=? WHERE user_id=? AND id=?",
            (json.dumps(result), time.time() + 3600, user, session_id),
        )
        return result
