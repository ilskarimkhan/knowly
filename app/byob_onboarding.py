"""Guided Bring-Your-Own-Bot (BYOB) onboarding status, credential storage, and diagnostics."""

from __future__ import annotations

import json
import os
import re
import secrets
from typing import Any

from fastapi import HTTPException

from app import connectors
from app.blocking import run
from app.db import changed, db, revision
from app.privacy import active
from app.runtime import deployment_mode
from app.security import decrypt, encrypt
from app.service import source_owned

_WEBHOOK_SECRET_RE = re.compile(r"^[A-Za-z0-9_-]{32,200}$")


def _safe_json_list(raw: Any) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(x) for x in parsed if isinstance(x, str)]
    except (TypeError, ValueError):
        pass
    return []


def _parse_credentials(ciphertext: str | None) -> tuple[bool, bool, bool, dict[str, Any]]:
    """Inspects stored encrypted credentials without ever returning secret values."""
    if not ciphertext:
        return False, False, False, {}
    try:
        data = json.loads(decrypt(ciphertext))
    except Exception:
        return True, False, False, {}
    if not isinstance(data, dict):
        return True, False, False, {}
    raw_token = str(data.get("bot_token") or "").strip()
    token_ok = False
    if raw_token:
        try:
            connectors.validate_telegram_bot_token(raw_token)
            token_ok = True
        except HTTPException:
            token_ok = False
    raw_secret = str(data.get("webhook_secret") or "").strip()
    secret_ok = bool(_WEBHOOK_SECRET_RE.fullmatch(raw_secret))
    return True, token_ok, secret_ok, data


def build_byob_onboarding_status(c, user: str, source_id: str) -> dict[str, Any]:
    """Builds real-time BYOB guided onboarding progress and diagnostics from DB state."""
    active(c, user)
    source = source_owned(c, user, source_id)
    platform = str(source["platform"])

    options = c.execute(
        "SELECT enabled, agent_channels FROM source_options WHERE source_id=? AND user_id=?",
        (source_id, user),
    ).fetchone()
    secret = c.execute(
        "SELECT ciphertext FROM source_secrets WHERE source_id=? AND user_id=?",
        (source_id, user),
    ).fetchone()
    sched = c.execute(
        "SELECT timezone, slots FROM schedules WHERE user_id=?",
        (user,),
    ).fetchone()
    profile = c.execute(
        "SELECT mode FROM runtime_preferences WHERE user_id=?",
        (user,),
    ).fetchone()
    chats = c.execute(
        "SELECT chat_mode FROM chat_permissions WHERE user_id=? AND platform=?",
        (user, platform),
    ).fetchall()

    source_enabled = bool(options["enabled"]) if options is not None else True
    channels = _safe_json_list(source["channels"])
    agent_channels = _safe_json_list(options["agent_channels"] if options is not None else "[]")
    linked_agents = [ch for ch in agent_channels if ch in channels]
    private_chat_linked = len(linked_agents) > 0

    creds_exist, token_valid, webhook_secret_ok, _ = _parse_credentials(
        secret["ciphertext"] if secret else None
    )

    public_base = os.getenv("KNOWLY_PUBLIC_BASE_URL", "").strip()
    public_base_configured = public_base.startswith("https://")
    webhook_path = f"/hooks/{platform}/{source_id}"
    webhook_url = f"{public_base.rstrip('/')}{webhook_path}" if public_base_configured else ""

    slots = _safe_json_list(sched["slots"] if sched else "[]")
    if sched and not slots:
        try:
            raw_slots = json.loads(sched["slots"])
            slots_ok = isinstance(raw_slots, list) and len(raw_slots) > 0
        except (TypeError, ValueError):
            slots_ok = False
    else:
        slots_ok = bool(sched)
    schedule_configured = bool(sched and slots_ok)
    timezone_name = str(sched["timezone"]) if sched else "Asia/Qyzylorda"

    chats_discovered_count = len(chats)
    chats_active_count = sum(1 for row in chats if row["chat_mode"] != "off")

    offline_mode = (
        deployment_mode() == "local"
        or os.getenv("KNOWLY_OFFLINE") == "1"
        or bool(profile and profile["mode"] == "local")
    )

    steps: list[dict[str, Any]] = [
        {
            "id": "botfather_token",
            "title": "1. Токен бота (@BotFather)",
            "status": "done" if (creds_exist and token_valid) else "action_required",
            "detail": (
                "Токен сохранён в зашифрованном виде и прошёл проверку формата."
                if (creds_exist and token_valid)
                else "Создайте нового бота в @BotFather (/newbot) и сохраните его токен ниже."
            ),
            "diagnostics": (
                []
                if (creds_exist and token_valid)
                else [
                    "Откройте @BotFather в Telegram → /newbot → скопируйте токен вида 123456:ABC..."
                ]
            ),
        },
        {
            "id": "webhook_ready",
            "title": "2. Webhook и HTTPS-адрес",
            "status": (
                "blocked"
                if not source_enabled
                else (
                    "done"
                    if (
                        creds_exist and token_valid and webhook_secret_ok and public_base_configured
                    )
                    else "action_required"
                )
            ),
            "detail": (
                f"Webhook готов: {webhook_url}"
                if (public_base_configured and webhook_secret_ok)
                else f"Маршрут приёма: {webhook_path}"
            ),
            "diagnostics": [
                item
                for item in (
                    None if source_enabled else "Источник отключён — включите его в настройках.",
                    None
                    if public_base_configured
                    else "Не задан публичный HTTPS URL (KNOWLY_PUBLIC_BASE_URL). Для live webhook нужен HTTPS.",
                    None
                    if webhook_secret_ok
                    else "Webhook secret не настроен (будет создан автоматически при сохранении токена).",
                    "Локальный/офлайн режим активен: живая проверка Telegram API отключена."
                    if offline_mode
                    else None,
                )
                if item
            ],
        },
        {
            "id": "private_chat_linked",
            "title": "3. Привязка личного чата с ботом",
            "status": "done" if private_chat_linked else "action_required",
            "detail": (
                f"Личный чат привязан (каналов: {len(linked_agents)})."
                if private_chat_linked
                else "Создайте одноразовый код и отправьте боту команду /start <код> в личных сообщениях."
            ),
            "diagnostics": (
                []
                if private_chat_linked
                else [
                    "Нажмите «Создать код привязки» ниже и отправьте полученную команду своему боту."
                ]
            ),
        },
        {
            "id": "schedule_ready",
            "title": "4. Часовой пояс и учебные окна",
            "status": "done" if schedule_configured else "action_required",
            "detail": (
                f"Часовой пояс {timezone_name}, учебные окна настроены."
                if schedule_configured
                else "Настройте часовой пояс и доступные часы во вкладке «Учебное время»."
            ),
            "diagnostics": (
                []
                if schedule_configured
                else ["Без учебных окон планировщик не сможет размещать подтверждённые задания."]
            ),
        },
        {
            "id": "chat_permissions_ready",
            "title": "5. Права доступа для групповых чатов",
            "status": "done" if chats_discovered_count > 0 else "action_required",
            "detail": (
                f"Обнаружено чатов: {chats_discovered_count}, активных (не Off): {chats_active_count}."
                if chats_discovered_count > 0
                else "Новые чаты по умолчанию имеют режим 🚫 Off — включите нужные в разделе «Права чатов»."
            ),
            "diagnostics": [],
        },
    ]

    ready_for_first_plan = bool(
        source_enabled
        and creds_exist
        and token_valid
        and private_chat_linked
        and schedule_configured
    )

    return {
        "source_id": source_id,
        "platform": platform,
        "source_enabled": source_enabled,
        "credentials_configured": bool(creds_exist and token_valid),
        "token_format_valid": token_valid,
        "webhook_secret_configured": webhook_secret_ok,
        "public_base_configured": public_base_configured,
        "webhook_path": webhook_path,
        "webhook_url": webhook_url,
        "private_chat_linked": private_chat_linked,
        "linked_channels_count": len(linked_agents),
        "schedule_configured": schedule_configured,
        "timezone": timezone_name,
        "chats_discovered_count": chats_discovered_count,
        "chats_active_count": chats_active_count,
        "offline_mode": offline_mode,
        "ready_for_first_plan": ready_for_first_plan,
        "steps": steps,
    }


def save_byob_credentials(
    c,
    user: str,
    source_id: str,
    bot_token: str,
    webhook_secret: str | None = None,
) -> dict[str, Any]:
    """Validates and encrypts BYOB Telegram credentials without returning secrets."""
    revision(c, user)
    source = source_owned(c, user, source_id)
    if source["platform"] != "telegram":
        raise HTTPException(422, "Guided BYOB onboarding currently supports Telegram sources")

    clean_token = connectors.validate_telegram_bot_token(str(bot_token or "").strip())
    if webhook_secret is not None and str(webhook_secret).strip():
        clean_secret = str(webhook_secret).strip()
        if not _WEBHOOK_SECRET_RE.fullmatch(clean_secret):
            raise HTTPException(
                422,
                "webhook_secret must be 32-200 characters matching ^[A-Za-z0-9_-]+$",
            )
    else:
        clean_secret = secrets.token_urlsafe(32)

    ciphertext = encrypt(json.dumps({"bot_token": clean_token, "webhook_secret": clean_secret}))

    from app.telegram_business_binding import revoke_for_source

    revoked = revoke_for_source(c, user, source_id)
    c.execute(
        "INSERT INTO source_secrets VALUES(?,?,?) ON CONFLICT(source_id) DO UPDATE SET ciphertext=excluded.ciphertext",
        (source_id, user, ciphertext),
    )
    if revoked:
        changed(c, user, "telegram_business.revoked", source_id)
    changed(c, user, "source.credentials_updated", source_id)
    return build_byob_onboarding_status(c, user, source_id)


async def verify_byob_webhook(user: str, source_id: str) -> dict[str, Any]:
    """Checks BYOB bot token and webhook status (offline diagnostics or live Telegram check)."""

    def _load():
        with db(read_only=True) as c:
            status_obj = build_byob_onboarding_status(c, user, source_id)
            row = c.execute(
                "SELECT ciphertext FROM source_secrets WHERE source_id=? AND user_id=?",
                (source_id, user),
            ).fetchone()
            creds = {}
            if row and row["ciphertext"]:
                _, _, _, creds = _parse_credentials(row["ciphertext"])
            return status_obj, creds

    status_obj, creds = await run(_load)
    if not status_obj["credentials_configured"]:
        return {
            "ok": False,
            "live_checked": False,
            "token_format_valid": False,
            "webhook_matches": False,
            "expected_webhook_url": status_obj["webhook_url"],
            "diagnostic": "Токен бота не сохранён. Создайте бота в @BotFather и сохраните токен.",
            "onboarding": status_obj,
        }

    if status_obj["offline_mode"]:
        return {
            "ok": False,
            "live_checked": False,
            "offline_mode": True,
            "token_format_valid": status_obj["token_format_valid"],
            "webhook_base_valid": status_obj["public_base_configured"],
            "expected_webhook_url": status_obj["webhook_url"],
            "webhook_matches": False,
            "diagnostic": (
                "Офлайн/локальный режим: формат токена корректен, но живая проверка Telegram API "
                "(getMe/getWebhookInfo) отключена."
            ),
            "onboarding": status_obj,
        }

    token = str(creds.get("bot_token") or "")
    me_res = await connectors.request_json("GET", f"https://api.telegram.org/bot{token}/getMe")
    wh_res = await connectors.request_json(
        "GET", f"https://api.telegram.org/bot{token}/getWebhookInfo"
    )
    me_info = me_res.get("result") or {}
    wh_info = wh_res.get("result") or {}
    actual_url = str(wh_info.get("url") or "")
    expected_url = str(status_obj["webhook_url"] or "")
    webhook_matches = bool(expected_url and actual_url == expected_url)
    last_err = str(wh_info.get("last_error_message") or "")

    return {
        "ok": bool(me_res.get("ok") and webhook_matches and not last_err),
        "live_checked": True,
        "offline_mode": False,
        "token_format_valid": True,
        "bot_username": str(me_info.get("username") or ""),
        "webhook_url": actual_url,
        "expected_webhook_url": expected_url,
        "webhook_matches": webhook_matches,
        "pending_update_count": int(wh_info.get("pending_update_count") or 0),
        "last_error_message": last_err,
        "diagnostic": (
            f"Бот @{me_info.get('username', '')} подключён, webhook активен."
            if webhook_matches and not last_err
            else (
                f"Ошибка webhook: {last_err}"
                if last_err
                else "Токен действителен, но URL webhook не совпадает с ожидаемым HTTPS адресом."
            )
        ),
        "onboarding": status_obj,
    }
