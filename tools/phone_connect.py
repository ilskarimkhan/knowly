"""Interactive setup on the operator's phone; never print credentials."""

import argparse
import asyncio
import os
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from dotenv import load_dotenv, set_key
from fastapi import HTTPException

PROFILE = Path(".env.phone.cloud")
GROQ_MODEL = "openai/gpt-oss-20b"


def save(values):
    PROFILE.chmod(0o600)
    for key, value in values.items():
        set_key(str(PROFILE), key, value)
        os.environ[key] = value


async def storage():
    from app.documents import delete_original, original, store_original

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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("service", choices=("storage", "groq"))
    args = parser.parse_args()
    if not PROFILE.is_file():
        raise SystemExit("Run from the repository root with .env.phone.cloud present.")
    load_dotenv(PROFILE, override=True)
    print("Input is visible on this phone. Do not share screenshots or keys.")
    try:
        asyncio.run(storage() if args.service == "storage" else groq())
    except httpx.HTTPStatusError as error:
        raise SystemExit("Provider HTTP status: " + str(error.response.status_code)) from None
    except HTTPException as error:
        raise SystemExit("Storage HTTP status: " + str(error.status_code)) from None
    except (httpx.HTTPError, ValueError, KeyError, OSError) as error:
        raise SystemExit("Setup failed: " + type(error).__name__) from None


if __name__ == "__main__":
    main()
