"""Interactive setup on the operator's phone; never print credentials."""

import argparse
import asyncio
import json
import os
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
        raise SystemExit("Перезапусти API с .env.phone.cloud: Supabase и Groq должны быть включены.")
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("service", choices=("storage", "groq", "chat"))
    args = parser.parse_args()
    if not PROFILE.is_file():
        raise SystemExit("Run from the repository root with .env.phone.cloud present.")
    load_dotenv(PROFILE, override=True)
    print("Input is visible on this phone. Do not share screenshots or keys.")
    try:
        asyncio.run({"storage": storage, "groq": groq, "chat": chat}[args.service]())
    except httpx.HTTPStatusError as error:
        raise SystemExit(
            "HTTP status: " + str(error.response.status_code) + " Path: " + error.request.url.path
        ) from None
    except HTTPException as error:
        raise SystemExit("Storage HTTP status: " + str(error.status_code)) from None
    except (httpx.HTTPError, ValueError, KeyError, OSError) as error:
        raise SystemExit("Setup failed: " + type(error).__name__) from None


if __name__ == "__main__":
    main()
