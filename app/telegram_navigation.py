"""Immediate Telegram screens; durable domain changes remain in the worker."""

import asyncio
import logging
import time

from fastapi import HTTPException

from app.blocking import run
from app.db import db
from app.outbound import OutboundDeferred, OutputDiscarded, output_guard
from app.telegram_reads import ACCESS, ReadFrame

_screens = {}  # In-flight screens only, bounded by the API ingress concurrency guard.
_metrics = logging.getLogger("knowly.performance")


def row_allowed(row, channel):
    import json
    import os

    from app.runtime import deployment_mode

    if deployment_mode() == "local" or os.getenv("KNOWLY_OFFLINE") == "1":
        return False
    return bool(
        row
        and row["enabled"]
        and not row["erasing"]
        and row["mode"] != "local"
        and channel in json.loads(row["channels"])
        and channel in json.loads(row["agent_channels"])
    )


def access(c, user, source, channel):
    return row_allowed(c.execute(ACCESS, (source, user)).fetchone(), channel)


def allowed(user, source, channel):
    with db(read_only=True) as c:
        return access(c, user, source, channel)


def screen(user, source, channel, action):
    from app.telegram_ui import button, draft_card, inline, render

    try:
        from app.telegram_review import handle as review_handle
        from app.telegram_review import navigation as review_navigation

        if review_navigation(action):
            return review_handle(user, action, (source, channel))
        from app.telegram_sessions import handle as session_handle
        from app.telegram_sessions import recognizes as session_action

        if session_action(action):
            return session_handle(user, action, (source, channel))
        from app.telegram_study import handle as study_handle
        from app.telegram_study import recognizes as study_action

        if study_action(action):
            return study_handle(user, action, (source, channel))
        from app.telegram_study_notes import handle as flashcard_handle
        from app.telegram_study_notes import recognizes as flashcard_action

        if flashcard_action(action):
            return flashcard_handle(user, action, (source, channel))
        from app.telegram_format_actions import handle as format_handle
        from app.telegram_format_actions import recognizes as format_action

        if format_action(action):
            return format_handle(user, action, (source, channel))
        if action.startswith("p:"):
            from app.telegram_proposals import handle

            return handle(user, action, (source, channel))
        if action.startswith("mv:") or action == "last":
            from app.telegram_task_actions import handle

            return handle(user, action, (source, channel))
        if action == "schedule" or action.startswith("sc:"):
            from app.telegram_schedule import handle

            return handle(user, action, (source, channel))
        if action.startswith("h:"):
            from app.telegram_presets import handle

            return handle(user, action, (source, channel))
        if action == "calendar":
            with db(read_only=True) as c:
                if not access(c, user, source, channel):
                    return None
                return render(user, action, connection=c)
        if action not in ("today", "week") and not action.startswith("e:"):
            with db(read_only=True) as c:
                frame = ReadFrame(c, user, source, action)
            if not access(frame, user, source, channel):
                return None
            return render(user, action, connection=frame)
        with db(write=action in ("today", "week")) as c:
            if not access(c, user, source, channel):
                return None
            if action.startswith("e:"):
                _, index, ident = action.split(":")
                return draft_card(user, ident, int(index), connection=c)
            return render(user, action, connection=c)
    except HTTPException as error:
        if error.status_code not in (404, 409, 422) and not (
            error.status_code == 403
            and action.startswith(("st:", "sr:", "sj:", "s:", "sm:", "la:", "lq:"))
        ):
            raise
        return (
            "Запись недоступна или данные изменились. Проверьте доступ к источникам и откройте актуальный список.",
            inline([button("📋 Задачи", "tasks"), button("🏠 Меню", "menu")]),
        )


async def open_screen(source, credentials, channel, message_id, action, timings=None):
    from app.connectors import edit_telegram_message
    from app.telegram_ui import DraftScreen, delivery_allowed

    started = time.monotonic()
    user = source["user_id"]
    key = (asyncio.get_running_loop(), user, source["id"], channel, message_id)
    state = _screens.setdefault(key, {"lock": asyncio.Lock(), "version": 0, "pending": 0})
    state["version"] += 1
    version = state["version"]
    state["pending"] += 1
    timings = timings if timings is not None else {}
    try:
        mark = time.perf_counter()
        view = await run(screen, user, source["id"], channel, action)
        timings["render_ms"] = (time.perf_counter() - mark) * 1000
        if view is None:
            return {"status": "discarded"}
        async with state["lock"]:
            if version != state["version"]:
                return {"status": "superseded"}
            # Revocation/erasure can commit while rendering; recheck before delivery.
            mark = time.perf_counter()
            if not await run(allowed, user, source["id"], channel):
                return {"status": "discarded"}
            if isinstance(view, DraftScreen) and not await run(delivery_allowed, user, view):
                return {"status": "discarded"}
            timings["access_ms"] = (time.perf_counter() - mark) * 1000
            mark = time.perf_counter()

            def fresh():
                import json

                from app.security import decrypt

                if version != state["version"]:
                    return False
                with db(read_only=True) as c:
                    if not access(c, user, source["id"], channel) or (
                        isinstance(view, DraftScreen) and not delivery_allowed(user, view, c)
                    ):
                        return False
                    row = c.execute(
                        "SELECT ciphertext FROM source_secrets WHERE source_id=? AND user_id=?",
                        (source["id"], user),
                    ).fetchone()
                    return bool(row) and json.loads(decrypt(row["ciphertext"])) == credentials

            for attempt in range(3):
                if version != state["version"]:
                    return {"status": "superseded"}
                try:
                    with output_guard(fresh):
                        result = await edit_telegram_message(
                            source, credentials, channel, message_id, view[0], view[1]
                        )
                    break
                except OutputDiscarded:
                    return {"status": "superseded" if version != state["version"] else "discarded"}
                except OutboundDeferred as error:
                    # Only short, definitely-unsent local contention is safe to
                    # retry. Provider 429s and longer cooldowns remain visible.
                    if error.charge_attempt or error.retry_after > 0.15 or attempt == 2:
                        return {"status": "rate_limited", "retry_after": error.retry_after}
                    await asyncio.sleep(error.retry_after)
            timings["delivery_ms"] = (time.perf_counter() - mark) * 1000
            return result
    finally:
        state["pending"] -= 1
        if not state["pending"]:
            _screens.pop(key, None)
        _metrics.info(
            "telegram_navigation view=%s run_ms=%d",
            action.partition(":")[0],
            int((time.monotonic() - started) * 1000),
        )
