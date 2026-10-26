"""Immediate Telegram screens; durable domain changes remain in the worker."""

import asyncio
import logging
import time

from fastapi import HTTPException

from app.db import db

_screens = {}  # In-flight screens only, bounded by the API ingress concurrency guard.
_metrics = logging.getLogger("knowly.performance")


def access(c, user, source, channel):
    import json
    import os

    from app.runtime import deployment_mode

    if deployment_mode() == "local" or os.getenv("KNOWLY_OFFLINE") == "1":
        return False
    row = c.execute(
        "SELECT s.channels,o.agent_channels,o.enabled,r.mode,e.user_id AS erasing FROM sources s JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id LEFT JOIN runtime_preferences r ON r.user_id=s.user_id LEFT JOIN account_erasure e ON e.user_id=s.user_id WHERE s.id=? AND s.user_id=? AND s.platform='telegram'",
        (source, user),
    ).fetchone()
    return bool(
        row
        and row["enabled"]
        and not row["erasing"]
        and row["mode"] != "local"
        and channel in json.loads(row["channels"])
        and channel in json.loads(row["agent_channels"])
    )


def allowed(user, source, channel):
    with db() as c:
        return access(c, user, source, channel)


def screen(user, source, channel, action):
    from app.telegram_ui import button, draft_card, inline, render

    try:
        with db(write=action in ("today", "week")) as c:
            if not access(c, user, source, channel):
                return None
            if action.startswith("e:"):
                _, index, ident = action.split(":")
                return draft_card(user, ident, int(index), connection=c)
            return render(user, action, connection=c)
    except HTTPException as error:
        if error.status_code not in (404, 409, 422):
            raise
        return (
            "Запись недоступна или предложение изменилось. Откройте актуальный список.",
            inline([button("📋 Задачи", "tasks"), button("🏠 Меню", "menu")]),
        )


async def open_screen(source, credentials, channel, message_id, action):
    from app.connectors import edit_telegram_message

    started = time.monotonic()
    user = source["user_id"]
    key = (asyncio.get_running_loop(), user, source["id"], channel, message_id)
    state = _screens.setdefault(key, {"lock": asyncio.Lock(), "version": 0, "pending": 0})
    state["version"] += 1
    version = state["version"]
    state["pending"] += 1
    try:
        view = await asyncio.to_thread(screen, user, source["id"], channel, action)
        if view is None:
            return {"status": "discarded"}
        async with state["lock"]:
            if version != state["version"]:
                return {"status": "superseded"}
            # Revocation/erasure can commit while rendering; recheck before delivery.
            if not await asyncio.to_thread(allowed, user, source["id"], channel):
                return {"status": "discarded"}
            return await edit_telegram_message(
                source, credentials, channel, message_id, view[0], view[1]
            )
    finally:
        state["pending"] -= 1
        if not state["pending"]:
            _screens.pop(key, None)
        _metrics.info(
            "telegram_navigation view=%s run_ms=%d",
            action.partition(":")[0],
            int((time.monotonic() - started) * 1000),
        )
