"""app/video_agent/broll_fetcher.py - Pexels/Pixabay HD video fetcher with Gemini Vision filter."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv

from app import ffmpeg_engine

load_dotenv()

_log = logging.getLogger("knowly.video_agent.broll_fetcher")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:48] or "clip"


async def _search_pexels_videos(
    query: str, *, aspect_ratio: str, limit: int = 2
) -> list[dict[str, Any]]:
    api_key = os.getenv("PEXELS_API_KEY", "").strip()
    if not api_key:
        return []
    orientation = "portrait" if aspect_ratio == "9:16" else "landscape"
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=6.0)) as client:
        resp = await client.get(
            "https://api.pexels.com/videos/search",
            headers={"Authorization": api_key},
            params={"query": query, "per_page": max(2, limit), "orientation": orientation},
        )
        resp.raise_for_status()
        videos = resp.json().get("videos") or []

    results: list[dict[str, Any]] = []
    for vid in videos[:limit]:
        files = sorted(
            [f for f in (vid.get("video_files") or []) if f.get("file_type") == "video/mp4"],
            key=lambda f: abs(
                (int(f.get("width") or 0)) - (1080 if aspect_ratio == "9:16" else 1920)
            ),
        )
        if files:
            results.append({"id": f"pexels_{vid.get('id')}", "url": files[0]["link"]})
    return results


async def _search_pixabay_videos(
    query: str, *, aspect_ratio: str, limit: int = 2
) -> list[dict[str, Any]]:
    api_key = os.getenv("PIXABAY_API_KEY", "").strip()
    if not api_key:
        return []
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=6.0)) as client:
        resp = await client.get(
            "https://pixabay.com/api/videos/",
            params={
                "key": api_key,
                "q": query,
                "per_page": max(3, limit),
                "safesearch": "true",
            },
        )
        resp.raise_for_status()
        hits = resp.json().get("hits") or []

    results: list[dict[str, Any]] = []
    for hit in hits[:limit]:
        videos = hit.get("videos") or {}
        chosen = videos.get("large") or videos.get("medium") or videos.get("small")
        if chosen and chosen.get("url"):
            results.append({"id": f"pixabay_{hit.get('id')}", "url": chosen["url"]})
    return results


async def _vision_filter_frame(frame_png: Path, query: str) -> bool:
    """Uses Gemini Flash Vision to reject stock-cringe, cluttered, or low-quality footage."""
    if os.getenv("KNOWLY_OFFLINE") == "1" or not os.getenv("GEMINI_API_KEY"):
        return True
    try:
        from app.ai_router import FreeAIRouter

        b64 = base64.b64encode(frame_png.read_bytes()).decode("ascii")
        router = FreeAIRouter()
        raw = await router.chat_or_code(
            prompt=(
                f"Does this video frame look clean, cinematic, free of watermarks, and suitable "
                f"for an Apple/Anthropic/Linear product launch B-roll matching '{query}'? "
                f'Reply strictly JSON: {{"approve": true|false, "reason": "short"}}'
            ),
            system_prompt="You are a strict film colorist & art director filtering stock B-roll.",
            role="vision",
            image_b64=b64,
            json_mode=True,
            max_tokens=160,
        )
        data = json.loads(raw.strip().strip("`"))
        return bool(data.get("approve", True))
    except Exception as exc:
        _log.debug("B-roll vision check fallback pass (%s): %s", query, exc)
        return True


async def fetch_broll_clip(
    query: str,
    *,
    broll_dir: Path,
    aspect_ratio: str = "16:9",
) -> str | None:
    """Fetches & Vision-filters an HD B-Roll MP4 clip into public/broll/; returns None if unavailable."""
    clean_q = str(query or "").strip()
    if not clean_q or os.getenv("KNOWLY_OFFLINE") == "1":
        return None
    if not os.getenv("PEXELS_API_KEY") and not os.getenv("PIXABAY_API_KEY"):
        return None

    broll_dir.mkdir(parents=True, exist_ok=True)
    candidates = []
    try:
        candidates = await _search_pexels_videos(clean_q, aspect_ratio=aspect_ratio, limit=2)
    except Exception as exc:
        _log.warning("Pexels B-Roll search failed: %s", exc)
    if not candidates:
        try:
            candidates = await _search_pixabay_videos(clean_q, aspect_ratio=aspect_ratio, limit=2)
        except Exception as exc:
            _log.warning("Pixabay B-Roll search failed: %s", exc)

    if not candidates:
        return None

    for cand in candidates[:2]:
        target_mp4 = broll_dir / f"{_slug(clean_q)}_{cand['id']}.mp4"
        mid_png = broll_dir / f"{_slug(clean_q)}_{cand['id']}_mid.png"
        try:
            if not target_mp4.is_file() or target_mp4.stat().st_size < 10_000:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(40.0, connect=8.0), follow_redirects=True
                ) as client:
                    resp = await client.get(cand["url"])
                    resp.raise_for_status()
                    target_mp4.write_bytes(resp.content)

            probe = ffmpeg_engine.probe_media(target_mp4)
            mid_sec = max(0.2, (probe.duration_ms / 1000.0) * 0.5)
            ffmpeg_engine.run_ffmpeg(
                [
                    "-ss",
                    f"{mid_sec:.2f}",
                    "-i",
                    str(target_mp4),
                    "-frames:v",
                    "1",
                    "-q:v",
                    "3",
                    str(mid_png),
                ]
            )
            approved = await _vision_filter_frame(mid_png, clean_q)
            mid_png.unlink(missing_ok=True)
            if approved:
                return f"broll/{target_mp4.name}"
            target_mp4.unlink(missing_ok=True)
        except Exception as exc:
            _log.warning("B-Roll candidate failed (%s): %s", cand["id"], exc)
            mid_png.unlink(missing_ok=True)
            target_mp4.unlink(missing_ok=True)
    return None
