"""Delegated Microsoft Graph calendarView delta, with reviewed cursor commits."""

import asyncio
import hashlib
import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit
from uuid import UUID, uuid4, uuid5

import httpx
from fastapi import HTTPException

from app.blocking import run
from app.calendar_sources import bounds, source
from app.db import db, revision
from app.http_client import http_client
from app.security import decrypt, encrypt

ORIGIN = "https://graph.microsoft.com"
DELTA_PATH = "/v1.0/me/calendarView/delta"


def safe_link(value):
    if not isinstance(value, str) or len(value) > 8192:
        raise HTTPException(502, "Graph pagination link is invalid")
    try:
        url = urlsplit(value)
        valid = (
            url.scheme == "https"
            and url.hostname == "graph.microsoft.com"
            and url.port in (None, 443)
            and not url.username
            and not url.password
            and not url.fragment
            and url.path == DELTA_PATH
        )
    except ValueError:
        valid = False
    if not valid:
        raise HTTPException(502, "Graph pagination link is invalid")
    return value


def graph_time(value):
    if (
        not isinstance(value, dict)
        or value.get("timeZone") != "UTC"
        or not isinstance(value.get("dateTime"), str)
    ):
        raise HTTPException(422, "Graph did not return UTC event times")
    try:
        result = datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00"))
        if result.tzinfo is None:
            result = result.replace(tzinfo=timezone.utc)
        if result.utcoffset().total_seconds() != 0:
            raise ValueError()
        return result.timestamp()
    except (ValueError, OverflowError):
        raise HTTPException(422, "Graph event time is invalid") from None


async def read_json(
    client, user, ident, version, url, headers, watch_version=None, binding=None, extra_guard=None
):
    from app.privacy import active
    from app.runtime import require_network

    def guard():
        require_network(user)
        with db(read_only=True) as c:
            active(c, user)
            from app.calendar_sources import require_binding

            require_binding(c, user, binding)
            if extra_guard is not None:
                extra_guard(c)
            row = source(c, user, ident)
            if not row["enabled"] or row["version"] != version:
                raise HTTPException(409, "Calendar is disabled or changed")
            if watch_version is not None:
                from app.calendar_graph_watch import require_watch

                require_watch(c, user, ident, watch_version)

    await run(guard)
    try:
        async with client.stream(
            "GET", url, headers=headers, follow_redirects=False, timeout=10
        ) as response:
            if response.status_code == 410:
                raise HTTPException(
                    409,
                    {
                        "code": "GRAPH_CURSOR_EXPIRED",
                        "detail": "Create a new calendar and reconnect",
                    },
                )
            if response.status_code in (401, 403):
                raise HTTPException(
                    403,
                    {
                        "code": "GRAPH_AUTH_INVALID",
                        "detail": "Graph authorization is invalid or expired",
                    },
                )
            if response.status_code != 200:
                raise HTTPException(502, "Graph calendar is unavailable")
            chunks, size = [], 0
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > 2 * 1024 * 1024:
                    raise HTTPException(413, "Graph response exceeds limit")
                chunks.append(chunk)
            value = json.loads(b"".join(chunks))
            if not isinstance(value, dict):
                raise ValueError()
            return value
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "Graph calendar is unavailable") from None


def snapshot(user, ident, start_day, end_day, replace_window=False):
    with db(read_only=True) as c:
        info = dict(source(c, user, ident))
        start, end = bounds(start_day, end_day, info["timezone"])
        row = c.execute(
            "SELECT ciphertext FROM calendar_graph_state WHERE user_id=? AND source_id=?",
            (user, ident),
        ).fetchone()
        state = json.loads(decrypt(row["ciphertext"])) if row else None
        if (
            state
            and not replace_window
            and (
                state.get("start_at") != start.timestamp() or state.get("end_at") != end.timestamp()
            )
        ):
            raise HTTPException(
                409, "Graph delta is tied to its original window; create a new calendar"
            )
        if replace_window and not state:
            raise HTTPException(409, "A connected Graph calendar is required")
        if (
            not state
            and c.execute(
                "SELECT 1 FROM calendar_events WHERE user_id=? AND source_id=? LIMIT 1",
                (user, ident),
            ).fetchone()
        ):
            raise HTTPException(409, "Use a new empty calendar for Graph")
        return info, state, start, end


async def prepare(
    user,
    ident,
    token,
    start_day,
    end_day,
    watch_version=None,
    binding=None,
    extra_guard=None,
    reset_cursor=False,
    replace_window=False,
):
    if replace_window and (watch_version is None or not reset_cursor or extra_guard is None):
        raise HTTPException(403, "Window replacement requires an authorized watch")
    info, state, start, end = await run(snapshot, user, ident, start_day, end_day, replace_window)
    headers = {
        "Authorization": "Bearer " + token,
        "Prefer": 'outlook.timezone="UTC", IdType="ImmutableId"',
        "Accept": "application/json",
    }
    first = (
        ORIGIN
        + DELTA_PATH
        + "?"
        + urlencode({"startDateTime": start.isoformat(), "endDateTime": end.isoformat()})
    )
    link = safe_link(state["delta_link"] if state and not reset_cursor else first)
    records, seen_urls, seen_ids = [], set(), set()
    async with asyncio.timeout(60), http_client() as client:
        account = await read_json(
            client,
            user,
            ident,
            info["version"],
            ORIGIN + "/v1.0/me?$select=id",
            headers,
            watch_version,
            binding,
            extra_guard,
        )
        account_id = account.get("id")
        if not isinstance(account_id, str) or not 1 <= len(account_id) <= 256:
            raise HTTPException(502, "Graph account identity is unavailable")
        account_hash = hashlib.sha256(account_id.encode()).hexdigest()
        if state and state.get("account_hash") != account_hash:
            raise HTTPException(403, "Graph account does not match this calendar")
        delta = None
        for _ in range(20):
            if link in seen_urls:
                raise HTTPException(502, "Graph pagination loop detected")
            seen_urls.add(link)
            page = await read_json(
                client,
                user,
                ident,
                info["version"],
                link,
                headers,
                watch_version,
                binding,
                extra_guard,
            )
            items = page.get("value")
            if not isinstance(items, list) or len(records) + len(items) > 2000:
                raise HTTPException(413, "Graph calendar response exceeds limit")
            for item in items:
                if (
                    not isinstance(item, dict)
                    or not isinstance(item.get("id"), str)
                    or not 1 <= len(item["id"]) <= 512
                ):
                    raise HTTPException(422, "Graph event identity is invalid")
                if item["id"] in seen_ids:
                    raise HTTPException(
                        409, "Graph returned duplicate changes; retry synchronization"
                    )
                seen_ids.add(item["id"])
                records.append(item)
            next_link, delta_link = page.get("@odata.nextLink"), page.get("@odata.deltaLink")
            if bool(next_link) == bool(delta_link):
                raise HTTPException(502, "Graph pagination is incomplete")
            if delta_link:
                delta = safe_link(delta_link)
                break
            link = safe_link(next_link)
        if not delta:
            raise HTTPException(413, "Graph synchronization needs too many pages")
    normalized = []
    for item in records:
        uid_hash = hashlib.sha256(("graph:" + item["id"]).encode()).hexdigest()
        event_id = str(uuid5(UUID(ident), uid_hash + ":single"))
        if "@removed" in item and (
            not isinstance(item["@removed"], dict)
            or item["@removed"].get("reason") not in ("deleted", "changed")
        ):
            raise HTTPException(422, "Graph deletion marker is invalid")
        if "@removed" in item or item.get("isCancelled") is True or item.get("showAs") == "free":
            normalized.append({"id": event_id, "removed": True})
            continue
        left, right = graph_time(item.get("start")), graph_time(item.get("end"))
        if not 0 < right - left <= 7 * 86400:
            raise HTTPException(422, "Graph event duration is invalid")
        if right <= start.timestamp() or left >= end.timestamp():
            normalized.append({"id": event_id, "removed": True})
            continue
        if item.get("subject") is not None and not isinstance(item["subject"], str):
            raise HTTPException(422, "Graph event title is invalid")
        title = (
            re.sub(r"[\x00-\x1f\x7f]", " ", str(item.get("subject") or "Busy")).strip()[:200]
            or "Busy"
        )
        value = {"id": event_id, "start_at": left, "end_at": right, "title": title}
        value["fingerprint"] = hashlib.sha256(
            json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        ).hexdigest()
        normalized.append(value)
    next_state = {
        "account_hash": account_hash,
        "delta_link": delta,
        "start_at": start.timestamp(),
        "end_at": end.timestamp(),
        "synced_at": time.time(),
    }
    return await run(
        save_preview,
        user,
        ident,
        info["version"],
        normalized,
        next_state,
        watch_version,
        binding,
        extra_guard,
        reset_cursor,
    )


def save_preview(
    user,
    ident,
    base,
    normalized,
    state,
    watch_version=None,
    binding=None,
    extra_guard=None,
    reset_cursor=False,
):
    with db(write=True) as c:
        revision(c, user)
        from app.calendar_sources import require_binding

        require_binding(c, user, binding)
        if extra_guard is not None:
            extra_guard(c)
        current = source(c, user, ident)
        if watch_version is not None:
            from app.calendar_graph_watch import require_watch

            require_watch(c, user, ident, watch_version)
        if current["version"] != base:
            raise HTTPException(409, "Calendar changed while Graph was read")
        c.execute(
            "DELETE FROM calendar_imports WHERE user_id=? AND expires_at<?", (user, time.time())
        )
        if (
            c.execute(
                "SELECT count(*) AS n FROM calendar_imports WHERE user_id=? AND status='pending'",
                (user,),
            ).fetchone()["n"]
            >= 10
        ):
            raise HTTPException(429, "Too many pending calendar previews")
        old = {
            r["id"]: dict(r)
            for r in c.execute(
                "SELECT id,title,start_at,end_at,fingerprint FROM calendar_events WHERE user_id=? AND source_id=? LIMIT 5001",
                (user, ident),
            ).fetchall()
        }
        if len(old) > 5000:
            raise HTTPException(413, "Calendar contains too many events")
        events = [v for v in normalized if not v.get("removed")]
        removed = [v["id"] for v in normalized if v.get("removed") and v["id"] in old]
        if reset_cursor:
            returned = {value["id"] for value in events}
            covered = {
                ident
                for ident, value in old.items()
                if value["end_at"] > state["start_at"] and value["start_at"] < state["end_at"]
            }
            removed = sorted(covered - returned)
        added = sum(v["id"] not in old for v in events)
        updated = sum(
            v["id"] in old and old[v["id"]]["fingerprint"] != v["fingerprint"] for v in events
        )
        if len(old) + added - len(removed) > 5000:
            raise HTTPException(413, "Calendar event limit exceeded")

        def display(value):
            return {key: value[key] for key in ("id", "title", "start_at", "end_at")}

        additions = [display(value) for value in events if value["id"] not in old]
        updates = [
            {"before": display(old[value["id"]]), "after": display(value)}
            for value in events
            if value["id"] in old and old[value["id"]]["fingerprint"] != value["fingerprint"]
        ]
        removals = [display(old[ident]) for ident in removed]
        payload = {
            "events": events,
            "added": added,
            "updated": updated,
            "removed": len(removed),
            "added_events": additions,
            "updated_events": updates,
            "removed_events": removals,
            "graph": {"removed": removed, "state": state},
        }
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        digest, preview_id = hashlib.sha256(raw.encode()).hexdigest(), str(uuid4())
        c.execute(
            "INSERT INTO calendar_imports VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                preview_id,
                user,
                ident,
                base,
                state["start_at"],
                state["end_at"],
                "graph_delta",
                encrypt(raw),
                digest,
                time.time() + 900,
                "pending",
            ),
        )
        return {
            "id": preview_id,
            "calendar_id": ident,
            "base_version": base,
            "digest": digest,
            "mode": "graph_delta",
            "added": added,
            "updated": updated,
            "removed": len(removed),
            "events": events,
            "removed_ids": removed,
            "added_events": additions,
            "updated_events": updates,
            "removed_events": removals,
        }
