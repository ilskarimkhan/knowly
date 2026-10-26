"""Durable jobs: run `python -m app.worker` separately from the API."""

import argparse
import asyncio
import json
import logging
import os
import time
from uuid import uuid4

from fastapi import HTTPException

from app.db import db

FAST_JOBS = ("reply", "telegram_ui", "telegram_edit", "telegram_typing")
_metrics = logging.getLogger("knowly.performance")


def reply_context(user, payload):
    from app.security import decrypt

    with db() as c:
        row = c.execute(
            "SELECT s.*,o.enabled,o.agent_channels,k.ciphertext FROM sources s JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id LEFT JOIN source_secrets k ON k.source_id=s.id AND k.user_id=s.user_id WHERE s.id=? AND s.user_id=?",
            (payload["source_id"], user),
        ).fetchone()
    if (
        not row
        or not row["enabled"]
        or payload["channel_id"] not in json.loads(row["channels"])
        or payload["channel_id"] not in json.loads(row["agent_channels"])
    ):
        return None
    if not row["ciphertext"]:
        raise HTTPException(503, "Source credentials are not configured")
    return {key: row[key] for key in ("id", "user_id", "platform", "channels")}, json.loads(
        decrypt(row["ciphertext"])
    )


def claim(lane=None, exclude_users=()):
    now = time.time()
    with db(write=True) as c:
        fast = ",".join("'" + kind + "'" for kind in FAST_JOBS)
        lane_filter = f" AND j.kind {'IN' if lane == 'fast' else 'NOT IN'} ({fast})" if lane else ""
        eligible = (
            "j.attempts<5 AND ((j.status='pending' AND j.available_at<=?) OR (j.status='running' AND j.lease_until<? AND j.kind<>'reply'))"
            + lane_filter
        )
        arguments = (now, now)
        if exclude_users:
            eligible += " AND j.user_id NOT IN (" + ",".join("?" for _ in exclude_users) + ")"
            arguments += tuple(exclude_users)
        priority = f"CASE WHEN j.kind IN ({fast}) THEN 0 WHEN j.kind IN ('chat','attachment') THEN 1 WHEN j.kind IN ('replan','renew','delete_original','extract') THEN 2 WHEN j.kind='study' THEN 3 ELSE 4 END,j.available_at"
        token = str(uuid4())
        if c.postgres:
            row = c.execute(
                "WITH expired AS (UPDATE jobs SET status=CASE WHEN kind='reply' THEN 'delivery_unknown' ELSE 'failed' END,error='LeaseExpired' WHERE status='running' AND lease_until<? AND (attempts>=5 OR kind='reply')), picked AS (SELECT j.id FROM jobs j WHERE "
                + eligible
                + " ORDER BY "
                + priority
                + " LIMIT 1 FOR UPDATE SKIP LOCKED) UPDATE jobs SET status='running',attempts=jobs.attempts+1,lease_until=?,lease_token=? FROM picked WHERE jobs.id=picked.id RETURNING jobs.*",
                (now, *arguments, now + 420, token),
            ).fetchone()
            return dict(row) if row else None
        c.execute(
            "UPDATE jobs SET status=CASE WHEN kind='reply' THEN 'delivery_unknown' ELSE 'failed' END,error='LeaseExpired' WHERE status='running' AND lease_until<? AND (attempts>=5 OR kind='reply')",
            (now,),
        )
        row = c.execute(
            "SELECT j.* FROM jobs j WHERE " + eligible + " ORDER BY " + priority + " LIMIT 1",
            arguments,
        ).fetchone()
        if not row:
            return None
        c.execute(
            "UPDATE jobs SET status='running',attempts=attempts+1,lease_until=?,lease_token=? WHERE id=?",
            (now + 420, token, row["id"]),
        )
        result = dict(row)
        result["lease_token"] = token
        result["attempts"] += 1
        return result


async def dispatch(job):
    from app.agent import apply_proposal, chat
    from app.connectors import fetch_teams_message, send_reply, source_credentials
    from app.models import Chat
    from app.service import enqueue, extract_message, study_pack

    payload = json.loads(job["payload"])
    user = job["user_id"]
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
        from app.telegram_ui import bound

        with db() as c:
            if not bound(c, user, payload["source_id"], payload["channel_id"]):
                return {"status": "discarded"}
        return await clear_telegram_buttons(
            source_credentials(user, payload["source_id"]),
            payload["channel_id"],
            payload["message_id"],
        )
    if job["kind"] == "delete_original":
        from app.documents import delete_original

        await delete_original(user, payload["document_id"], payload["kind"])
        return {"status": "deleted"}
    if job["kind"] == "replan":
        from datetime import date

        from app.db import revision
        from app.service import preview

        with db(write=True) as c:
            current = revision(c, user)
            old = c.execute(
                "SELECT * FROM plans WHERE id=? AND user_id=?", (payload["plan_id"], user)
            ).fetchone()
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
    if job["kind"] == "renew":
        from app.runtime import require_network

        require_network(user)
        from datetime import datetime

        from app.connectors import renew_teams

        result = await renew_teams(
            source_credentials(user, payload["source_id"]), payload["subscription_id"]
        )
        with db(write=True) as c:
            c.execute(
                "UPDATE subscriptions SET expires_at=? WHERE id=? AND user_id=?",
                (
                    datetime.fromisoformat(
                        result["expirationDateTime"].replace("Z", "+00:00")
                    ).timestamp(),
                    payload["subscription_id"],
                    user,
                ),
            )
        return {"status": "renewed"}
    if job["kind"] == "embed":
        from app.knowledge import index

        return await index(user, payload["document_id"])
    if job["kind"] == "embed_chunk":
        from app.knowledge import index_chunk

        return await index_chunk(user, payload["chunk_id"])
    if job["kind"] == "attachment":
        from app.service import process_attachment

        return await process_attachment(user, payload)
    if job["kind"] == "extract":
        return await extract_message(user, payload["message_id"])
    if job["kind"] == "study":
        return await study_pack(user, payload["task_id"], payload["provider"])
    if job["kind"] == "teams_fetch":
        return await fetch_teams_message(user, payload)
    if job["kind"] == "chat":
        with db() as c:
            m = c.execute(
                "SELECT m.*,d.channel_id,s.platform,s.channels,o.enabled,o.agent_channels FROM messages m JOIN message_details d ON d.message_id=m.id AND d.user_id=m.user_id JOIN sources s ON s.id=m.source_id AND s.user_id=m.user_id JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id WHERE m.user_id=? AND m.id=?",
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
        # Explicit confirmation command, processed only in a bound private agent chat.
        if source["platform"] == "telegram" and not payload.get("document_id"):
            from app.telegram_ui import command_action, process

            action = command_action(m["text"])
            if action:
                return await asyncio.to_thread(
                    process,
                    user,
                    {"source_id": source["id"], "channel_id": m["channel_id"], "action": action},
                    job["id"],
                )
        markup = None
        if m["text"].startswith("/apply ") and not payload.get("document_id"):
            r = apply_proposal(user, m["text"][7:].strip())
            reply = "Изменения применены."
        else:
            r = await chat(
                user,
                Chat(text=m["text"][:8000], request_id="message:" + m["id"]),
                document_id=payload.get("document_id"),
            )
            reply = r["reply"][:1500]
            if payload.get("document_id") and r["actions"]:
                from app.telegram_ui import local_time, user_zone

                zone = user_zone(user)
                reply += "\n\nПроверьте задачи перед подтверждением:"
                for i, action in enumerate(r["actions"], 1):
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
                reply += "\n\nПодтвердить: /apply " + r["proposal_id"]
                if source["platform"] == "telegram":
                    from app.telegram_ui import proposal_buttons

                    markup = proposal_buttons(r["proposal_id"], r["actions"])
        with db(write=True) as c:
            enqueue(
                c,
                user,
                "reply",
                {
                    "source_id": source["id"],
                    "channel_id": m["channel_id"],
                    "text": reply,
                    **({"reply_markup": markup} if markup else {}),
                },
                "reply:" + m["id"],
            )
        return {"status": "reply_queued"}
    if job["kind"] == "reply":
        context = await asyncio.to_thread(reply_context, user, payload)
        if not context:
            return {"status": "discarded"}
        source, credentials = context
        if source["platform"] == "telegram" and payload.get("message_id"):
            from app.connectors import edit_telegram_message

            return await edit_telegram_message(
                source,
                credentials,
                payload["channel_id"],
                payload["message_id"],
                payload["text"],
                payload.get("reply_markup", {"inline_keyboard": []}),
            )
        return await send_reply(
            source,
            credentials,
            payload["channel_id"],
            payload["text"],
            **({"reply_markup": payload["reply_markup"]} if "reply_markup" in payload else {}),
            **({"reset_keyboard": True} if payload.get("reset_keyboard") else {}),
        )
    raise HTTPException(422, "Unknown job kind")


def notify_failure(c, job, error, terminal):
    """Queue safe diagnostics only for a still-bound private chat; no raw exception text."""
    if job["kind"] not in ("attachment", "chat") or (not terminal and job["attempts"] != 1):
        return
    from app.service import enqueue

    payload = json.loads(job["payload"])
    message = c.execute(
        "SELECT m.source_id,d.channel_id FROM messages m JOIN message_details d ON d.message_id=m.id AND d.user_id=m.user_id JOIN sources s ON s.id=m.source_id AND s.user_id=m.user_id JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id WHERE m.id=? AND m.user_id=? AND d.mode='agent' AND o.enabled=1",
        (payload.get("message_id"), job["user_id"]),
    ).fetchone()
    if not message:
        return
    if not terminal:
        text = "Возникла временная ошибка обработки. Попробую повторно; задачи пока не добавлены."
    elif isinstance(error, HTTPException) and error.status_code == 403:
        detail = error.detail if isinstance(error.detail, dict) else {}
        text = (
            "Обработка остановлена: нет разрешения на использование документа. Проверьте доступ к документу в Knowly."
            if detail.get("code") == "DOCUMENT_PERMISSION_REQUIRED"
            else "Обработка остановлена: разрешение на облачный ИИ отсутствует или истекло. Продлите разрешение в Knowly и отправьте запрос заново. Для файлов требуется отдельное разрешение на извлечение задач."
        )
    elif isinstance(error, HTTPException) and error.status_code == 413:
        text = "Документ слишком большой для этой обработки. Отправьте меньший файл или разделите его на части."
    elif isinstance(error, HTTPException) and error.status_code in (415, 422):
        text = "Не удалось обработать документ или результат ИИ. Попробуйте небольшой TXT, DOCX, PPTX или текстовый PDF без пароля. Задачи автоматически не добавлены."
    elif isinstance(error, HTTPException) and error.status_code == 409:
        text = "План изменился после подготовки предложения. Попросите подготовить его заново."
    elif isinstance(error, HTTPException) and error.status_code == 429:
        text = "Достигнут суточный лимит обращений к ИИ. Повторите запрос после обновления лимита."
    else:
        text = "Обработку завершить не удалось. Проверьте подключение сервисов и повторите запрос. Задачи автоматически не добавлены."
    enqueue(
        c,
        job["user_id"],
        "reply",
        {"source_id": message["source_id"], "channel_id": message["channel_id"], "text": text},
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


async def run_once(lane=None, *, active_users=None, claim_lock=None):
    if active_users is not None:
        async with claim_lock:
            job = await claim_async(lane, tuple(active_users))
            if job:
                active_users.add(job["user_id"])
    else:
        job = await claim_async(lane) if lane else claim()
    if not job:
        return False
    started = time.monotonic()
    wait_ms = max(0, int((time.time() - job["available_at"]) * 1000))
    try:
        result = await dispatch(job)
        with db(write=True) as c:
            c.execute(
                "UPDATE jobs SET status='completed',result=?,error=NULL,lease_until=NULL WHERE id=? AND lease_token=? AND status='running'",
                (json.dumps(result), job["id"], job["lease_token"]),
            )
    except Exception as error:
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
        terminal = permanent or job["attempts"] >= 5
        # Avoid duplicate outbound messages after an ambiguous network failure.
        status = (
            "delivery_unknown" if job["kind"] == "reply" else ("failed" if terminal else "pending")
        )
        with db(write=True) as c:
            updated = c.execute(
                "UPDATE jobs SET status=?,error=?,available_at=?,lease_until=NULL WHERE id=? AND lease_token=? AND status='running'",
                (
                    status,
                    type(error).__name__,
                    time.time() + min(300, 2 ** job["attempts"] * 5),
                    job["id"],
                    job["lease_token"],
                ),
            )
            if updated.rowcount:
                if job["kind"] == "erase_account" and terminal:
                    c.execute(
                        "UPDATE account_erasure SET status='failed' WHERE user_id=? AND status<>'completed'",
                        (job["user_id"],),
                    )
                notify_failure(c, job, error, terminal)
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
    from app.db_pool import close_pools
    from app.http_client import close_http_client
    from app.telegram_activity import typing_loop
    from app.watch import invalidate_legacy_plans, tick

    await asyncio.to_thread(invalidate_legacy_plans)

    fast_wake = asyncio.Event()

    async def consume(lane, active_users=None, claim_lock=None):
        delay = 0.05 if lane == "fast" else 0.1
        while True:
            if lane == "fast":
                fast_wake.clear()
            try:
                did_work = await run_once(lane, active_users=active_users, claim_lock=claim_lock)
            except Exception as error:
                _metrics.warning("worker lane=%s unavailable type=%s", lane, type(error).__name__)
                await asyncio.sleep(1)
                continue
            if did_work:
                delay = 0.05 if lane == "fast" else 0.1
                if lane == "work":
                    fast_wake.set()  # Deliver a completed model response without another poll delay.
            else:
                if lane == "fast":
                    try:
                        await asyncio.wait_for(fast_wake.wait(), delay)
                    except TimeoutError:
                        pass
                else:
                    await asyncio.sleep(delay)
                delay = min(0.5 if lane == "fast" else 1.0, delay * 1.5)

    async def watch():
        while True:
            try:
                await asyncio.to_thread(tick)
            except Exception as error:
                _metrics.warning("watch unavailable type=%s", type(error).__name__)
            await asyncio.sleep(5)

    try:
        if once:
            await asyncio.to_thread(tick)
            await run_once()
            return
        active_users, claim_lock = set(), asyncio.Lock()
        concurrency = max(1, min(4, int(os.getenv("KNOWLY_WORKER_CONCURRENCY", "2"))))
        _metrics.info("worker responsive=true fast_lane=1 compute_slots=%d", concurrency)
        async with asyncio.TaskGroup() as group:
            group.create_task(consume("fast"))
            for _ in range(concurrency):
                group.create_task(consume("work", active_users, claim_lock))
            group.create_task(watch())
            group.create_task(typing_loop())
    finally:
        await close_http_client()
        await asyncio.to_thread(close_pools)


if __name__ == "__main__":
    _metrics.setLevel(logging.INFO)
    _metrics.addHandler(logging.StreamHandler())
    _metrics.propagate = False
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    asyncio.run(loop(parser.parse_args().once))
