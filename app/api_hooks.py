import hashlib
import hmac
import json
import os
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from app import connectors
from app.blocking import run
from app.db import db
from app.models import Message
from app.service import (
    enqueue,
    ingest_message,
)

router = APIRouter()


async def object_payload(request):
    try:
        payload = await request.json()
    except (ValueError, UnicodeError):
        raise HTTPException(400, "Invalid webhook JSON") from None
    if not isinstance(payload, dict):
        raise HTTPException(400, "Webhook body must be an object")
    return payload


def _hook_source(source_id, platform):
    with db(read_only=True) as c:
        row = c.execute(
            "SELECT s.*,r.mode AS user_mode,k.ciphertext,o.enabled AS source_enabled "
            "FROM sources s "
            "LEFT JOIN runtime_preferences r ON r.user_id=s.user_id "
            "LEFT JOIN source_secrets k ON k.source_id=s.id AND k.user_id=s.user_id "
            "LEFT JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id "
            "WHERE s.id=? AND s.platform=?",
            (source_id, platform),
        ).fetchone()
    if not row:
        raise HTTPException(404, "Source not found")
    from app.runtime import deployment_mode
    from app.security import decrypt

    if (
        deployment_mode() == "local"
        or os.getenv("KNOWLY_OFFLINE") == "1"
        or row["user_mode"] == "local"
    ):
        raise HTTPException(403, {"code": "OFFLINE_MODE", "detail": "External network is disabled"})
    if not row["ciphertext"]:
        raise HTTPException(503, "Source credentials are not configured")
    source_dict = {key: row[key] for key in ("id", "user_id", "platform", "channels")}
    source_dict["enabled"] = (
        bool(row["source_enabled"]) if row["source_enabled"] is not None else True
    )
    return source_dict, json.loads(decrypt(row["ciphertext"]))


async def hook_source(source_id, platform):
    return await run(_hook_source, source_id, platform)


def _telegram_message(source, message, private, update_id):
    source_id = source["id"]
    if connectors.link_attempt(message.text):
        linked = private and connectors.bind_private(source, message)
        if linked:
            with db(write=True) as c:
                enqueue(
                    c,
                    source["user_id"],
                    "telegram_ui",
                    {
                        "source_id": source_id,
                        "channel_id": message.channel_id,
                        "action": "welcome",
                    },
                    "telegram-welcome:" + source_id + ":" + str(update_id),
                )
        # Authentication codes never enter stored messages or AI context.
        return {"status": "linked" if linked else "link_invalid"}
    with db() as c:
        opts = c.execute(
            "SELECT agent_channels FROM source_options WHERE source_id=?", (source_id,)
        ).fetchone()
    if opts and message.channel_id in json.loads(opts["agent_channels"]) and not private:
        return None
    # ingest_message rechecks the current source binding and enabled state in
    # its write transaction; the authentication snapshot is not authorization.
    return ingest_message(source_id, message, source["user_id"])


def _whatsapp_message(source, message):
    if connectors.link_attempt(message.text):
        linked = connectors.bind_private(source, message)
        return {"status": "linked" if linked else "link_invalid"}
    return ingest_message(source["id"], message, source["user_id"])


@router.post("/hooks/telegram/{source_id}")
async def telegram_hook(source_id: str, request: Request):
    started = time.perf_counter()
    source, creds = await hook_source(source_id, "telegram")
    timings = {"source_ms": (time.perf_counter() - started) * 1000}
    if not hmac.compare_digest(
        request.headers.get("x-telegram-bot-api-secret-token", ""), creds["webhook_secret"]
    ):
        raise HTTPException(401, "Invalid webhook secret")
    if not source.get("enabled", True):
        return {"ok": True, "results": [{"status": "discarded"}]}
    payload = await object_payload(request)
    from app.telegram_business_events import BUSINESS_KEYS

    ordinary = ("message", "edited_message", "channel_post", "edited_channel_post")
    callback = payload.get("callback_query")
    callback_message = callback.get("message") if isinstance(callback, dict) else None
    business_matches = BUSINESS_KEYS.intersection(payload)
    has_business_conn = (
        any(
            isinstance(payload.get(key), dict) and "business_connection_id" in payload[key]
            for key in ordinary
        )
        or (isinstance(callback, dict) and "business_connection_id" in callback)
        or (isinstance(callback_message, dict) and "business_connection_id" in callback_message)
    )
    if (
        (business_matches and (any(key in payload for key in ordinary) or callback))
        or len(business_matches) > 1
        or has_business_conn
    ):
        # Business identities and ordinary bot chats have different boundaries.
        # Until a durable, revocation-aware adapter exists, never ingest either
        # part of a mixed update into the ordinary bot's message pipeline.
        return {"ok": True, "results": [{"status": "business_not_supported"}]}
    if business_matches:
        from app.telegram_business_ingest import ingest_business_update

        result = await run(ingest_business_update, source, payload)
        return {"ok": True, "results": [result]}
    if "callback_query" in payload:
        from app.telegram_metrics import record
        from app.telegram_ui import parse_action, receive_callback

        result = await receive_callback(source, creds, payload["callback_query"], timings=timings)
        if result["status"] in ("updated", "unchanged", "sent"):
            action = parse_action(payload["callback_query"].get("data"))
            timings["total_ms"] = (time.perf_counter() - started) * 1000
            record(source["user_id"], action.partition(":")[0], timings)
        return {
            "ok": True,
            "results": [result],
        }
    raw_message = payload.get("message")
    if isinstance(raw_message, dict) and "voice" in raw_message:
        from app.chat_access_control import is_chat_explicitly_off
        from app.telegram_voice import accept, parse

        raw_chat_id = (raw_message.get("chat") or {}).get("id")
        if raw_chat_id is not None:
            with db(read_only=True) as c:
                if is_chat_explicitly_off(c, source["user_id"], "telegram", str(raw_chat_id)):
                    return {"ok": True, "results": [{"status": "ignored_off"}]}

        event = parse(payload)
        return {
            "ok": True,
            "results": [await run(accept, source, event) if event else {"status": "discarded"}],
        }
    results = []
    for message in connectors.telegram_messages(payload):
        raw = payload.get("message", {})
        private = (
            raw.get("chat", {}).get("type") == "private"
            and str(raw.get("from", {}).get("id")) == message.channel_id
        )
        result = await run(_telegram_message, source, message, private, payload.get("update_id"))
        if result is not None:
            results.append(result)
    return {"ok": True, "results": results}


@router.get("/hooks/whatsapp/{source_id}")
async def whatsapp_verify(source_id: str, request: Request):
    _, creds = await hook_source(source_id, "whatsapp")
    query = request.query_params
    if query.get("hub.mode") != "subscribe" or not hmac.compare_digest(
        query.get("hub.verify_token", ""), creds["verify_token"]
    ):
        raise HTTPException(401, "Invalid verification token")
    return Response(query.get("hub.challenge", ""), media_type="text/plain")


@router.post("/hooks/whatsapp/{source_id}")
async def whatsapp_hook(source_id: str, request: Request):
    source, creds = await hook_source(source_id, "whatsapp")
    raw = await request.body()
    connectors.verify_whatsapp(raw, request.headers.get("x-hub-signature-256"), creds)
    if not source.get("enabled", True):
        return {"ok": True, "results": [{"status": "discarded"}]}
    results = []
    payload = await object_payload(request)
    for message in connectors.whatsapp_messages(payload, creds):
        results.append(await run(_whatsapp_message, source, message))
    return {"ok": True, "results": results}


@router.post("/hooks/ms_teams/{source_id}")
async def teams_hook(source_id: str, request: Request):
    source, creds = await hook_source(source_id, "ms_teams")
    if request.query_params.get("validationToken"):
        return Response(request.query_params["validationToken"], media_type="text/plain")
    return await run(_teams_notifications, source, creds, await object_payload(request))


def _teams_notifications(source, creds, payload):
    notifications = payload.get("value", [])
    for notification in notifications:
        if not hmac.compare_digest(notification.get("clientState", ""), creds["client_state"]):
            raise HTTPException(401, "Invalid client state")
    if not source.get("enabled", True):
        return {"status": "discarded", "job_ids": []}
    source_id = source["id"]
    jobs = []
    for notification in notifications:
        team, channel, message = connectors.graph_resource(notification.get("resource", ""))
        if team + "/" + channel not in json.loads(source["channels"]):
            continue
        # Fetch asynchronously. Provider notification bodies never enter LLM context.
        with db(write=True) as c:
            key = (
                "teams:"
                + hashlib.sha256(json.dumps(notification, sort_keys=True).encode()).hexdigest()
            )
            jobs.append(
                enqueue(
                    c,
                    source["user_id"],
                    "teams_fetch",
                    {"source_id": source_id, "resource": notification["resource"]},
                    key,
                )
            )
    return {"status": "accepted", "job_ids": jobs}


@router.post("/hooks/teams-bot/{source_id}")
async def teams_bot_hook(source_id: str, request: Request):
    source, creds = await hook_source(source_id, "ms_teams")
    activity = await object_payload(request)
    await connectors.verify_bot_activity(request.headers.get("authorization", ""), activity, creds)
    if not source.get("enabled", True):
        return {"status": "discarded"}
    if (
        activity.get("type") != "message"
        or activity.get("conversation", {}).get("conversationType") != "personal"
    ):
        return {"status": "ignored"}
    message = Message(
        event_id=activity["id"],
        external_id=activity["id"],
        channel_id=activity["conversation"]["id"],
        text=activity.get("text", ""),
        occurred_at=activity["timestamp"],
    )
    return await run(_teams_bot_message, source, message, activity["serviceUrl"])


def _teams_bot_message(source, message, service_url):
    source_id = source["id"]
    linked = False
    if connectors.link_attempt(message.text):
        linked = connectors.bind_private(source, message)
        if not linked:
            return {"status": "link_invalid"}
    with db(write=True) as c:
        opts = c.execute(
            "SELECT agent_channels,enabled FROM source_options WHERE source_id=? AND user_id=?",
            (source_id, source["user_id"]),
        ).fetchone()
        if (
            not opts
            or not opts["enabled"]
            or message.channel_id not in json.loads(opts["agent_channels"])
        ):
            return {"status": "discarded"}
        c.execute(
            "INSERT INTO bot_routes VALUES(?,?,?,?) ON CONFLICT(source_id,channel_id) DO UPDATE SET service_url=excluded.service_url",
            (source_id, source["user_id"], message.channel_id, service_url),
        )
    return {"status": "linked"} if linked else ingest_message(source_id, message, source["user_id"])
