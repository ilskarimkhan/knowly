"""Durable jobs: run `python -m app.worker` separately from the API."""

import argparse
import asyncio
import json
import logging
import os
import signal
import time
from uuid import uuid4

from fastapi import HTTPException

from app.db import db
from app.outbound import OutboundDeferred, OutputDiscarded, output_guard
from app.queueing import FAST_JOBS, SERVICE_JOBS, is_capacity_error, sql_kinds
from app.worker_health import Monitor, activity, publish, report

LEASE_SECONDS = 420
HEARTBEAT_SECONDS = 30
_metrics = logging.getLogger("knowly.performance")
_REDACT_DRAFT_PAYLOAD = (
    "CASE WHEN kind='reply' AND (substr(dedupe_key,1,14)='agent-message:' "
    "OR substr(dedupe_key,1,10)='reply:web:' OR substr(dedupe_key,1,11)='reply:page:' "
    "OR substr(dedupe_key,1,13)='reply:source:') THEN '{}' ELSE payload END"
)
_REDACT_TERMINAL_PAYLOAD = (
    "CASE WHEN kind IN ('voice_transcribe','voice_reply') THEN '{}' ELSE "
    + _REDACT_DRAFT_PAYLOAD
    + " END"
)


def delivery_concurrency():
    try:
        value = int(os.getenv("KNOWLY_DELIVERY_CONCURRENCY", "2"))
    except ValueError:
        value = 0
    if not 1 <= value <= 4:
        raise ValueError("KNOWLY_DELIVERY_CONCURRENCY must be an integer in 1..4")
    return value


def reply_context(user, payload):
    from app.runtime import require_network
    from app.security import decrypt

    try:
        require_network(user)
    except HTTPException as error:
        if error.status_code == 403:
            return None
        raise
    with db(read_only=True) as c:
        from app.provenance import allowed
        from app.telegram_ui import legacy_draft_reply, study_resource_current

        if legacy_draft_reply(payload):
            return None
        if payload.get("ai_response") and "context_origins" not in payload:
            return None
        if not allowed(c, user, payload.get("context_origins", [])):
            return None
        if "source_chat_guard" in payload:
            from app.telegram_source_search import current as source_current

            try:
                if not source_current(
                    c,
                    user,
                    payload["source_id"],
                    payload["channel_id"],
                    payload["source_chat_guard"],
                ):
                    return None
            except HTTPException as error:
                if error.status_code in (403, 404, 409, 413, 422):
                    return None
                raise
        if "document_search" in payload and (
            payload["document_search"] is not True or "search_snapshot" not in payload
        ):
            return None
        if "search_snapshot" in payload:
            from app.search_snapshot import current as search_current

            if not search_current(c, user, payload["search_snapshot"]):
                return None
        if "web_search_guard" in payload:
            from app.web_search import check as check_web

            try:
                check_web(c, user, expected=payload["web_search_guard"])
            except HTTPException as error:
                if error.status_code in (403, 409):
                    return None
                raise
        if "page_read_guard" in payload:
            from app.page_reader import check_page

            try:
                check_page(c, user, expected=payload["page_read_guard"])
            except HTTPException as error:
                if error.status_code in (403, 409):
                    return None
                raise
        if "calendar_reminder" in payload:
            from app.calendar_reminders import decision as calendar_decision

            decision = calendar_decision(c, user, payload)
            if decision == "defer":
                raise OutboundDeferred(60)
            if decision != "allow":
                return None
        if "calendar_change" in payload:
            from app.calendar_reminders import change_allowed

            if not change_allowed(c, user, payload):
                return None
        if "learning_screen" in payload:
            from app.telegram_review import screen_allowed

            if not screen_allowed(c, user, payload["learning_screen"]):
                return None
        if "learning_reminder" in payload:
            from app.learning_reminders import allowed as learning_reminder_allowed

            if not learning_reminder_allowed(c, user, payload):
                return None
        if "calendar_screen" in payload:
            from app.calendar_sources import screen_allowed

            if not screen_allowed(c, user, payload["calendar_screen"]):
                return None
        if "study_resource" in payload and not study_resource_current(
            c, user, payload["study_resource"]
        ):
            return None
        row = c.execute(
            "SELECT s.*,o.enabled,o.agent_channels,k.ciphertext,r.mode AS user_mode,e.user_id AS erasing FROM sources s JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id LEFT JOIN source_secrets k ON k.source_id=s.id AND k.user_id=s.user_id LEFT JOIN runtime_preferences r ON r.user_id=s.user_id LEFT JOIN account_erasure e ON e.user_id=s.user_id WHERE s.id=? AND s.user_id=?",
            (payload["source_id"], user),
        ).fetchone()
    if (
        not row
        or not row["enabled"]
        or row["erasing"]
        or row["user_mode"] == "local"
        or payload["channel_id"] not in json.loads(row["channels"])
        or payload["channel_id"] not in json.loads(row["agent_channels"])
    ):
        return None
    if not row["ciphertext"]:
        raise HTTPException(503, "Source credentials are not configured")
    return {key: row[key] for key in ("id", "user_id", "platform", "channels")}, json.loads(
        decrypt(row["ciphertext"])
    )


def renewal_context(user, payload):
    from app.runtime import require_network
    from app.security import decrypt

    try:
        require_network(user)
    except HTTPException as error:
        if error.status_code == 403:
            return None
        raise
    with db(read_only=True) as c:
        row = c.execute(
            "SELECT k.ciphertext FROM subscriptions t JOIN sources s ON s.id=t.source_id AND s.user_id=t.user_id JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id JOIN source_secrets k ON k.source_id=s.id AND k.user_id=s.user_id LEFT JOIN runtime_preferences r ON r.user_id=s.user_id LEFT JOIN account_erasure e ON e.user_id=s.user_id WHERE t.id=? AND t.source_id=? AND t.user_id=? AND s.platform='ms_teams' AND o.enabled=1 AND e.user_id IS NULL AND (r.mode IS NULL OR r.mode<>'local')",
            (payload["subscription_id"], payload["source_id"], user),
        ).fetchone()
    return json.loads(decrypt(row["ciphertext"])) if row else None


def claim(lane=None, exclude_users=()):
    now = time.time()
    with db(write=True) as c:
        fast, service = sql_kinds(FAST_JOBS), sql_kinds(SERVICE_JOBS)
        if lane not in (None, "fast", "work", "compute", "service"):
            raise ValueError("Unknown worker lane")
        lane_filter = {
            None: "",
            "fast": f" AND j.kind IN ({fast})",
            "work": f" AND j.kind NOT IN ({fast})",  # Legacy single-consumer API.
            "compute": f" AND j.kind NOT IN ({fast},{service})",
            "service": f" AND j.kind IN ({service})",
        }[lane]

        def cohort(alias):
            return f"CASE WHEN {alias}.kind IN ({fast}) THEN 0 WHEN {alias}.kind IN ({service}) THEN 1 ELSE 2 END"

        eligible = (
            "j.attempts<5 AND ((j.status='pending' AND j.available_at<=?) OR (j.status='running' AND j.lease_until<? AND j.kind<>'reply'))"
            + lane_filter
        )
        # Each account has independent delivery, service and compute leases.
        # Multiple worker processes cannot concurrently send its durable replies.
        eligible += (
            " AND NOT EXISTS(SELECT 1 FROM jobs busy WHERE busy.user_id=j.user_id AND busy.id<>j.id "
            "AND busy.status='running' AND busy.lease_until>? AND "
            + cohort("busy")
            + "="
            + cohort("j")
            + ")"
        )
        # Allow 50ms tolerance so microsecond monotonic increments on Windows (15.6ms clock)
        # remain immediately eligible for same-tick claims.
        claim_pending_at = now + 0.05
        arguments = (claim_pending_at, now, now)
        if exclude_users:
            eligible += " AND j.user_id NOT IN (" + ",".join("?" for _ in exclude_users) + ")"
            arguments += tuple(exclude_users)
        turn_lane = f"CASE WHEN j.kind IN ({fast}) THEN 'delivery' WHEN j.kind IN ({service}) THEN 'service' ELSE 'compute' END"
        priority = (
            cohort("j")
            + ",COALESCE((SELECT last_served FROM queue_turns q WHERE q.user_id=j.user_id AND q.lane="
            + turn_lane
            + "),0),"
            "CASE WHEN j.kind='reply' THEN 0 WHEN j.kind IN ('telegram_ui','telegram_edit') THEN 1 "
            "WHEN j.kind='telegram_typing' THEN 2 WHEN j.kind='erase_account' THEN 0 "
            "WHEN j.kind='delete_original' THEN 1 WHEN j.kind='renew' THEN 2 WHEN j.kind='replan' THEN 3 "
            "WHEN j.kind IN ('chat','attachment','voice_transcribe','document_next','extract') THEN 0 WHEN j.kind='study' THEN 1 ELSE 2 END,j.available_at,j.id"
        )
        token = str(uuid4())
        if c.postgres:
            row = c.execute(
                "WITH expired AS (UPDATE jobs SET status=CASE WHEN kind='reply' THEN 'delivery_unknown' ELSE 'failed' END,error='LeaseExpired',payload="
                + _REDACT_TERMINAL_PAYLOAD
                + " WHERE status='running' AND lease_until<? AND (attempts>=5 OR kind='reply') RETURNING user_id,kind), erasures AS (UPDATE account_erasure SET status='failed' WHERE status<>'completed' AND user_id IN (SELECT user_id FROM expired WHERE kind='erase_account')), picked AS (SELECT j.id FROM jobs j WHERE "
                + eligible
                + " ORDER BY "
                + priority
                + " LIMIT 1 FOR UPDATE SKIP LOCKED) UPDATE jobs SET status='running',attempts=jobs.attempts+1,lease_until=?,lease_token=? FROM picked WHERE jobs.id=picked.id RETURNING jobs.*",
                (now, *arguments, now + LEASE_SECONDS, token),
            ).fetchone()
            if not row:
                return None
            job = dict(row)
            group = (
                "delivery"
                if job["kind"] in FAST_JOBS
                else "service"
                if job["kind"] in SERVICE_JOBS
                else "compute"
            )
            # Non-blocking account/cohort lock closes the simultaneous-claim race.
            locked = c.execute(
                "SELECT pg_try_advisory_xact_lock(hashtextextended(?,0)) AS acquired",
                ("knowly." + group + ":" + job["user_id"],),
            ).fetchone()["acquired"]
            kinds = (
                f"kind IN ({fast})"
                if group == "delivery"
                else f"kind IN ({service})"
                if group == "service"
                else f"kind NOT IN ({fast},{service})"
            )
            busy = (
                locked
                and c.execute(
                    "SELECT 1 FROM jobs WHERE user_id=? AND id<>? AND "
                    + kinds
                    + " AND status='running' AND lease_until>? LIMIT 1",
                    (job["user_id"], job["id"], now),
                ).fetchone()
            )
            if not locked or busy:
                c.execute(
                    "UPDATE jobs SET status='pending',attempts=attempts-1,lease_until=NULL,lease_token=NULL WHERE id=? AND lease_token=?",
                    (job["id"], token),
                )
                return None
            record_turn(c, job)
            return job
        c.execute(
            "UPDATE jobs SET status=CASE WHEN kind='reply' THEN 'delivery_unknown' ELSE 'failed' END,error='LeaseExpired',payload="
            + _REDACT_TERMINAL_PAYLOAD
            + " WHERE status='running' AND lease_until<? AND (attempts>=5 OR kind='reply')",
            (now,),
        )
        c.execute(
            "UPDATE account_erasure SET status='failed' WHERE status<>'completed' AND EXISTS(SELECT 1 FROM jobs j WHERE j.user_id=account_erasure.user_id AND j.kind='erase_account' AND j.status='failed' AND j.error='LeaseExpired')"
        )
        row = c.execute(
            "SELECT j.* FROM jobs j WHERE " + eligible + " ORDER BY " + priority + " LIMIT 1",
            arguments,
        ).fetchone()
        if not row:
            return None
        c.execute(
            "UPDATE jobs SET status='running',attempts=attempts+1,lease_until=?,lease_token=? WHERE id=?",
            (now + LEASE_SECONDS, token, row["id"]),
        )
        result = dict(row)
        result["lease_token"] = token
        result["attempts"] += 1
        result["lease_until"] = now + LEASE_SECONDS
        record_turn(c, result)
        return result


def record_turn(c, job):
    lane = (
        "delivery"
        if job["kind"] in FAST_JOBS
        else "service"
        if job["kind"] in SERVICE_JOBS
        else "compute"
    )
    c.execute(
        "INSERT INTO queue_turns(user_id,lane,last_served) SELECT ?,?,COALESCE(MAX(last_served),0)+1 "
        "FROM queue_turns WHERE lane=? ON CONFLICT(user_id,lane) DO UPDATE SET last_served=excluded.last_served",
        (job["user_id"], lane, lane),
    )


class LeaseLost(RuntimeError):
    """The job was cancelled, reclaimed, or could not safely renew its lease."""


def owns_lease(c, job, *, lock=False):
    """Fence stale workers, including before another worker has reclaimed the row."""
    return bool(
        c.execute(
            "SELECT 1 FROM jobs WHERE id=? AND user_id=? AND lease_token=? "
            "AND status='running' AND lease_until>?"
            + (" FOR UPDATE" if lock and c.postgres else ""),
            (job["id"], job["user_id"], job["lease_token"], time.time()),
        ).fetchone()
    )


def can_send_for_job(job):
    with db(read_only=True) as c:
        return owns_lease(c, job)


def renew_lease(job):
    now = time.time()
    with db(write=True) as c:
        return (
            c.execute(
                "UPDATE jobs SET lease_until=? WHERE id=? AND user_id=? AND lease_token=? AND status='running' AND lease_until>?",
                (now + LEASE_SECONDS, job["id"], job["user_id"], job["lease_token"], now),
            ).rowcount
            == 1
        )


async def dispatch_with_lease(job):
    async def heartbeat():
        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            if not await asyncio.to_thread(renew_lease, job):
                raise LeaseLost("Job lease no longer owned")
            activity("lease")

    with output_guard(lambda: can_send_for_job(job)):
        work = asyncio.create_task(dispatch(job))
        guard = asyncio.create_task(heartbeat())
        try:
            done, _ = await asyncio.wait((work, guard), return_when=asyncio.FIRST_COMPLETED)
            if guard in done:
                try:
                    await guard
                except Exception as error:
                    raise LeaseLost("Job lease renewal failed") from error
            return await work
        finally:
            work.cancel()
            guard.cancel()
            await asyncio.gather(work, guard, return_exceptions=True)


def rebuild_plan(user, payload):
    from datetime import date

    from app.db import revision
    from app.service import preview
    from app.watch import historical_plan

    with db(write=True) as c:
        current = revision(c, user)
        old = c.execute(
            "SELECT * FROM plans WHERE id=? AND user_id=?", (payload["plan_id"], user)
        ).fetchone()
        if old and historical_plan(c, user, old):
            return {"status": "historical"}
        if not old or (
            old["base_revision"] == current
            and json.loads(old["content"]).get("engine_version") == 2
        ):
            return {"status": "unchanged"}
        result = preview(c, user, date.fromisoformat(old["plan_date"]))
        result.update(persisted=True, version=old["version"] + 1, id=old["id"])
        c.execute(
            "UPDATE plans SET content=?,version=?,base_revision=? WHERE id=? AND user_id=?",
            (json.dumps(result), old["version"] + 1, current, old["id"], user),
        )
    return {"status": "rebuilt", "version": result["version"]}


async def document_reply(user, payload, request_id, key):
    from app.db import revision
    from app.provenance import require
    from app.service import enqueue
    from app.telegram_documents import context, run

    result = await run(
        user, payload["source_id"], payload["channel_id"], payload["document_id"], request_id
    )
    with db(write=True) as c:
        revision(c, user)
        context(c, user, payload["source_id"], payload["channel_id"], payload["document_id"])
        require(c, user, result["context_origins"])
        enqueue(
            c,
            user,
            "reply",
            {
                "source_id": payload["source_id"],
                "channel_id": payload["channel_id"],
                "text": result["text"],
                "reply_markup": result["reply_markup"],
                "context_origins": result["context_origins"],
                "ai_response": True,
            },
            key,
        )
    return {"status": "reply_queued"}


async def dispatch(job):
    from app.agent import apply_proposal, chat
    from app.connectors import fetch_teams_message, send_reply
    from app.models import Chat
    from app.service import enqueue, extract_message, study_pack

    payload = json.loads(job["payload"])
    user = job["user_id"]
    if job["kind"] == "document_next":
        if (
            not isinstance(payload.get("requested_at"), (int, float))
            or not 0 <= time.time() - payload["requested_at"] < 600
        ):
            raise HTTPException(409, "Document continuation request expired")
        return await document_reply(
            user, payload, "document-next:" + job["id"], "reply:document:" + job["id"]
        )
    if job["kind"] == "erase_account":
        from app.privacy import erase_account

        return await erase_account(user)
    if job["kind"] == "telegram_typing":
        from app.telegram_activity import send_typing

        return await send_typing(user, payload["source_id"], payload["channel_id"])
    if job["kind"] == "telegram_ui":
        from app.telegram_ui import process

        return await asyncio.to_thread(process, user, payload, job["id"])
    if job["kind"] == "telegram_edit":
        from app.connectors import clear_telegram_buttons

        context = await asyncio.to_thread(reply_context, user, payload)
        if not context:
            return {"status": "discarded"}
        source, credentials = context
        with output_guard(lambda: reply_context(user, payload) == context):
            return await clear_telegram_buttons(
                source, credentials, payload["channel_id"], payload["message_id"]
            )
    if job["kind"] == "delete_original":
        from app.documents import delete_original

        await delete_original(
            user, payload["document_id"], payload["kind"], generation=payload.get("generation")
        )
        return {"status": "deleted"}
    if job["kind"] == "calendar_graph_poll":
        from app.calendar_graph_watch import execute

        return await execute(user, payload)
    if job["kind"] == "replan":
        return await asyncio.to_thread(rebuild_plan, user, payload)
    if job["kind"] == "renew":
        from datetime import datetime

        from app.connectors import renew_teams

        credentials = await asyncio.to_thread(renewal_context, user, payload)
        if not credentials:
            return {"status": "discarded"}
        result = await renew_teams(credentials, payload["subscription_id"])

        def save_renewal():
            with db(write=True) as c:
                return (
                    c.execute(
                        "UPDATE subscriptions SET expires_at=? WHERE id=? AND user_id=? AND EXISTS(SELECT 1 FROM source_options o WHERE o.source_id=subscriptions.source_id AND o.user_id=subscriptions.user_id AND o.enabled=1) AND NOT EXISTS(SELECT 1 FROM account_erasure e WHERE e.user_id=subscriptions.user_id)",
                        (
                            datetime.fromisoformat(
                                result["expirationDateTime"].replace("Z", "+00:00")
                            ).timestamp(),
                            payload["subscription_id"],
                            user,
                        ),
                    ).rowcount
                    == 1
                )

        return {"status": "renewed" if await asyncio.to_thread(save_renewal) else "discarded"}
    if job["kind"] == "embed":
        from app.knowledge import index

        return await index(user, payload["document_id"], after=payload.get("after", ""))
    if job["kind"] == "embed_chunk":
        from app.knowledge import index_chunk

        return await index_chunk(user, payload["chunk_id"])
    if job["kind"] == "voice_transcribe":
        from app.telegram_voice import process

        return await process(user, payload, job)
    if job["kind"] == "voice_reply":
        from app.telegram_voice_reply import process

        return await process(user, payload, job)
    if job["kind"] == "attachment":
        from app.service import process_attachment

        return await process_attachment(user, payload)
    if job["kind"] == "extract":
        return await extract_message(user, payload["message_id"])
    if job["kind"] == "study":
        if payload.get("source_id"):
            from app.telegram_study import run

            return await run(user, payload, job["id"])
        return await study_pack(
            user,
            payload["task_id"],
            payload["provider"],
            expected_resource=payload.get("expected_resource"),
            regeneration_id=payload.get("regeneration_id"),
        )
    if job["kind"] == "teams_fetch":
        return await fetch_teams_message(user, payload)
    if job["kind"] in ("chat", "telegram_card"):
        with db() as c:
            m = c.execute(
                "SELECT m.*,d.channel_id,d.external_id,s.platform,s.channels,o.enabled,o.agent_channels FROM messages m JOIN message_details d ON d.message_id=m.id AND d.user_id=m.user_id JOIN sources s ON s.id=m.source_id AND s.user_id=m.user_id JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id WHERE m.user_id=? AND m.id=?",
                (user, payload["message_id"]),
            ).fetchone()
            if not m:
                return {"status": "discarded"}
            source = {
                "id": m["source_id"],
                "user_id": user,
                "platform": m["platform"],
                "channels": m["channels"],
            }
            opts = m
            if (
                not opts
                or not opts["enabled"]
                or m["channel_id"] not in json.loads(opts["agent_channels"])
                or m["channel_id"] not in json.loads(source["channels"])
            ):
                return {"status": "discarded"}

        premsg_id = None
        if source["platform"] == "telegram" and "external_id" in m.keys() and m["external_id"]:
            from app.connectors import (
                send_telegram_chat_action,
                send_telegram_premessage,
                send_telegram_reaction,
                source_credentials,
            )

            try:
                creds = source_credentials(user, source["id"])
                txt = m["text"].lower()
                emoji = "💡"
                act = "typing"
                pre_text = "Секунду, думаю над ответом... 💡"
                if any(
                    w in txt
                    for w in (
                        "найди фото",
                        "поищи фото",
                        "скачай фото",
                        "фото из интернета",
                        "найди картинку",
                        "реальное фото",
                    )
                ):
                    emoji = "🔍"
                    act = "upload_photo"
                    pre_text = (
                        "Секунду, ищу реальное фото в энциклопедиях и проверенных источниках... 🔍"
                    )
                elif any(w in txt for w in ("скриншот", "зайди на сайт", "открой сайт")):
                    emoji = "🌐"
                    act = "upload_photo"
                    pre_text = "Секунду, открываю страницу и делаю снимок экрана... 🌐"
                elif any(
                    w in txt for w in ("прочитай статью", "прочитай страницу", "разбери статью")
                ):
                    emoji = "📖"
                    act = "typing"
                    pre_text = "Секунду, читаю и анализирую материал статьи... 📖"
                elif any(
                    w in txt
                    for w in (
                        "добавь",
                        "дорисуй",
                        "поменяй",
                        "измени",
                        "перекрась",
                        "убери",
                    )
                ):
                    emoji = "📐"
                    act = "upload_photo"
                    pre_text = "Секунду, вношу изменения в схему и пересчитываю параметры... 📐"
                elif any(
                    w in txt
                    for w in (
                        "2д",
                        "2d",
                        "схем",
                        "вектор",
                        "чертеж",
                        "чертёж",
                        "график",
                        "диаграмм",
                        "координат",
                    )
                ):
                    emoji = "📐"
                    act = "upload_photo"
                    pre_text = "Секунду, строю научную 2D-схему и рассчитываю векторы... 📐"
                elif any(
                    w in txt
                    for w in (
                        "фото",
                        "картинк",
                        "инфографик",
                        "нарисуй",
                        "рисунок",
                        "изображени",
                    )
                ):
                    emoji = "🎨"
                    act = "upload_photo"
                    pre_text = "Секунду, подбираю наглядный пример и иллюстрирую... 🎨"
                elif any(
                    w in txt for w in ("конспект", "шпаргалк", "памятк", "выжимк", "pdf", "пдф")
                ):
                    emoji = "✍️"
                    act = "upload_document"
                    pre_text = "Принял! Составляю подробный конспект и верстаю PDF, секунду... ✍️"
                elif any(w in txt for w in ("аудио", "озвуч", "голос", "мп3", "mp3")):
                    emoji = "🎧"
                    act = "record_voice"
                    pre_text = "Записываю аудио-урок, секунду... 🎧"
                elif any(w in txt for w in ("сделал", "выполнил", "закончил", "решил")):
                    emoji = "🔥"
                    act = "typing"
                    pre_text = "Секунду, отмечаю выполнение... 🔥"
                elif any(w in txt for w in ("запланируй", "напомни", "поставь", "добавь")):
                    emoji = "⚡"
                    act = "typing"
                    pre_text = "Секунду, фиксирую задачу в расписании... ⚡"

                asyncio.create_task(
                    send_telegram_reaction(
                        source, creds, m["channel_id"], m["external_id"], emoji=emoji
                    )
                )
                asyncio.create_task(
                    send_telegram_chat_action(source, creds, m["channel_id"], action=act)
                )
                if not m["text"].lstrip().startswith("/"):
                    premsg_id = await send_telegram_premessage(
                        source, creds, m["channel_id"], pre_text
                    )
            except Exception:
                pass

        # Explicit confirmation command, processed only in a bound private agent chat.
        if (
            source["platform"] == "telegram"
            and not payload.get("document_id")
            and not payload.get("voice_input")
        ):
            from app.telegram_source_search import enqueue_result
            from app.telegram_source_search import intent as source_search_intent

            if source_search_intent(m["text"]) is not None:
                return await asyncio.to_thread(
                    enqueue_result, user, source["id"], m["channel_id"], m["id"], job
                )
            from app.telegram_ui import command_action, process

            action = command_action(m["text"])
            if action:
                return await asyncio.to_thread(
                    process,
                    user,
                    {"source_id": source["id"], "channel_id": m["channel_id"], "action": action},
                    job["id"],
                )
            if m["text"].startswith("/card "):
                from app.learning import create_from_telegram
                from app.telegram_ui import button, inline

                try:
                    value = await asyncio.to_thread(
                        create_from_telegram,
                        user,
                        (source["id"], m["channel_id"]),
                        m["id"],
                        m["text"][6:],
                    )
                    reply = (
                        "Команда уже обработана."
                        if value["replayed"]
                        else "✅ Карточка сохранена. Можно начать повторение."
                    )
                except HTTPException as error:
                    if error.status_code == 403:
                        return {"status": "discarded"}
                    reply = "Не удалось сохранить карточку. Формат: /card Предмет | Тема | Вопрос | Ответ"
                with db(write=True) as c:
                    from app.telegram_navigation import access

                    if not access(c, user, source["id"], m["channel_id"]):
                        return {"status": "discarded"}
                    enqueue(
                        c,
                        user,
                        "reply",
                        {
                            "source_id": source["id"],
                            "channel_id": m["channel_id"],
                            "text": reply,
                            "reply_markup": inline([button("📖 Повторение", "review")]),
                        },
                        "reply:" + m["id"],
                    )
                return {"status": "reply_queued"}
            if job["kind"] == "telegram_card":
                return {"status": "discarded"}
            if m["text"].strip() == "/cancel" or m["text"].startswith("/cancel "):
                from app.agent_message_tools import cancel, latest_active

                ident = m["text"][7:].strip()
                binding = (source["id"], m["channel_id"])
                if not ident:
                    with db(read_only=True) as c:
                        ident = latest_active(c, user, source["id"])
                if ident:
                    try:
                        await asyncio.to_thread(cancel, user, ident, binding=binding)
                        reply = "Черновик отменён."
                    except HTTPException as error:
                        reply = "Не удалось отменить черновик: " + str(error.detail)
                else:
                    reply = "Нет активного черновика для отмены."
                with db(write=True) as c:
                    enqueue(
                        c,
                        user,
                        "reply",
                        {
                            "source_id": source["id"],
                            "channel_id": m["channel_id"],
                            "text": reply,
                        },
                        "reply:" + m["id"],
                    )
                return {"status": "reply_queued"}
            if m["text"].startswith(("/draft ", "/draftreply ")):
                from app.agent_message_tools import create
                from app.api_core import MessageDraft
                from app.provenance import origins_for
                from app.telegram_ui import button, inline

                use_reply = m["text"].startswith("/draftreply ")
                parts = m["text"][12:].split() if use_reply else m["text"][7:].split(maxsplit=1)
                with db(read_only=True) as c:
                    message_origins = origins_for(c, user, "message", m["id"])
                try:
                    conversation_request_id = None
                    if use_reply:
                        if len(parts) != 1:
                            raise HTTPException(422, "Invalid draft")
                        with db(read_only=True) as c:
                            last = c.execute(
                                "SELECT c.request_id,c.response FROM conversation_turns t JOIN conversations c ON c.id=t.conversation_id AND c.user_id=t.user_id WHERE t.user_id=? ORDER BY t.turn_number DESC LIMIT 1",
                                (user,),
                            ).fetchone()
                        if not last:
                            raise HTTPException(404, "No agent reply")
                        conversation_request_id = last["request_id"]
                        from app.agent import decode_response

                        parts.append(decode_response(last["response"])["reply"])
                    if len(parts) != 2 or len(parts[1]) > 2500:
                        raise HTTPException(422, "Invalid draft")
                    draft = await asyncio.to_thread(
                        create,
                        user,
                        MessageDraft(
                            request_id="telegram:" + m["id"],
                            source_id=source["id"],
                            channel_id=parts[0],
                            text=parts[1],
                            conversation_request_id=conversation_request_id,
                        ),
                        binding=(source["id"], m["channel_id"]),
                        message_id=m["id"],
                    )
                    reply = f"Проверьте сообщение перед отправкой.\nПолучатель: {draft['content']['channel_id']}\n\n{draft['content']['text']}"
                    message_origins = draft["context_origins"]
                    markup = inline(
                        [
                            button("✅ Отправить", "md:" + draft["id"]),
                            button("✖️ Отменить", "mx:" + draft["id"]),
                        ]
                    )
                except (HTTPException, ValueError):
                    reply = "Не удалось подготовить черновик. Используйте /draft ID_чата текст или /draftreply ID_чата; чат должен быть разрешён, ответ — доступен и не длиннее 2500 символов."
                    markup = None
                with db(write=True) as c:
                    enqueue(
                        c,
                        user,
                        "reply",
                        {
                            "source_id": source["id"],
                            "channel_id": m["channel_id"],
                            "text": reply,
                            "ai_response": True,
                            "context_origins": message_origins,
                            **({"reply_markup": markup} if markup else {}),
                        },
                        "reply:" + m["id"],
                    )
                return {"status": "reply_queued"}
        markup = None
        if (
            source["platform"] == "telegram"
            and not payload.get("document_id")
            and not m["text"].lstrip().startswith("/")
        ):
            from app.telegram_voice_reply import requested, wants

            with db(read_only=True) as c_vr:
                vr_row = c_vr.execute(
                    "SELECT mode FROM telegram_voice_reply_settings WHERE user_id=? AND source_id=?",
                    (user, source["id"]),
                ).fetchone()
            is_voice_chat_request = vr_row and wants(
                vr_row["mode"], payload.get("voice_input") is True, requested(m["text"])
            )

            if not is_voice_chat_request:
                from app.brain_orchestrator import orchestrate_telegram_turn
                from app.chat_actions import execute_chat_action, parse_task_intent
                from app.reflex_gate import extract_deterministic_intent
                from app.runtime import mode
                from app.session_context import get_active_visual
                from app.telegram_ui import user_zone

                active_vis = get_active_visual(user)
                active_vis_dict = (
                    {"entity": active_vis.entity, "topic": active_vis.topic} if active_vis else None
                )
                det_intent = extract_deterministic_intent(m["text"], active_visual=active_vis_dict)
                structured_data = None
                intent = (
                    None
                    if det_intent.requires_agentic_loop
                    else parse_task_intent(m["text"], user_id=user)
                )
                if intent and intent.get("action") == "notes":
                    from app.study_notes import CURATED_NOTES, generate_deep_study_notes

                    topic_low = intent["topic"].lower()
                    is_curated = any(kw in topic_low for kw in CURATED_NOTES)
                    if not is_curated:
                        structured_data = await generate_deep_study_notes(
                            intent["topic"], subject=intent.get("subject", "Общее")
                        )

                precomputed_brain_action = None
                if det_intent.requires_agentic_loop or not intent:
                    from app.blocking import run as _blocking_run

                    user_mode = await _blocking_run(mode, user)
                    precomputed_brain_action = await orchestrate_telegram_turn(
                        user_id=user,
                        text=m["text"],
                        message_id=m["id"],
                        allow_cloud=(user_mode != "local" and not payload.get("voice_input")),
                    )

                with db(write=True) as c:
                    zone = user_zone(user, c)
                    action_result = precomputed_brain_action or execute_chat_action(
                        c,
                        user,
                        m["text"],
                        timezone_name=zone,
                        message_id=m["id"],
                        structured_data=structured_data,
                    )
                    if action_result:
                        if precomputed_brain_action is None:
                            try:
                                from app.session_context import (
                                    record_conversation_turn,
                                    use_session_db,
                                )

                                with use_session_db(c):
                                    record_conversation_turn(user, "user", m["text"])
                                    record_conversation_turn(
                                        user,
                                        "assistant",
                                        str(action_result.get("text") or "")[:900],
                                    )
                            except Exception:
                                pass
                        from app.telegram_format import format_reply

                        formatted_text, entities = format_reply(action_result["text"])
                        enqueue(
                            c,
                            user,
                            "reply",
                            {
                                "source_id": source["id"],
                                "channel_id": m["channel_id"],
                                "text": formatted_text,
                                "entities": entities,
                                "ai_response": True,
                                "context_origins": [],
                                **({"premsg_id": premsg_id} if premsg_id else {}),
                                **(
                                    {"reply_markup": action_result["reply_markup"]}
                                    if action_result.get("reply_markup")
                                    else {}
                                ),
                                **(
                                    {"study_note_doc_id": action_result["document_id"]}
                                    if action_result.get("document_id")
                                    else {}
                                ),
                                **(
                                    {"document_export": action_result["document_export"]}
                                    if action_result.get("document_export")
                                    else {}
                                ),
                                **(
                                    {"photo_export": action_result["photo_export"]}
                                    if action_result.get("photo_export")
                                    else {}
                                ),
                                **(
                                    {"audio_export": action_result["audio_export"]}
                                    if action_result.get("audio_export")
                                    else {}
                                ),
                                **(
                                    {"raw_file_export": action_result["raw_file_export"]}
                                    if action_result.get("raw_file_export")
                                    else {}
                                ),
                            },
                            "reply:" + m["id"],
                        )
                        return {"status": "reply_queued"}

        if payload.get("document_id") and source["platform"] == "telegram":
            with db() as c:
                previous = c.execute(
                    "SELECT response FROM conversations WHERE user_id=? AND request_id=?",
                    (user, "message:" + m["id"]),
                ).fetchone()
            if not previous or json.loads(previous["response"]).get("continuation_request"):
                return await document_reply(
                    user,
                    {
                        "source_id": source["id"],
                        "channel_id": m["channel_id"],
                        "document_id": payload["document_id"],
                    },
                    "message:" + m["id"],
                    "reply:" + m["id"],
                )
        entities = []
        search_documents = False
        document_query = None
        if (
            m["text"].startswith("/apply ")
            and not payload.get("document_id")
            and not payload.get("voice_input")
        ):
            r = await asyncio.to_thread(apply_proposal, user, m["text"][7:].strip())
            reply = "Изменения применены."
        else:
            from app.page_reader import intent as page_intent
            from app.web_search import intent as web_intent

            page = (
                page_intent(m["text"])
                if source["platform"] == "telegram"
                and not payload.get("document_id")
                and not payload.get("voice_input")
                else None
            )
            web = (
                web_intent(m["text"])
                if source["platform"] in ("telegram", "whatsapp", "ms_teams")
                and not payload.get("document_id")
                and (not payload.get("voice_input") or not m["text"].lstrip().startswith("/"))
                else None
            )
            if not payload.get("document_id"):
                if payload.get("voice_input") and source["platform"] == "telegram":
                    from app.telegram_voice import document_search_query

                    document_query = document_search_query(m["text"])
                elif not payload.get("voice_input") and m["text"].startswith("/find "):
                    document_query = m["text"][6:8000]
            search_documents = document_query is not None
            if page:
                from pydantic import ValidationError

                from app.page_reader import PageRequest, display, perform
                from app.provenance import origins_for

                try:
                    request = PageRequest(url=page)
                    found = await perform(
                        user, request, binding=(source["id"], m["channel_id"]), message_id=m["id"]
                    )
                    r = {
                        "reply": display(found),
                        "actions": [],
                        "proposal_id": None,
                        "context_origins": found["context_origins"],
                        "page_read_guard": found["guard"],
                    }
                except (HTTPException, ValidationError) as error:
                    code = (
                        error.detail.get("code")
                        if isinstance(error, HTTPException) and isinstance(error.detail, dict)
                        else None
                    )
                    messages = {
                        "PAGE_CONSENT_REQUIRED": "Разрешите чтение страниц на час в настройках Mini App и повторите запрос.",
                        "PAGE_URL_INVALID": "Отправьте публичную HTTPS-ссылку без параметров, паролей и якоря.",
                        "PAGE_ADDRESS_FORBIDDEN": "Адрес страницы недоступен для безопасного чтения.",
                        "PAGE_ROBOTS_BLOCKED": "Сайт запретил автоматическое чтение этой страницы.",
                        "PAGE_ROBOTS_UNAVAILABLE": "Не удалось проверить правила сайта; страница не открыта.",
                        "PAGE_SITE_RESTRICTED": "Настройки сайта ограничивают обработку этой страницы.",
                        "PAGE_TOO_LARGE": "Страница слишком большая. Попробуйте более короткий материал.",
                        "PAGE_TYPE_UNSUPPORTED": "Поддерживаются только обычные текстовые и HTML-страницы.",
                        "PAGE_ENCODING_UNSUPPORTED": "Не удалось прочитать кодировку страницы.",
                        "PAGE_NO_TEXT": "На странице не найден доступный текст.",
                        "PAGE_FORMAT_INVALID": "Не удалось прочитать формат страницы.",
                        "PAGE_DNS_UNAVAILABLE": "Не удалось найти сайт. Попробуйте позже.",
                        "PAGE_NETWORK_UNAVAILABLE": "Не удалось связаться с сайтом. Попробуйте позже.",
                        "PAGE_BUSY": "Сейчас читается много страниц. Попробуйте немного позже.",
                        "PAGE_HTTP_UNAVAILABLE": "Сайт недоступен или перенаправляет на другой адрес.",
                    }
                    if code not in messages and not isinstance(error, ValidationError):
                        raise
                    with db(read_only=True) as c:
                        origins = origins_for(c, user, "message", m["id"])
                    r = {
                        "reply": messages.get(
                            code, "Отправьте одну публичную HTTPS-ссылку без параметров."
                        ),
                        "actions": [],
                        "proposal_id": None,
                        "context_origins": origins,
                    }
            elif web:
                from pydantic import ValidationError

                from app.provenance import origins_for
                from app.web_search import SearchRequest, display, perform

                try:
                    request = SearchRequest(query=web[1], scope=web[0])
                    found = await perform(
                        user, request, binding=(source["id"], m["channel_id"]), message_id=m["id"]
                    )
                    r = {
                        "reply": display(found, web[0]),
                        "actions": [],
                        "proposal_id": None,
                        "context_origins": found["context_origins"],
                        "web_search_guard": found["guard"],
                    }
                except (HTTPException, ValidationError) as error:
                    code = (
                        error.detail.get("code")
                        if isinstance(error, HTTPException) and isinstance(error.detail, dict)
                        else None
                    )
                    if code not in (
                        "WEB_CONSENT_REQUIRED",
                        "WEB_PROVIDER_NOT_CONFIGURED",
                    ) and not isinstance(error, ValidationError):
                        raise
                    with db(read_only=True) as c:
                        origins = origins_for(c, user, "message", m["id"])
                    message = (
                        "Разрешите поиск через Brave на час в настройках Knowly и повторите запрос."
                        if code == "WEB_CONSENT_REQUIRED"
                        else "Поиск пока не настроен."
                        if code == "WEB_PROVIDER_NOT_CONFIGURED"
                        else "Уточните запрос: до 550 символов и 65 слов в одной строке."
                    )
                    r = {
                        "reply": message,
                        "actions": [],
                        "proposal_id": None,
                        "context_origins": origins,
                    }
            else:
                r = await chat(
                    user,
                    Chat(
                        text=document_query[:8000] if search_documents else m["text"][:8000],
                        request_id="message:" + m["id"],
                        search_documents=search_documents,
                    ),
                    document_id=payload.get("document_id"),
                    message_id=m["id"],
                )
            reply = r["reply"][:1500]
            if payload.get("voice_input") and (web or search_documents):
                query = web[1] if web else document_query
                recognized = query[:200] + ("…" if len(query) > 200 else "")
                reply = f"🎙 Распознанный запрос: {recognized}\n\n" + reply
            if source["platform"] == "telegram":
                from app.telegram_format import format_reply

                reply, entities = format_reply(reply)
            if search_documents and r.get("search_sources"):
                reply += "\n\nНайденные источники: " + "; ".join(
                    f"{item['name'][:100]} · фрагмент {item['fragment']}"
                    for item in r["search_sources"]
                )
                coverage = {item.get("coverage") for item in r["search_sources"]}
                if "partial" in coverage:
                    reply += "\n\nНекоторые документы прочитаны не полностью."
                if "unknown" in coverage:
                    reply += "\n\nПолнота разбора некоторых документов неизвестна."
                reply += "\n\nПроверьте, что источники подтверждают ответ."
            elif search_documents and r.get("search_status") == "no_matches_found":
                reply += "\n\nСовпадающие фрагменты не найдены. Попробуйте уточнить запрос."
            elif search_documents and r.get("search_status") == "scan_incomplete":
                reply += "\n\nВ проверенной части совпадающие фрагменты не найдены."
            if search_documents and r.get("search_scan_truncated"):
                reply += (
                    "\n\nПоиск не охватил все фрагменты. Уточните запрос или выберите документ."
                )
            if r["actions"]:
                from app.telegram_ui import local_time, user_zone

                zone = await asyncio.to_thread(user_zone, user)
                reply += "\n\nПроверьте задачи перед подтверждением:"
                for i, action in enumerate(r["actions"], 1):
                    if action["tool"] != "create_task":
                        names = {
                            "resize_task": "Изменить длительность",
                            "move_task": "Перенести",
                            "complete_task": "Завершить",
                            "cancel_task": "Отменить",
                            "update_task": "Изменить",
                        }
                        reply += f"\n{i}. {names.get(action['tool'], 'Изменить задачу')} · ID {action['task_id']}"
                        if action.get("duration_minutes"):
                            reply += f" · {action['duration_minutes']} мин"
                        if action.get("deadline"):
                            reply += " · срок " + local_time(action["deadline"], user, zone)
                        if action.get("not_before"):
                            reply += " · не раньше " + local_time(action["not_before"], user, zone)
                        if action["tool"] == "update_task" and action.get("task"):
                            reply += " · новое название: " + action["task"]["title"][:100]
                        continue
                    task = action["task"]
                    duration = (
                        f"{task['duration_minutes']} мин"
                        if task["duration_minutes"]
                        else "уточните длительность"
                    )
                    deadline = (
                        local_time(task["deadline"], user, zone)
                        if task["deadline"]
                        else "уточните срок"
                    )
                    reply += f"\n{i}. {task['title'][:100]} — {duration}; до {deadline}"
                    if action.get("evidence"):
                        reply += "\nИсточник: «" + action["evidence"][:180] + "»"
                reply += "\nЧасовой пояс: " + zone.key
            if r["proposal_id"]:
                if source["platform"] == "telegram":
                    from app.agent import action_issues
                    from app.telegram_ui import button, inline

                    if len(reply) > 3700:
                        reply = (
                            reply[:3600]
                            + "\n\nПредложение слишком длинное для проверки в чате. Отмените его и попросите разбить на части."
                        )
                        markup = inline([button("✖️ Отменить", "c:" + r["proposal_id"])])
                    elif any(action_issues(action) for action in r["actions"]):
                        reply += "\n\nУточните недостающие данные: отмените предложение и отправьте запрос заново."
                        markup = inline([button("✖️ Отменить", "c:" + r["proposal_id"])])
                    else:
                        markup = inline(
                            [
                                button("✅ Подтвердить", "a:" + r["proposal_id"]),
                                button("✖️ Отменить", "c:" + r["proposal_id"]),
                            ]
                        )
                else:
                    reply += "\n\nПодтвердить: /apply " + r["proposal_id"]
        search_guard = None
        if search_documents:
            from app.search_snapshot import make as make_search_snapshot

            search_guard = make_search_snapshot(r.get("search_sources"))
        voice_request = None
        with db(write=True) as c:
            if search_guard is not None:
                from app.search_snapshot import current as search_current

                if not search_current(c, user, search_guard):
                    raise HTTPException(409, {"code": "SEARCH_SOURCE_CHANGED"})
            if "web_search_guard" in r:
                from app.web_search import check as check_web

                check_web(c, user, expected=r["web_search_guard"])
            if "page_read_guard" in r:
                from app.page_reader import check_page

                check_page(c, user, expected=r["page_read_guard"])
            if source["platform"] == "telegram" and "context_origins" in r:
                from app.telegram_voice_reply import requested, wants

                # Optional audio selection must not block delivery of the text.
                c.execute("SAVEPOINT voice_selection")
                try:
                    row = c.execute(
                        "SELECT mode FROM telegram_voice_reply_settings WHERE user_id=? AND source_id=?",
                        (user, source["id"]),
                    ).fetchone()
                    candidate = {
                        "is_voice": payload.get("voice_input") is True,
                        "asked": requested(m["text"]),
                    }
                    if row and wants(row["mode"], candidate["is_voice"], candidate["asked"]):
                        voice_request = candidate
                except Exception as error:
                    c.execute("ROLLBACK TO SAVEPOINT voice_selection")
                    _metrics.warning("voice_reply selection_failed type=%s", type(error).__name__)
                finally:
                    c.execute("RELEASE SAVEPOINT voice_selection")
            enqueue(
                c,
                user,
                "reply",
                {
                    "source_id": source["id"],
                    "channel_id": m["channel_id"],
                    "text": reply,
                    "ai_response": "context_origins" in r,
                    "context_origins": r.get("context_origins", []),
                    **(
                        {"document_search": True, "search_snapshot": search_guard}
                        if search_guard is not None
                        else {}
                    ),
                    **(
                        {"web_search_guard": r["web_search_guard"]}
                        if "web_search_guard" in r
                        else {}
                    ),
                    **({"page_read_guard": r["page_read_guard"]} if "page_read_guard" in r else {}),
                    **({"voice_request": voice_request} if voice_request is not None else {}),
                    **({"entities": entities} if entities else {}),
                    **({"reply_markup": markup} if markup else {}),
                },
                (
                    "reply:page:"
                    if "page_read_guard" in r
                    else "reply:web:"
                    if "web_search_guard" in r
                    else "reply:"
                )
                + m["id"],
            )
            try:
                from app.session_context import record_conversation_turn, use_session_db

                with use_session_db(c):
                    record_conversation_turn(user, "user", m["text"])
                    record_conversation_turn(user, "assistant", r.get("reply") or reply)
            except Exception:
                pass
        return {"status": "reply_queued"}
    if job["kind"] == "reply":
        if job.get("dedupe_key", "").startswith("reply:") and "context_origins" not in payload:
            return {"status": "discarded"}

        def check():
            if "message_draft_id" in payload:
                from app.agent_message_tools import delivery_context

                return delivery_context(user, payload, job["id"])
            return reply_context(user, payload)

        context = await asyncio.to_thread(check)
        if not context:
            return {"status": "discarded"}
        if "message_draft_id" in payload:
            source, credentials, approved = context
            # The destination and body come from the reviewed encrypted draft,
            # never from extra untrusted queue fields.
            with output_guard(lambda: check() == context):
                return await send_reply(
                    source,
                    credentials,
                    approved["channel_id"],
                    approved["text"],
                    reply_markup={"inline_keyboard": []},
                )
        source, credentials = context
        with output_guard(lambda: check() == context):
            target_msg_id = payload.get("message_id") or payload.get("premsg_id")
            if source["platform"] == "telegram" and target_msg_id:
                from app.connectors import edit_telegram_message

                edit_res = await edit_telegram_message(
                    source,
                    credentials,
                    payload["channel_id"],
                    target_msg_id,
                    payload["text"],
                    payload.get("reply_markup", {"inline_keyboard": []}),
                )
                if edit_res.get("status") in ("updated", "unchanged"):
                    result = {"status": "sent", "message_id": target_msg_id}
                else:
                    result = await send_reply(
                        source,
                        credentials,
                        payload["channel_id"],
                        payload["text"],
                        **(
                            {"reply_markup": payload["reply_markup"]}
                            if "reply_markup" in payload
                            else {}
                        ),
                        **({"reset_keyboard": True} if payload.get("reset_keyboard") else {}),
                        **({"entities": payload["entities"]} if payload.get("entities") else {}),
                    )
            else:
                result = await send_reply(
                    source,
                    credentials,
                    payload["channel_id"],
                    payload["text"],
                    **(
                        {"reply_markup": payload["reply_markup"]}
                        if "reply_markup" in payload
                        else {}
                    ),
                    **({"reset_keyboard": True} if payload.get("reset_keyboard") else {}),
                    **({"entities": payload["entities"]} if payload.get("entities") else {}),
                )
        if (
            source["platform"] == "telegram"
            and result.get("status") == "sent"
            and payload.get("photo_export")
        ):
            from app.connectors import send_telegram_photo
            from app.infographics import (
                generate_educational_image,
                get_last_diagram_code,
                set_last_diagram_code,
            )

            photo_cfg = payload["photo_export"]
            doc_id = photo_cfg.get("doc_id")
            user_query = photo_cfg.get("user_query", "")
            is_modification = photo_cfg.get("is_modification", False)

            with db(read_only=True) as c:
                doc_row = (
                    c.execute(
                        "SELECT name, preview FROM documents WHERE id=? AND user_id=?",
                        (doc_id, user),
                    ).fetchone()
                    if doc_id
                    else None
                )
                recent_msgs_rows = c.execute(
                    "SELECT text FROM messages WHERE user_id=? ORDER BY id DESC LIMIT 5",
                    (user,),
                ).fetchall()
                recent_docs_rows = c.execute(
                    "SELECT name, preview FROM documents WHERE user_id=? ORDER BY id DESC LIMIT 3",
                    (user,),
                ).fetchall()

            if not user_query and recent_msgs_rows:
                user_query = recent_msgs_rows[0]["text"]

            context_items = []
            if recent_msgs_rows:
                prior_msgs = [r["text"] for r in recent_msgs_rows if r["text"] != user_query][:3]
                if prior_msgs:
                    context_items.append(
                        "Предыдущие сообщения: " + " | ".join(reversed(prior_msgs))
                    )
            if recent_docs_rows:
                docs_summary = []
                for dr in recent_docs_rows:
                    if doc_id and dr["name"] == (doc_row["name"] if doc_row else None):
                        continue
                    meta_d = json.loads(dr["preview"]) if dr["preview"] else {}
                    docs_summary.append(f"{dr['name']} ({meta_d.get('topic', '')})")
                if docs_summary:
                    context_items.append("Ранее созданные темы: " + " | ".join(docs_summary))

            recent_context = "\n".join(context_items)
            doc_name = doc_row["name"] if doc_row else user_query
            meta = json.loads(doc_row["preview"]) if (doc_row and doc_row["preview"]) else {}
            subject = meta.get("subject", "Общее")

            previous_code = get_last_diagram_code(user)

            if photo_cfg.get("precomputed_photo_b64"):
                import base64 as _b64

                photo_bytes = _b64.b64decode(photo_cfg["precomputed_photo_b64"])
                caption = photo_cfg.get("caption") or doc_name
                track = "code"
                executed_code = ""
            else:
                photo_bytes, caption, track, executed_code = await generate_educational_image(
                    user_query=user_query,
                    topic=doc_name,
                    subject=subject,
                    recent_context=recent_context,
                    previous_code=previous_code,
                    is_modification=is_modification,
                    user_id=user,
                )

            if executed_code:
                set_last_diagram_code(user, executed_code, doc_name)

            if not photo_cfg.get("skip_context_overwrite"):
                from app.session_context import record_visual_artifact

                record_visual_artifact(
                    user_id=user,
                    visual_type=track,
                    title=doc_name,
                    topic=doc_name,
                    subject=subject,
                    code=executed_code or previous_code,
                    caption=caption,
                )

            try:
                await send_telegram_photo(
                    source,
                    credentials,
                    payload["channel_id"],
                    photo_bytes,
                    caption=caption,
                )
            except Exception as error:
                _metrics.warning("photo_export send failed type=%s", type(error).__name__)

        if (
            source["platform"] == "telegram"
            and result.get("status") == "sent"
            and payload.get("raw_file_export")
        ):
            import base64 as _b64_file

            from app.connectors import send_telegram_document

            raw_cfg = payload["raw_file_export"]
            try:
                await send_telegram_document(
                    source,
                    credentials,
                    payload["channel_id"],
                    _b64_file.b64decode(raw_cfg["file_bytes_b64"]),
                    raw_cfg.get("filename") or "Attachment.xlsx",
                    caption=raw_cfg.get("caption") or "",
                )
            except Exception as error:
                _metrics.warning("raw_file_export send failed type=%s", type(error).__name__)

        doc_export = payload.get("document_export")
        if (
            not doc_export
            and payload.get("study_note_doc_id")
            and not payload.get("photo_export")
            and not payload.get("audio_export")
        ):
            doc_export = {"doc_id": payload["study_note_doc_id"], "format": "pdf"}

        if source["platform"] == "telegram" and result.get("status") == "sent" and doc_export:
            from app.connectors import send_telegram_document
            from app.document_export import export_docx, export_html, export_pdf
            from app.infographics import generate_infographic_png, generate_infographic_svg
            from app.study_notes import translit

            doc_id = doc_export.get("doc_id")
            fmt = doc_export.get("format", "md").lower()
            with db(read_only=True) as c:
                doc_row = c.execute(
                    "SELECT name, text, preview FROM documents WHERE id=? AND user_id=?",
                    (doc_id, user),
                ).fetchone()
            if doc_row:
                meta = json.loads(doc_row["preview"]) if doc_row["preview"] else {}
                if not meta.get("summary"):
                    meta["summary"] = doc_row["text"]
                if not meta.get("title"):
                    meta["title"] = doc_row["name"]

                subject = meta.get("subject", "Общее")
                clean_name = translit(doc_row["name"])

                if fmt == "pdf":
                    png_img = await asyncio.to_thread(
                        generate_infographic_png, doc_row["name"], subject
                    )
                    file_bytes = await asyncio.to_thread(export_pdf, meta, infographic_png=png_img)
                    filename = f"Konspekt_{clean_name}.pdf"
                    caption = f"📄 Файл конспекта (PDF): {doc_row['name']}"
                elif fmt == "docx":
                    png_img = await asyncio.to_thread(
                        generate_infographic_png, doc_row["name"], subject
                    )
                    file_bytes = await asyncio.to_thread(export_docx, meta, infographic_png=png_img)
                    filename = f"Konspekt_{clean_name}.docx"
                    caption = f"📝 Файл конспекта (Word): {doc_row['name']}"
                elif fmt in ("pptx", "presentation"):
                    from app.presentation_generator import generate_presentation

                    png_img = await asyncio.to_thread(
                        generate_infographic_png, doc_row["name"], subject
                    )
                    file_bytes = await asyncio.to_thread(
                        generate_presentation, meta, infographic_png=png_img
                    )
                    filename = f"Prezentatsiya_{clean_name}.pptx"
                    caption = f"📊 Презентация PowerPoint: {doc_row['name']}"
                elif fmt in ("xlsx", "excel", "sheets"):
                    if meta.get("matrix_id"):
                        from app.travel_module import (
                            export_comparison_xlsx,
                            generate_smart_choice_matrix,
                            get_saved_matrix,
                        )

                        with db(read_only=True) as c_mat:
                            mat = get_saved_matrix(c_mat, meta["matrix_id"], user_id=user)
                        if not mat:
                            mat = generate_smart_choice_matrix(doc_row["name"], user_id=user)
                        file_bytes = await asyncio.to_thread(export_comparison_xlsx, mat)
                        filename = f"Sravnenie_{clean_name}.xlsx"
                        caption = f"📈 Матрица сравнения Excel: {doc_row['name']}"
                    else:
                        from app.sheets_generator import export_xlsx

                        file_bytes = await asyncio.to_thread(export_xlsx, meta)
                        filename = f"Tablitsa_{clean_name}.xlsx"
                        caption = f"📈 Таблица Excel: {doc_row['name']}"
                elif fmt == "html":
                    svg_img = await asyncio.to_thread(
                        generate_infographic_svg, doc_row["name"], subject
                    )
                    html_str = await asyncio.to_thread(export_html, meta, infographic_svg=svg_img)
                    file_bytes = html_str.encode("utf-8")
                    filename = f"Konspekt_{clean_name}.html"
                    caption = f"🌐 Интерактивный конспект (HTML): {doc_row['name']}"
                else:  # md
                    file_bytes = doc_row["text"].encode("utf-8")
                    filename = f"Konspekt_{clean_name}.md"
                    caption = f"📄 Файл конспекта: {doc_row['name']}"

                try:
                    await send_telegram_document(
                        source,
                        credentials,
                        payload["channel_id"],
                        file_bytes,
                        filename,
                        caption=caption,
                    )
                except Exception as error:
                    _metrics.warning("document_export send failed type=%s", type(error).__name__)

        if (
            source["platform"] == "telegram"
            and result.get("status") == "sent"
            and payload.get("audio_export")
        ):
            from app.connectors import send_telegram_audio
            from app.study_notes import translit
            from app.voice_tts import generate_study_note_audio

            doc_id = payload["audio_export"].get("doc_id")
            with db(read_only=True) as c:
                doc_row = c.execute(
                    "SELECT name, text, preview FROM documents WHERE id=? AND user_id=?",
                    (doc_id, user),
                ).fetchone()
            if doc_row:
                meta = json.loads(doc_row["preview"]) if doc_row["preview"] else {}
                summary = meta.get("summary") or doc_row["text"]
                formulas = meta.get("formulas")
                key_takeaways = meta.get("key_takeaways")
                try:
                    audio_bytes = await generate_study_note_audio(
                        doc_row["name"],
                        summary,
                        formulas=formulas,
                        key_takeaways=key_takeaways,
                    )
                    clean_name = translit(doc_row["name"])
                    filename = f"Audio_Konspekt_{clean_name}.mp3"
                    await send_telegram_audio(
                        source,
                        credentials,
                        payload["channel_id"],
                        audio_bytes,
                        filename=filename,
                        title=f"Конспект: {doc_row['name']}",
                        caption=f"🎧 Аудио-конспект: {doc_row['name']}",
                    )
                except Exception as error:
                    _metrics.warning("audio_export send failed type=%s", type(error).__name__)
        if (
            source["platform"] == "telegram"
            and result.get("status") == "sent"
            and payload.get("voice_request")
        ):
            try:
                from app.telegram_voice_reply import schedule

                await asyncio.to_thread(schedule, user, payload, job, credentials)
            except Exception as error:
                # The text has already been sent. Failure of optional audio must
                # never cause that message to be resent or logged with content.
                _metrics.warning("voice_reply enqueue_failed type=%s", type(error).__name__)
        return result
    raise HTTPException(422, "Unknown job kind")


def notify_failure(c, job, error, terminal):
    """Queue safe diagnostics only for a still-bound private chat; no raw exception text."""
    if job["kind"] == "voice_reply":
        detail = (
            error.detail
            if isinstance(error, HTTPException) and isinstance(error.detail, dict)
            else {}
        )
        if not terminal or detail.get("code") == "VOICE_DELIVERY_UNKNOWN":
            return
        from app.service import enqueue
        from app.telegram_navigation import access

        payload = json.loads(job["payload"])
        if access(c, job["user_id"], payload["source_id"], payload["channel_id"]):
            enqueue(
                c,
                job["user_id"],
                "reply",
                {
                    "source_id": payload["source_id"],
                    "channel_id": payload["channel_id"],
                    "text": "Текстовый ответ готов. Голосовой ответ не удалось подготовить; проверьте настройки синтеза или оставьте режим текста.",
                },
                "voice-reply-error:" + job["id"],
            )
        return
    if job["kind"] not in ("attachment", "chat", "voice_transcribe", "document_next", "study") or (
        not terminal and job["attempts"] != 1
    ):
        return
    from app.service import enqueue

    payload = json.loads(job["payload"])
    message = c.execute(
        "SELECT m.source_id,d.channel_id FROM messages m JOIN message_details d ON d.message_id=m.id AND d.user_id=m.user_id JOIN sources s ON s.id=m.source_id AND s.user_id=m.user_id JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id WHERE m.id=? AND m.user_id=? AND d.mode='agent' AND o.enabled=1",
        (payload.get("message_id"), job["user_id"]),
    ).fetchone()
    if job["kind"] in ("document_next", "study") and payload.get("source_id"):
        from app.telegram_ui import bound

        message = (
            {"source_id": payload["source_id"], "channel_id": payload["channel_id"]}
            if bound(c, job["user_id"], payload["source_id"], payload["channel_id"])
            else None
        )
    if not message:
        return
    if not terminal:
        text = "Возникла временная ошибка обработки. Попробую повторно; задачи пока не добавлены."
    elif isinstance(error, HTTPException) and error.status_code == 403:
        detail = error.detail if isinstance(error.detail, dict) else {}
        code = detail.get("code")
        text = (
            "Загрузите файл субтитров в разделе «Материалы» Mini App и подтвердите право на его обработку."
            if code == "CAPTION_RIGHTS_CONFIRMATION_REQUIRED"
            else "Обработка остановлена: нет разрешения на использование документа. Проверьте доступ к документу в Knowly."
            if code == "DOCUMENT_PERMISSION_REQUIRED"
            else "Обработка остановлена: разрешение на облачный ИИ отсутствует или истекло. Продлите разрешение в Knowly и отправьте запрос заново. Для файлов требуется отдельное разрешение на извлечение задач."
        )
    elif isinstance(error, HTTPException) and error.status_code == 413:
        text = "Документ слишком большой для этой обработки. Отправьте меньший файл или разделите его на части."
    elif isinstance(error, HTTPException) and error.status_code in (415, 422):
        detail = error.detail if isinstance(error.detail, dict) else {}
        text = (
            "Не удалось прочитать документ полностью: часть страниц, таблиц или изображений недоступна. Разделите файл или отправьте читаемый текст. Задачи не добавлены."
            if detail.get("code") == "DOCUMENT_PARTIAL"
            else "Не удалось обработать документ или результат ИИ. Попробуйте небольшой TXT, DOCX, PPTX или текстовый PDF без пароля. Задачи автоматически не добавлены."
        )
    elif isinstance(error, HTTPException) and error.status_code == 409:
        text = "План изменился после подготовки предложения. Попросите подготовить его заново."
    elif is_capacity_error(error):
        text = "Очередь обработки заполнена. Повторите запрос позже; задачи автоматически не добавлены."
    elif isinstance(error, HTTPException) and error.status_code == 429:
        detail = error.detail if isinstance(error.detail, dict) else {}
        text = (
            "Достигнут лимит интернет-запросов. Попробуйте позже."
            if detail.get("resource") in ("web_search", "page_read", "page_read_host")
            or detail.get("code") == "WEB_PROVIDER_RATE_LIMITED"
            else "Достигнут суточный лимит обращений к ИИ. Повторите запрос после обновления лимита."
        )
    else:
        text = "Обработку завершить не удалось. Проверьте подключение сервисов и повторите запрос. Задачи автоматически не добавлены."
    if job["kind"] == "voice_transcribe":
        detail = (
            error.detail
            if isinstance(error, HTTPException) and isinstance(error.detail, dict)
            else {}
        )
        code = detail.get("code")
        if code == "LOCAL_SPEECH_NOT_CONFIGURED":
            text = "Локальное распознавание голоса не настроено. Можно разрешить Groq обработку аудио в настройках Knowly или отправить текст."
        elif code in ("CLOUD_CONSENT_REQUIRED", "CLOUD_PROFILE_REQUIRED", "SOURCE_CONTEXT_CHANGED"):
            text = "Распознавание остановлено: разрешение или настройки доступа изменились. Проверьте настройки и отправьте голосовое заново."
        elif code == "VOICE_PROVIDER_NOT_CONFIGURED":
            text = "Распознавание Groq пока не настроено. Отправьте текст или попробуйте позже."
        elif code == "VOICE_TOO_LONG":
            text = "Голосовое длиннее 3 минут. Разделите запись на несколько частей или отправьте текст."
        elif terminal:
            text = (
                "Не удалось распознать голосовое. Попробуйте короткую запись или отправьте текст."
            )
    retry_markup = {}
    if job["kind"] == "study":
        from app.telegram_ui import button, inline

        text = (
            "Генерация учебных материалов не завершена. Проверьте разрешение на учебные материалы и доступ к источникам, затем повторите запрос с учебного экрана."
            if terminal
            else "Возникла временная ошибка генерации материалов. Попробую повторно; можно пользоваться другими разделами."
        )
        retry_markup = {
            "reply_markup": inline([button("Учебный экран", "st:" + payload["task_id"])])
        }
    if terminal and job["kind"] == "document_next":
        from app.telegram_documents import context, continuation_button

        try:
            context(
                c,
                job["user_id"],
                payload["source_id"],
                payload["channel_id"],
                payload["document_id"],
            )
            item = continuation_button(c, job["user_id"], payload["document_id"])
            if item:
                retry_markup = {"reply_markup": {"inline_keyboard": [[item]]}}
        except HTTPException:
            pass
    enqueue(
        c,
        job["user_id"],
        "reply",
        {
            "source_id": message["source_id"],
            "channel_id": message["channel_id"],
            "text": text,
            **retry_markup,
        },
        "job-notice:" + job["id"] + (":failed" if terminal else ":retry"),
    )


async def claim_async(lane, exclude_users=()):
    task = asyncio.create_task(asyncio.to_thread(claim, lane, exclude_users))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        try:
            job = await task
            if job:
                # Claim completed, but dispatch never began: safe to return even a reply.
                def release():
                    with db(write=True) as c:
                        c.execute(
                            "UPDATE jobs SET status='pending',attempts=CASE WHEN attempts>0 THEN attempts-1 ELSE 0 END,lease_until=NULL,lease_token=NULL WHERE id=? AND lease_token=? AND status='running'",
                            (job["id"], job["lease_token"]),
                        )

                await asyncio.to_thread(release)
        except Exception:
            pass
        raise


def complete(job, result):
    with db(write=True) as c:
        updated = c.execute(
            "UPDATE jobs SET status='completed',result=?,error=NULL,lease_until=NULL,payload="
            + _REDACT_TERMINAL_PAYLOAD
            + " WHERE id=? AND lease_token=? AND status='running' AND lease_until>?",
            (json.dumps(result), job["id"], job["lease_token"], time.time()),
        )

        return updated.rowcount == 1


def interrupted(job):
    # Keep effect receipts and let old in-flight threads finish during shutdown.
    # An outbound send may already have reached the provider and is never replayed.
    status = "delivery_unknown" if job["kind"] == "reply" else "pending"
    with db(write=True) as c:
        c.execute(
            "UPDATE jobs SET status=?,error='WorkerInterrupted',available_at=?,lease_until=NULL,lease_token=NULL,attempts=CASE WHEN kind<>'reply' AND attempts>0 THEN attempts-1 ELSE attempts END,payload="
            + _REDACT_DRAFT_PAYLOAD
            + " WHERE id=? AND lease_token=? AND status='running' AND lease_until>?",
            (status, time.time() + 30, job["id"], job["lease_token"], time.time()),
        )


def fail(job, error):
    if isinstance(error, OutboundDeferred):
        terminal = error.charge_attempt and job["attempts"] >= 5
        with db(write=True) as c:
            updated = c.execute(
                "UPDATE jobs SET status=?,error='OutboundDeferred',available_at=?,lease_until=NULL,"
                "attempts=CASE WHEN ?=0 AND attempts>0 THEN attempts-1 ELSE attempts END,"
                "payload=CASE WHEN ?=1 AND kind IN ('voice_transcribe','voice_reply') "
                "THEN '{}' ELSE payload END WHERE id=? AND lease_token=? AND status='running' AND lease_until>?",
                (
                    "failed" if terminal else "pending",
                    time.time() + error.retry_after,
                    int(error.charge_attempt),
                    int(terminal),
                    job["id"],
                    job["lease_token"],
                    time.time(),
                ),
            )
        return updated.rowcount == 1
    permanent = isinstance(error, HTTPException) and error.status_code in (
        400,
        401,
        403,
        404,
        409,
        413,
        415,
        422,
        429,
    )
    permanent = permanent and not is_capacity_error(error)
    if (
        job["kind"] == "voice_transcribe"
        and isinstance(error, HTTPException)
        and isinstance(error.detail, dict)
    ):
        permanent = permanent or error.detail.get("code") in (
            "LOCAL_SPEECH_NOT_CONFIGURED",
            "VOICE_PROVIDER_NOT_CONFIGURED",
        )
    if (
        job["kind"] == "voice_reply"
        and isinstance(error, HTTPException)
        and isinstance(error.detail, dict)
    ):
        permanent = permanent or error.detail.get("code") == "LOCAL_TTS_NOT_CONFIGURED"
    terminal = permanent or job["attempts"] >= 5
    # Never resend after an ambiguous outbound result, even after lease loss.
    unknown_voice = (
        job["kind"] == "voice_reply"
        and isinstance(error, HTTPException)
        and isinstance(error.detail, dict)
        and error.detail.get("code") == "VOICE_DELIVERY_UNKNOWN"
    )
    status = (
        "delivery_unknown"
        if job["kind"] == "reply" or unknown_voice
        else ("failed" if terminal else "pending")
    )
    with db(write=True) as c:
        updated = c.execute(
            "UPDATE jobs SET status=?,error=?,available_at=?,lease_until=NULL,payload="
            + (_REDACT_TERMINAL_PAYLOAD if terminal else _REDACT_DRAFT_PAYLOAD)
            + " WHERE id=? AND lease_token=? AND status='running' AND lease_until>?",
            (
                status,
                type(error).__name__,
                time.time() + min(300, 2 ** job["attempts"] * 5),
                job["id"],
                job["lease_token"],
                time.time(),
            ),
        )
        if updated.rowcount:
            if job["kind"] == "erase_account" and terminal:
                c.execute(
                    "UPDATE account_erasure SET status='failed' WHERE user_id=? AND status<>'completed'",
                    (job["user_id"],),
                )
            c.execute("SAVEPOINT job_notice")
            try:
                notify_failure(c, job, error, terminal)
            except HTTPException as notice_error:
                c.execute("ROLLBACK TO SAVEPOINT job_notice")
                detail = notice_error.detail if isinstance(notice_error.detail, dict) else {}
                if not is_capacity_error(notice_error) and detail.get("code") != "QUOTA_EXCEEDED":
                    raise
                _metrics.warning("job_notice queue_capacity_exceeded=true")
            finally:
                c.execute("RELEASE SAVEPOINT job_notice")
        return updated.rowcount == 1


async def run_once(lane=None, *, active_users=None, claim_lock=None):
    if active_users is not None:
        async with claim_lock:
            job = await claim_async(lane, tuple(active_users))
            if job:
                active_users.add(job["user_id"])
    else:
        job = await claim_async(lane) if lane else claim()
    if not job:
        activity("idle")
        return False
    activity("claimed")
    started = time.monotonic()
    wait_ms = max(0, int((time.time() - job["available_at"]) * 1000))
    try:
        result = await dispatch_with_lease(job)
        saved = await asyncio.to_thread(complete, job, result)
        activity("completed" if saved else "poll")
    except OutputDiscarded:
        saved = await asyncio.to_thread(complete, job, {"status": "discarded"})
        activity("completed" if saved else "poll")
    except asyncio.CancelledError:
        await asyncio.shield(asyncio.to_thread(interrupted, job))
        raise
    except Exception as error:
        saved = await asyncio.to_thread(fail, job, error)
        activity("failed" if saved and not isinstance(error, OutboundDeferred) else "poll")
    finally:
        if active_users is not None:
            active_users.discard(job["user_id"])
        _metrics.info(
            "job kind=%s lane=%s wait_ms=%d run_ms=%d",
            job["kind"],
            lane or "single",
            wait_ms,
            int((time.monotonic() - started) * 1000),
        )
    return True


async def loop(once=False):
    from app.recovery import locked

    if locked():
        raise RuntimeError("Worker disabled during recovery")
    from app.db_pool import close_pools
    from app.http_client import close_http_client
    from app.queue_wake import Wake
    from app.schema_guard import check_server_schema
    from app.telegram_activity import typing_loop
    from app.watch import invalidate_legacy_plans, tick

    await asyncio.to_thread(check_server_schema)
    await asyncio.to_thread(invalidate_legacy_plans)

    wake_signals = {"fast": [], "service": [], "compute": []}
    wake_queue = None
    monitor = None

    async def consume(name, lane, active_users=None, claim_lock=None, wake=None):
        with monitor.lane(name):
            await consume_lane(name, lane, active_users, claim_lock, wake)

    async def consume_lane(name, lane, active_users=None, claim_lock=None, wake=None):
        while True:
            if wake is not None:
                wake.clear()
            try:
                did_work = await run_once(lane, active_users=active_users, claim_lock=claim_lock)
            except Exception as error:
                _metrics.warning("worker lane=%s unavailable type=%s", lane, type(error).__name__)
                await asyncio.sleep(1)
                continue
            if did_work:
                # Each consumer owns its event; clearing one cannot swallow a
                # sibling's wake. Fast completion also releases an account lease.
                for wake_signal in wake_signals["fast"]:
                    wake_signal.set()
            else:
                await wake_queue.wait(name, lane, wake)

    async def watch():
        while True:
            try:
                await asyncio.to_thread(tick)
                with monitor.lane("watch"):
                    activity("poll")
            except Exception as error:
                _metrics.warning("watch unavailable type=%s", type(error).__name__)
            await asyncio.sleep(5)

    try:
        if once:
            await asyncio.to_thread(tick)
            await run_once()
            return
        active_users, claim_lock = set(), asyncio.Lock()
        delivery_users, delivery_lock = set(), asyncio.Lock()
        delivery = delivery_concurrency()
        concurrency = max(1, min(4, int(os.getenv("KNOWLY_WORKER_CONCURRENCY", "2"))))
        _metrics.info(
            "worker responsive=true delivery_slots=%d service_slots=1 compute_slots=%d",
            delivery,
            concurrency,
        )
        monitor = Monitor(concurrency, delivery)
        wake_queue = Wake(monitor)
        names = {}
        for name in monitor.lanes:
            if name != "watch":
                event = asyncio.Event()
                names[event] = name
                lane = (
                    "fast"
                    if name.startswith("fast")
                    else "compute"
                    if name.startswith("compute")
                    else "service"
                )
                wake_signals[lane].append(event)
        async with asyncio.TaskGroup() as group:
            group.create_task(report(monitor))
            for wake, name in names.items():
                if name.startswith("fast"):
                    group.create_task(consume(name, "fast", delivery_users, delivery_lock, wake))
                elif name.startswith("compute"):
                    group.create_task(consume(name, "compute", active_users, claim_lock, wake))
                else:
                    group.create_task(consume(name, "service", wake=wake))
            group.create_task(wake_queue.loop())
            group.create_task(watch())
            group.create_task(typing_loop())
    finally:
        if monitor is not None:
            try:
                await asyncio.to_thread(publish, monitor, True)
            except Exception:
                pass  # On an outage, the last persisted beat expires instead.
        await close_http_client()
        await asyncio.to_thread(close_pools)


async def serve(once=False):
    current = asyncio.current_task()
    running_loop = asyncio.get_running_loop()
    installed = []
    stopping = False

    def shutdown():
        nonlocal stopping
        stopping = True
        current.cancel()

    if not once:
        for signum in (signal.SIGTERM, signal.SIGINT):
            try:
                running_loop.add_signal_handler(signum, shutdown)
                installed.append(signum)
            except (NotImplementedError, RuntimeError):
                pass  # asyncio.run retains Ctrl+C behavior where unsupported.
    try:
        await loop(once)
    except asyncio.CancelledError:
        if not stopping:
            raise
    finally:
        for signum in installed:
            running_loop.remove_signal_handler(signum)


if __name__ == "__main__":
    _metrics.setLevel(logging.INFO)
    _metrics.addHandler(logging.StreamHandler())
    _metrics.propagate = False
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    asyncio.run(serve(parser.parse_args().once))
