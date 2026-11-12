"""Opt-in YouTube Data API metadata; no captions, AI processing or persistence."""

import json
import os
import re
import unicodedata
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi import HTTPException
from pydantic import Field, field_validator

from app.blocking import run
from app.db import db, revision
from app.http_client import ResponseTooLarge, UnexpectedContentEncoding, http_client, read_bounded
from app.models import Model
from app.web_search import check

ENDPOINT = "https://www.googleapis.com/youtube/v3/videos"
VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def video_id(value):
    if not isinstance(value, str) or not value or len(value) > 1000 or "\\" in value:
        raise ValueError("Invalid YouTube link")
    if any(unicodedata.category(c).startswith("C") or c.isspace() for c in value):
        raise ValueError("Invalid YouTube link")
    if VIDEO_ID.fullmatch(value):
        return value
    try:
        url = urlsplit(value)
        host = (url.hostname or "").lower()
        if (
            url.scheme != "https"
            or url.username is not None
            or url.password is not None
            or url.port not in (None, 443)
        ):
            raise ValueError()
        if host == "youtu.be":
            result = url.path.lstrip("/")
        elif host in ("youtube.com", "www.youtube.com", "m.youtube.com"):
            if url.path == "/watch":
                values = parse_qs(url.query, keep_blank_values=True, max_num_fields=30).get("v", [])
                if len(values) != 1:
                    raise ValueError()
                result = values[0]
            elif url.path.startswith("/shorts/"):
                result = url.path[len("/shorts/") :]
            else:
                raise ValueError()
        else:
            raise ValueError()
        if not VIDEO_ID.fullmatch(result):
            raise ValueError()
        return result
    except ValueError:
        raise ValueError("Invalid YouTube link") from None


class VideoRequest(Model):
    url: str = Field(min_length=1, max_length=1000)

    @field_validator("url")
    @classmethod
    def valid_url(cls, value):
        video_id(value)
        return value


def enabled():
    if os.getenv("KNOWLY_YOUTUBE_METADATA_ENABLED") != "1":
        raise HTTPException(503, {"code": "YOUTUBE_METADATA_DISABLED"})
    key = os.getenv("YOUTUBE_DATA_API_KEY", "")
    if not key or "\r" in key or "\n" in key:
        raise HTTPException(503, {"code": "YOUTUBE_NOT_CONFIGURED"})
    return key


def check_youtube(c, user, expected=None):
    return check(c, user, expected=expected, provider="youtube", purpose="youtube_metadata")


def check_binding(c, user, binding):
    if binding is None:
        return
    from app.miniapp import authenticate

    source, channel, init_data = binding
    current_user, current_channel = authenticate(c, source, init_data)
    if (current_user, current_channel) != (user, channel):
        raise HTTPException(403, "Telegram chat is not linked")


def start(user, binding=None):
    from app.limits import paired

    with db(write=True) as c:
        revision(c, user)
        check_binding(c, user, binding)
        stamp, _, _ = check_youtube(c, user)
        paired(c, "youtube_metadata", user, 20, 200)
        return stamp


def recheck(user, stamp, binding=None):
    with db(read_only=True) as c:
        check_binding(c, user, binding)
        check_youtube(c, user, expected=stamp)


def parse(data, ident):
    try:
        items = data["items"]
        if not isinstance(items, list):
            raise ValueError()
        if not items:
            raise HTTPException(404, {"code": "YOUTUBE_VIDEO_UNAVAILABLE"})
        if len(items) != 1 or items[0]["id"] != ident:
            raise ValueError()
        item = items[0]
        if item["status"]["privacyStatus"] != "public":
            raise HTTPException(404, {"code": "YOUTUBE_VIDEO_UNAVAILABLE"})
        snippet = item["snippet"]
        title, channel, published = (
            snippet["title"],
            snippet["channelTitle"],
            snippet["publishedAt"],
        )
        for text in (title, channel):
            if (
                not isinstance(text, str)
                or not 1 <= len(text) <= 100
                or any(unicodedata.category(c).startswith("C") for c in text)
            ):
                raise ValueError()
        if not isinstance(published, str) or len(published) > 40:
            raise ValueError()
        timestamp = datetime.fromisoformat(published.replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            raise ValueError()
        details = item.get("contentDetails", {})
        duration = details.get("duration")
        if duration is not None and (
            not isinstance(duration, str)
            or not re.fullmatch(
                r"P(?=\d|T)(?:\d{1,4}D)?(?:T(?:\d{1,4}H)?(?:\d{1,4}M)?(?:\d{1,4}S)?)?", duration
            )
            or not re.search(r"\d", duration)
            or duration.endswith("T")
            or len(duration) > 32
        ):
            raise ValueError()
        caption = details.get("caption")
        if caption not in (None, "true", "false"):
            raise ValueError()
        return {
            "source": "YouTube",
            "video_id": ident,
            "url": "https://www.youtube.com/watch?v=" + ident,
            "title": title,
            "channel": channel,
            "published_at": published,
            "duration_iso8601": duration,
            "caption_available": None if caption is None else caption == "true",
        }
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        raise HTTPException(502, {"code": "YOUTUBE_INVALID_RESPONSE"}) from None


async def perform(user, body, binding=None):
    key = enabled()
    ident = video_id(body.url)
    stamp = await run(start, user, binding)
    try:
        async with http_client() as client:
            await run(recheck, user, stamp, binding)
            async with client.stream(
                "GET",
                ENDPOINT,
                params={
                    "id": ident,
                    "part": "snippet,contentDetails,status",
                    "fields": "items(id,snippet(title,channelTitle,publishedAt),contentDetails(duration,caption),status/privacyStatus)",
                },
                headers={
                    "X-Goog-Api-Key": key,
                    "Accept": "application/json",
                    "Accept-Encoding": "identity",
                },
                follow_redirects=False,
                timeout=httpx.Timeout(15, connect=5),
            ) as response:
                if response.status_code == 429:
                    raise HTTPException(429, {"code": "YOUTUBE_RATE_LIMITED"})
                if response.status_code != 200:
                    raise HTTPException(502, {"code": "YOUTUBE_API_UNAVAILABLE"})
                raw = await read_bounded(response, 64 * 1024)
        result = parse(json.loads(raw), ident)
    except (httpx.HTTPError, ValueError, ResponseTooLarge, UnexpectedContentEncoding):
        raise HTTPException(502, {"code": "YOUTUBE_API_UNAVAILABLE"}) from None
    await run(recheck, user, stamp, binding)
    return result
