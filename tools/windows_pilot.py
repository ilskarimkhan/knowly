"""Isolated laptop pilot. Credentials remain in a local, ignored profile."""

import argparse
import getpass
import hashlib
import os
import secrets
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet
from dotenv import dotenv_values, set_key

PROFILE = Path(".env.windows-pilot")
DB = "work/windows-pilot/knowly.db"


def environment():
    if not PROFILE.is_file():
        raise ValueError("Сначала выполните setup.")
    values = dotenv_values(PROFILE)
    required = ("KNOWLY_ENCRYPTION_KEY", "KNOWLY_PILOT_TOKEN", "GROQ_API_KEY")
    if any(not values.get(key) for key in required):
        raise ValueError("Профиль неполон; проверьте .env.windows-pilot.")
    env = os.environ.copy()
    env.update({key: value for key, value in values.items() if value is not None})
    env.update(
        DATABASE_URL="",
        KNOWLY_NODE_ROLE="server",
        KNOWLY_MODE="cloud",
        KNOWLY_AUTH_MODE="local",
        KNOWLY_STORAGE="local",
        KNOWLY_DB=DB,
        KNOWLY_SQLITE_CIPHER="sqlite",
        KNOWLY_OFFLINE="0",
    )
    return env


def setup():
    if PROFILE.exists():
        raise ValueError("Профиль уже существует и не будет перезаписан.")
    if Path(DB).exists():
        with closing(
            sqlite3.connect(Path(DB).resolve().as_uri() + "?mode=ro", uri=True)
        ) as connection:
            for table in ("users", "sources", "tasks"):
                if connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]:
                    raise ValueError("Тестовая база не пуста. Данные не изменены.")
    print("Groq получит сообщения и документы при действующем разрешении.")
    key = getpass.getpass("Ключ Groq (скрытый ввод): ").strip()
    if not key:
        raise ValueError("Ключ Groq не введён.")
    if (
        input("Подтверждаете облачную обработку тестовых данных на 1 час? (да): ").strip().lower()
        != "да"
    ):
        raise ValueError("Разрешение не получено.")
    token = secrets.token_urlsafe(32)
    PROFILE.touch(mode=0o600, exist_ok=False)
    for name, value in {
        "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "KNOWLY_PILOT_TOKEN": token,
        "GROQ_API_KEY": key,
        "GROQ_MODEL": "openai/gpt-oss-20b",
        "KNOWLY_CLOUD_PROVIDER": "groq",
        "KNOWLY_EXTRACT_PROVIDER": "groq",
    }.items():
        set_key(str(PROFILE), name, value)
    os.environ.update(environment())
    from app.db import db

    with db(write=True) as c:
        c.execute(
            "INSERT INTO users VALUES(?,?)",
            (str(uuid4()), hashlib.sha256(token.encode()).hexdigest()),
        )
    print("Профиль и тестовый аккаунт созданы. Храните .env.windows-pilot в тайне.")


def ensure_business_schema(path):
    # The Windows pilot is always the isolated SQLite profile. Apply only this
    # additive table before the read-only schema guard; do not recreate other
    # missing tables or open/create an unexpected database.
    from app.telegram_business_schema import SCHEMA as business_schema
    from app.voice_settings_schema import SCHEMA as voice_schema

    target = Path(path).resolve()
    with closing(sqlite3.connect(target.as_uri() + "?mode=rw", uri=True)) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.executescript(business_schema)
        connection.executescript(voice_schema)


def run():
    env = environment()
    ensure_business_schema(DB)
    public = input("HTTPS-адрес текущего туннеля: ").strip().rstrip("/")
    validate_tunnel(public)
    env["KNOWLY_PUBLIC_BASE_URL"] = public
    commands = [
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"],
        [sys.executable, "-m", "app.worker"],
    ]
    processes = []
    try:
        for command in commands:
            processes.append(subprocess.Popen(command, env=env))
        while all(process.poll() is None for process in processes):
            try:
                processes[0].wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
        print("Один из процессов завершился; останавливаем остальные.")
    except KeyboardInterrupt:
        print("Остановка Knowly.")
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def validate_tunnel(public):
    url = urlsplit(public)
    if (
        url.scheme != "https"
        or not url.hostname
        or not url.hostname.endswith(".trycloudflare.com")
        or url.username
        or url.password
        or url.path
        or url.query
        or url.fragment
        or url.port not in (None, 443)
    ):
        raise ValueError("Нужен полный адрес Quick Tunnel без пути.")


def connect():
    env = environment()
    public = input("HTTPS-адрес текущего туннеля: ").strip().rstrip("/")
    validate_tunnel(public)
    bot = getpass.getpass("Токен существующего бота (скрытый ввод): ").strip()
    from app.connectors import validate_telegram_bot_token

    bot = validate_telegram_bot_token(bot)
    headers = {"Authorization": "Bearer " + env["KNOWLY_PILOT_TOKEN"]}
    with httpx.Client(timeout=20, follow_redirects=False) as client:

        def request(method, url, **kwargs):
            response = client.request(method, url, **kwargs)
            response.raise_for_status()
            return response.json()

        if request("GET", public + "/health").get("status") != "ok":
            raise ValueError("Туннель не отвечает как Knowly.")
        api = "http://127.0.0.1:8000"
        capabilities = request("GET", api + "/api/capabilities", headers=headers)
        if capabilities.get("database") != "sqlite" or capabilities.get("auth") != "local":
            raise ValueError("API не соответствует изолированному тестовому профилю.")
        telegram = "https://api.telegram.org/bot" + bot + "/"
        info = request("GET", telegram + "getMe")
        if not info.get("ok"):
            raise ValueError("Telegram не принял токен.")
        request(
            "PUT",
            api + "/api/runtime/preferences",
            headers=headers,
            json={"mode": "cloud", "age_group": "adult", "country": "KZ"},
        )
        request(
            "POST",
            api + "/api/runtime/cloud-consent",
            headers=headers,
            json={
                "provider": "groq",
                "purposes": ["chat", "extraction"],
                "expires_in_seconds": 3600,
                "acknowledged_external_processing": True,
            },
        )
        source = request(
            "POST",
            api + "/api/sources",
            headers=headers,
            json={"platform": "telegram", "allowed_channels": []},
        )["id"]
        secret = secrets.token_urlsafe(32)
        request(
            "PUT",
            api + f"/api/sources/{source}/credentials",
            headers=headers,
            json={"bot_token": bot, "webhook_secret": secret},
        )
        link = request("POST", api + f"/api/sources/{source}/link-code", headers=headers)["command"]
        result = request(
            "POST",
            telegram + "setWebhook",
            json={
                "url": public + "/hooks/telegram/" + source,
                "secret_token": secret,
                "allowed_updates": [
                    "message",
                    "edited_message",
                    "channel_post",
                    "edited_channel_post",
                    "callback_query",
                ],
            },
        )
        if not result.get("ok"):
            raise ValueError("Telegram не установил webhook.")
        menu = request(
            "POST",
            telegram + "setChatMenuButton",
            json={
                "menu_button": {
                    "type": "web_app",
                    "text": "Knowly",
                    "web_app": {"url": public + "/mini/" + source},
                }
            },
        )
        if not menu.get("ok"):
            raise ValueError("Webhook установлен, но меню Telegram не настроено.")
    print("Webhook установлен. Отправьте боту эту команду в течение 10 минут:")
    print(link)
    print("Не отправляйте команду привязки другим людям.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("setup", "run", "connect"))
    args = parser.parse_args()
    try:
        {"setup": setup, "run": run, "connect": connect}[args.command]()
    except (ValueError, httpx.HTTPError) as error:
        # HTTP errors may contain Telegram's token in the URL.
        print(
            "Ошибка настройки:",
            type(error).__name__ if isinstance(error, httpx.HTTPError) else str(error),
            file=sys.stderr,
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
