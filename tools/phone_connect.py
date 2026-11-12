"""Interactive setup on the operator's phone; never print credentials."""

import argparse
import asyncio
import json
import os
import secrets
import statistics
import time
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from dotenv import load_dotenv, set_key
from fastapi import HTTPException

PROFILE = Path(".env.phone.cloud")
GROQ_MODEL = "openai/gpt-oss-20b"
SESSION = Path("work/phone-session.json")
TELEGRAM_LINK = Path("work/phone-telegram.json")


def save(values):
    PROFILE.chmod(0o600)
    for key, value in values.items():
        set_key(str(PROFILE), key, value)
        os.environ[key] = value


def supabase_origin():
    url = os.getenv("SUPABASE_URL", "").rstrip("/")
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or not parsed.hostname.endswith(".supabase.co")
        or parsed.username
        or parsed.password
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.port not in (None, 443)
    ):
        raise ValueError("Expected hosted Supabase origin")
    return url


async def storage():
    from app.documents import delete_original, original, store_original

    url = supabase_origin()
    if (
        os.getenv("KNOWLY_NODE_ROLE") != "server"
        or os.getenv("KNOWLY_STORAGE") != "supabase"
        or os.getenv("KNOWLY_MODE") != "cloud"
    ):
        raise ValueError("Expected server/cloud/Supabase profile")
    key = input("Supabase Secret key (sb_secret_...): ").strip()
    if not key.startswith("sb_secret_"):
        raise ValueError("Expected modern secret key")
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(
            url + "/storage/v1/bucket/knowly-private", headers={"apikey": key}
        )
        response.raise_for_status()
        bucket = response.json()
        if bucket.get("public") is not False or bucket.get("id") != "knowly-private":
            raise ValueError("Private bucket required")
    save({"SUPABASE_SECRET_KEY": key})
    user, document = str(uuid4()), str(uuid4())
    content = b"Knowly synthetic storage connectivity check."
    await store_original(user, document, "txt", content)
    print("Storage upload: OK")
    try:
        if await original(user, document, "txt") != content:
            raise ValueError("Downloaded bytes differ")
        print("Storage download: OK")
    finally:
        await delete_original(user, document, "txt")
        print("Storage cleanup: OK")


async def groq():
    key = input("Groq API key: ").strip()
    if not key:
        raise ValueError("Empty key")
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": "Bearer " + key},
        )
        response.raise_for_status()
        if GROQ_MODEL not in {m["id"] for m in response.json()["data"]}:
            raise ValueError("Configured model unavailable")
    save(
        {
            "GROQ_API_KEY": key,
            "GROQ_MODEL": GROQ_MODEL,
            "KNOWLY_CLOUD_PROVIDER": "groq",
            "KNOWLY_EXTRACT_PROVIDER": "groq",
            "KNOWLY_AI_DAILY_CALLS": "20",
        }
    )
    print("Groq key and model list: OK")
    print("Model: " + GROQ_MODEL)
    print("No inference request sent; user permission still required.")


async def login(client):
    url = supabase_origin()
    headers = {"apikey": os.environ["SUPABASE_PUBLISHABLE_KEY"]}
    session = {}
    if SESSION.exists():
        session = json.loads(SESSION.read_text())
    if session.get("access_token") and session.get("expires_at", 0) > time.time() + 60:
        check = await client.get(
            url + "/auth/v1/user",
            headers={**headers, "Authorization": "Bearer " + session["access_token"]},
        )
        if check.status_code == 200:
            return session["access_token"]
        if check.status_code != 401:
            check.raise_for_status()
    response = None
    if session.get("refresh_token"):
        response = await client.post(
            url + "/auth/v1/token",
            params={"grant_type": "refresh_token"},
            headers=headers,
            json={"refresh_token": session["refresh_token"]},
        )
        if response.status_code not in (200, 400, 401):
            response.raise_for_status()
    if response is None or response.status_code != 200:
        print("Войди в тестовый аккаунт Knowly (не в панель Supabase).")
        email = input("Email: ").strip()
        password = input("Пароль (ввод виден): ")
        response = await client.post(
            url + "/auth/v1/token",
            params={"grant_type": "password"},
            headers=headers,
            json={"email": email, "password": password},
        )
    response.raise_for_status()
    data = response.json()
    session = {
        "access_token": data["access_token"],
        "refresh_token": data["refresh_token"],
        "expires_at": int(time.time()) + data["expires_in"],
    }
    SESSION.parent.mkdir(exist_ok=True)
    fd = os.open(SESSION, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    if hasattr(os, "fchmod"):
        os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w") as file:
        json.dump(session, file)
    return session["access_token"]


async def chat_check(client):
    api = "http://127.0.0.1:8000"
    response = await client.get(api + "/health")
    response.raise_for_status()
    token = await login(client)
    headers = {"Authorization": "Bearer " + token}
    response = await client.get(api + "/api/capabilities", headers=headers)
    response.raise_for_status()
    capabilities = response.json()
    if (
        capabilities.get("auth") != "supabase"
        or capabilities.get("database") != "postgresql"
        or capabilities.get("mode") == "local"
        or not capabilities.get("ai", {}).get("groq")
    ):
        raise SystemExit(
            "Перезапусти API с .env.phone.cloud: Supabase и Groq должны быть включены."
        )
    if input("Тестовый аккаунт принадлежит взрослому 18+? [да/нет]: ").strip().lower() != "да":
        print("Проверка отменена; разрешение не выдано.")
        return
    country = input("Код страны пользователя (например KZ, US, RU): ").strip().upper()
    if len(country) != 2 or not country.isascii() or not country.isalpha():
        raise SystemExit("Введи двухбуквенный код своей страны.")
    print("Groq получит тестовую фразу и контекст аккаунта: задачи, план и последние ответы.")
    print("Разрешение только для чата, на 1 час; проверка использует квоту Groq.")
    if input("Разрешить отправку? [да/нет]: ").strip().lower() != "да":
        print("Проверка отменена; разрешение не выдано.")
        return
    response = await client.put(
        api + "/api/runtime/preferences",
        headers=headers,
        json={"mode": "cloud", "age_group": "adult", "country": country},
    )
    response.raise_for_status()
    response = await client.post(
        api + "/api/runtime/cloud-consent",
        headers=headers,
        json={
            "provider": "groq",
            "purposes": ["chat"],
            "expires_in_seconds": 3600,
            "acknowledged_external_processing": True,
        },
    )
    response.raise_for_status()
    print("Отправляю тестовый запрос…")
    response = await client.post(
        api + "/api/agent/chat",
        headers=headers,
        json={
            "text": "Привет! Коротко представься и скажи, чем поможешь с учёбой. Не предлагай изменений задач.",
            "provider": "groq",
            "request_id": "phone-check:" + str(uuid4()),
        },
        timeout=90,
    )
    response.raise_for_status()
    print("Ответ агента: " + response.json()["reply"])
    print("Agent chat: OK")


async def chat():
    async with httpx.AsyncClient(timeout=30) as client:
        await chat_check(client)


async def document_consent():
    print("Разрешение на 1 час: Groq будет обрабатывать тексты чата и присланных документов,")
    print(
        "задачи, план и последние ответы аккаунта. Только извлечение задач и чат; без embeddings."
    )
    if input("Разрешить? [да/нет]: ").strip().lower() != "да":
        print("Разрешение не выдано.")
        return
    async with httpx.AsyncClient(timeout=30) as client:
        token = await login(client)
        response = await client.post(
            "http://127.0.0.1:8000/api/runtime/cloud-consent",
            headers={"Authorization": "Bearer " + token},
            json={
                "provider": "groq",
                "purposes": ["chat", "extraction"],
                "expires_in_seconds": 3600,
                "acknowledged_external_processing": True,
            },
        )
        response.raise_for_status()
    print("Document consent: OK (1 час)")


async def telegram_check(client):
    api = "http://127.0.0.1:8000"
    public = input("HTTPS-адрес туннеля (без /health): ").strip().rstrip("/")
    parsed = urlsplit(public)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or not parsed.hostname.endswith(".trycloudflare.com")
        or parsed.username
        or parsed.password
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.port not in (None, 443)
    ):
        raise SystemExit("Нужен HTTPS-адрес текущего Quick Tunnel без пути.")
    health = await client.get(public + "/health")
    health.raise_for_status()
    if health.json().get("status") != "ok":
        raise SystemExit("Туннель не отвечает как Knowly API.")
    headers = {"Authorization": "Bearer " + await login(client)}
    response = await client.get(api + "/api/capabilities", headers=headers)
    response.raise_for_status()
    capabilities = response.json()
    if (
        capabilities.get("auth") != "supabase"
        or capabilities.get("database") != "postgresql"
        or capabilities.get("mode") == "local"
    ):
        raise SystemExit("Запусти API с .env.phone.cloud.")
    token = input("Токен твоего бота от BotFather (ввод виден): ").strip()
    number, separator, secret = token.partition(":")
    if (
        not separator
        or not number.isdigit()
        or not secret
        or any(
            ch not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"
            for ch in secret
        )
    ):
        raise SystemExit("Нужен полный токен бота от BotFather.")
    bot_api = "https://api.telegram.org/bot" + token

    async def telegram_request(method, **kwargs):
        result = await client.post(bot_api + "/" + method, **kwargs)
        result.raise_for_status()
        payload = result.json()
        if payload.get("ok") is not True:
            raise SystemExit("Telegram отклонил запрос " + method + ".")
        return payload["result"]

    bot = await telegram_request("getMe")
    webhook = await telegram_request("getWebhookInfo")
    response = await client.get(api + "/api/sources", headers=headers)
    response.raise_for_status()
    owned = {s["id"] for s in response.json() if s["platform"] == "telegram"}
    source_id = None
    if TELEGRAM_LINK.exists():
        link = json.loads(TELEGRAM_LINK.read_text())
        if link.get("bot_id") == bot["id"] and link.get("source_id") in owned:
            source_id = link["source_id"]
    old_url = webhook.get("url", "")
    if old_url:
        old_path = urlsplit(old_url).path
        prefix = "/hooks/telegram/"
        old_source = old_path.removeprefix(prefix)
        if old_path.startswith(prefix) and old_source in owned:
            source_id = old_source
        else:
            raise SystemExit(
                "У бота уже настроен другой webhook. Создай отдельного тестового бота."
            )
    if not source_id:
        response = await client.post(
            api + "/api/sources",
            headers=headers,
            json={"platform": "telegram", "allowed_channels": []},
        )
        response.raise_for_status()
        source_id = response.json()["id"]
    TELEGRAM_LINK.parent.mkdir(exist_ok=True)
    fd = os.open(TELEGRAM_LINK, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    if hasattr(os, "fchmod"):
        os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w") as file:
        json.dump({"bot_id": bot["id"], "source_id": source_id}, file)
    webhook_secret = secrets.token_urlsafe(32)
    response = await client.put(
        api + "/api/sources/" + source_id + "/credentials",
        headers=headers,
        json={"bot_token": token, "webhook_secret": webhook_secret},
    )
    response.raise_for_status()
    # Register directly from the phone so the running API need not restart for a new URL.
    await telegram_request(
        "setWebhook",
        json={
            "url": public + "/hooks/telegram/" + source_id,
            "secret_token": webhook_secret,
            "allowed_updates": [
                "message",
                "edited_message",
                "channel_post",
                "edited_channel_post",
                "callback_query",
            ],
        },
    )
    await telegram_request(
        "setChatMenuButton",
        json={
            "menu_button": {
                "type": "web_app",
                "text": "Knowly",
                "web_app": {"url": public + "/mini/" + source_id},
            }
        },
    )
    from app.connectors import TELEGRAM_COMMANDS

    await telegram_request("setMyCommands", json={"commands": TELEGRAM_COMMANDS})
    save({"KNOWLY_PUBLIC_BASE_URL": public})
    response = await client.post(api + "/api/sources/" + source_id + "/link-code", headers=headers)
    response.raise_for_status()
    print("Telegram webhook: OK")
    print("Открой своего бота @" + bot["username"] + " и отправь ему команду в течение 10 минут:")
    print(response.json()["command"])
    print("Затем отправь: Привет! Чем ты можешь помочь?")
    print("Для ответа должны работать API, worker и туннель; разрешение Groq должно быть активно.")
    print("Код привязки, токен бота и пароли не отправляй в чат поддержки.")


async def telegram():
    async with httpx.AsyncClient(timeout=30) as client:
        await telegram_check(client)


async def telegram_ui():
    async with httpx.AsyncClient(timeout=30) as client:
        health = await client.get("http://127.0.0.1:8000/health")
        health.raise_for_status()
        if not health.json().get("features", {}).get("telegram_ui"):
            raise SystemExit("На порту 8000 старый API. Останови его и запусти обновлённый код.")
        public = os.getenv("KNOWLY_PUBLIC_BASE_URL", "").rstrip("/")
        if not public.startswith("https://"):
            raise SystemExit(
                "Сначала настрой текущий туннель: python -m tools.phone_connect telegram"
            )
        public_health = await client.get(public + "/health")
        public_health.raise_for_status()
        if not public_health.json().get("features", {}).get("telegram_ui"):
            raise SystemExit("Туннель ведёт на старый API. Проверь адрес и перезапуск сервера.")
        token = await login(client)
        headers = {"Authorization": "Bearer " + token}
        sources = await client.get("http://127.0.0.1:8000/api/sources", headers=headers)
        sources.raise_for_status()
        owned = {s["id"] for s in sources.json() if s["platform"] == "telegram" and s["enabled"]}
        cached = json.loads(TELEGRAM_LINK.read_text()) if TELEGRAM_LINK.exists() else {}
        source = cached.get("source_id")
        if source not in owned:
            if len(owned) != 1:
                raise SystemExit("Выбери бота через python -m tools.phone_connect telegram")
            source = next(iter(owned))
        response = await client.post(
            f"http://127.0.0.1:8000/api/sources/{source}/register", headers=headers
        )
        response.raise_for_status()
    print("Telegram UI: OK")
    print("Отправь своему боту /menu. API, worker и текущий туннель должны работать.")


async def speed():
    print("Проверка скорости API: без запросов к ИИ и без изменения задач и расписания.")
    async with httpx.AsyncClient(timeout=30) as client:
        token = await login(client)
        headers = {"Authorization": "Bearer " + token}
        for path, label in (
            ("/health", "Health"),
            ("/api/tasks", "Задачи"),
            ("/api/plan/today", "План"),
            ("/api/documents", "Документы"),
        ):
            samples = []
            for _ in range(5):
                started = time.perf_counter()
                response = await client.get(
                    "http://127.0.0.1:8000" + path, headers=headers if path != "/health" else {}
                )
                if path == "/api/plan/today" and response.status_code == 409:
                    print("План: сначала настройте расписание.")
                    break
                response.raise_for_status()
                samples.append((time.perf_counter() - started) * 1000)
            if samples:
                print(
                    f"{label}: median={statistics.median(samples):.0f} ms, max={max(samples):.0f} ms, n={len(samples)}"
                )
    print("Для задержек очереди/вычисления смотри wait_ms и run_ms в сессии worker.")


async def telegram_speed():
    print("Реальные замеры последних нажатий Telegram. Без ИИ и отправки сообщений боту.")
    async with httpx.AsyncClient(timeout=30) as client:
        health = await client.get("http://127.0.0.1:8000/health")
        health.raise_for_status()
        if not health.json().get("features", {}).get("telegram_batched_reads"):
            raise SystemExit("На порту 8000 старый API. Обнови код и перезапусти API и worker.")
        token = await login(client)
        response = await client.get(
            "http://127.0.0.1:8000/api/runtime/telegram-latency",
            headers={"Authorization": "Bearer " + token},
        )
        response.raise_for_status()
        samples = response.json()["samples"]
    if not samples:
        print("Замеров пока нет. Нажми в боте: Меню → Задачи → карточка → К списку → Настройки.")
        print("Затем повтори эту команду. Данные хранятся в памяти API не более 10 минут.")
        return
    for view in dict.fromkeys(row["view"] for row in samples):
        rows = [row for row in samples if row["view"] == view]
        values = []
        for field, label in (
            ("source_ms", "webhook/БД"),
            ("render_ms", "экран/БД"),
            ("access_ms", "проверка доступа"),
            ("delivery_ms", "доставка+проверка режима"),
            ("ack_ms", "снятие индикатора"),
            ("total_ms", "всего в API"),
        ):
            measured = [r[field] for r in rows if field in r]
            if measured:
                values.append(f"{label}={statistics.median(measured):.0f} мс")
        print(f"{view} (n={len(rows)}): " + "; ".join(values))
    print(
        "Индикатор обрабатывается параллельно. Замеры API не включают путь Telegram → туннель → телефон до webhook и отображение в клиенте."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "service",
        choices=(
            "storage",
            "groq",
            "chat",
            "telegram",
            "document-consent",
            "telegram-ui",
            "speed",
            "telegram-speed",
        ),
    )
    args = parser.parse_args()
    if not PROFILE.is_file():
        raise SystemExit("Run from the repository root with .env.phone.cloud present.")
    load_dotenv(PROFILE, override=True)
    print("Input is visible on this phone. Do not share screenshots or keys.")
    try:
        asyncio.run(
            {
                "storage": storage,
                "groq": groq,
                "chat": chat,
                "telegram": telegram,
                "document-consent": document_consent,
                "telegram-ui": telegram_ui,
                "speed": speed,
                "telegram-speed": telegram_speed,
            }[args.service]()
        )
    except httpx.HTTPStatusError as error:
        if error.request.url.host == "api.telegram.org":
            # Telegram tokens are part of request paths; never include this URL in diagnostics.
            raise SystemExit("Telegram HTTP status: " + str(error.response.status_code)) from None
        raise SystemExit(
            "HTTP status: " + str(error.response.status_code) + " Path: " + error.request.url.path
        ) from None
    except HTTPException as error:
        raise SystemExit("Storage HTTP status: " + str(error.status_code)) from None
    except (httpx.HTTPError, ValueError, KeyError, OSError) as error:
        raise SystemExit("Setup failed: " + type(error).__name__) from None


if __name__ == "__main__":
    main()
