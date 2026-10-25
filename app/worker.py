"""Durable jobs: run `python -m app.worker` separately from the API."""

import argparse
import asyncio
import json
import time
from uuid import uuid4

from fastapi import HTTPException

from app.db import db


def claim():
    now = time.time()
    with db(write=True) as c:
        c.execute(
            "UPDATE jobs SET status='failed',error='LeaseExpired' WHERE status='running' AND lease_until<? AND attempts>=5",
            (now,),
        )
        c.execute(
            "UPDATE jobs SET status='delivery_unknown',error='LeaseExpired' WHERE kind='reply' AND status='running' AND lease_until<?",
            (now,),
        )
        suffix = " FOR UPDATE SKIP LOCKED" if c.postgres else ""
        row = c.execute(
            "SELECT * FROM jobs WHERE attempts<5 AND ((status='pending' AND available_at<=?) OR (status='running' AND lease_until<?)) ORDER BY available_at LIMIT 1"
            + suffix,
            (now, now),
        ).fetchone()
        if not row:
            return None
        token = str(uuid4())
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
    from app.service import enqueue, extract_message, source_owned, study_pack

    payload = json.loads(job["payload"])
    user = job["user_id"]
    if job["kind"] == "telegram_ui":
        from app.telegram_ui import process

        return process(user, payload, job["id"])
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
            if not old or old["base_revision"] == current:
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
                "SELECT m.*,d.channel_id FROM messages m JOIN message_details d ON d.message_id=m.id WHERE m.user_id=? AND m.id=?",
                (user, payload["message_id"]),
            ).fetchone()
            if not m:
                return {"status": "discarded"}
            source = source_owned(c, user, m["source_id"])
            opts = c.execute(
                "SELECT * FROM source_options WHERE source_id=? AND user_id=?", (source["id"], user)
            ).fetchone()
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
                return process(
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
                    reply += f"\n{i}. {task['title'][:120]} — {task['duration_minutes']} мин; до {local_time(task['deadline'], user, zone)}"
                reply += "\nЧасовой пояс: " + zone.key
            if r["proposal_id"]:
                reply += "\n\nПодтвердить: /apply " + r["proposal_id"]
                if source["platform"] == "telegram":
                    from app.telegram_ui import proposal_buttons

                    markup = proposal_buttons(r["proposal_id"])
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
        with db() as c:
            source = source_owned(c, user, payload["source_id"])
            opts = c.execute(
                "SELECT * FROM source_options WHERE source_id=? AND user_id=?", (source["id"], user)
            ).fetchone()
            if (
                not opts
                or not opts["enabled"]
                or payload["channel_id"] not in json.loads(opts["agent_channels"])
                or payload["channel_id"] not in json.loads(source["channels"])
            ):
                return {"status": "discarded"}
        return await send_reply(
            source,
            source_credentials(user, source["id"]),
            payload["channel_id"],
            payload["text"],
            **({"reply_markup": payload["reply_markup"]} if "reply_markup" in payload else {}),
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


async def run_once():
    job = claim()
    if not job:
        return False
    try:
        result = await dispatch(job)
        with db(write=True) as c:
            c.execute(
                "UPDATE jobs SET status='completed',result=?,lease_until=NULL WHERE id=? AND lease_token=?",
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
            c.execute(
                "UPDATE jobs SET status=?,error=?,available_at=?,lease_until=NULL WHERE id=? AND lease_token=?",
                (
                    status,
                    type(error).__name__,
                    time.time() + min(300, 2 ** job["attempts"] * 5),
                    job["id"],
                    job["lease_token"],
                ),
            )
            notify_failure(c, job, error, terminal)
    return True


async def loop(once=False):
    from app.watch import tick

    last_tick = 0
    while True:
        if time.time() - last_tick > 30:
            tick()
            last_tick = time.time()
        did_work = await run_once()
        if once:
            return
        if not did_work:
            await asyncio.sleep(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    asyncio.run(loop(parser.parse_args().once))
