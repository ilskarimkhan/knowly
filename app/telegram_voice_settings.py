"""Owner-scoped, versioned preferences for optional Telegram audio replies."""

from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import Field

from app.db import changed, db, revision
from app.models import Model
from app.service import source_owned


class VoiceReplySettings(Model):
    mode: Literal["text", "voice", "always", "request"]
    language: Literal["ru", "kk", "en"] = "ru"
    variant: Literal["default", "f3", "m3"] = "default"
    speed: int = Field(default=175, strict=True, ge=110, le=240)
    expected_version: int = Field(strict=True, ge=0, le=2147483646)


def get(c, user, source_id):
    source = source_owned(c, user, source_id)
    if source["platform"] != "telegram":
        raise HTTPException(404, "Telegram source not found")
    row = c.execute(
        "SELECT mode,language,variant,speed,version FROM telegram_voice_reply_settings WHERE user_id=? AND source_id=?",
        (user, source_id),
    ).fetchone()
    if not row:
        return {"mode": "text", "language": "ru", "variant": "default", "speed": 175, "version": 0}
    result = dict(row)
    if (
        result["mode"] not in ("text", "voice", "always", "request")
        or result["language"] not in ("ru", "kk", "en")
        or result["variant"] not in ("default", "f3", "m3")
        or not 110 <= result["speed"] <= 240
        or result["version"] < 1
    ):
        raise HTTPException(409, "Voice settings cannot be verified")
    return result


def save_locked(c, user, source_id, settings):
    current = get(c, user, source_id)
    if current["version"] != settings.expected_version:
        raise HTTPException(409, {"code": "VOICE_SETTINGS_CHANGED"})
    new_version = current["version"] + 1
    c.execute(
        "INSERT INTO telegram_voice_reply_settings VALUES(?,?,?,?,?,?,?) "
        "ON CONFLICT(user_id,source_id) DO UPDATE SET mode=excluded.mode,language=excluded.language,variant=excluded.variant,speed=excluded.speed,version=excluded.version",
        (
            user,
            source_id,
            settings.mode,
            settings.language,
            settings.variant,
            settings.speed,
            new_version,
        ),
    )
    changed(c, user, "telegram.voice_reply_settings", source_id)
    return get(c, user, source_id)


def read(user, source_id: UUID):
    from app.privacy import active

    with db(read_only=True) as c:
        active(c, user)
        return get(c, user, str(source_id))


def save(user, source_id: UUID, settings):
    with db(write=True) as c:
        revision(c, user)
        return save_locked(c, user, str(source_id), settings)
