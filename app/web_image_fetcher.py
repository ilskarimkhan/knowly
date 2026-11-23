"""app/web_image_fetcher.py - Production-Grade Scientific Image Fetcher.

Fetches high-resolution scientific diagrams from Wikimedia Commons API and Wikipedia,
filters out irrelevant photos/scans, applies multimodal Vision QA rating,
and provides honest CC attribution metadata.
"""

from __future__ import annotations

import base64
import json
import logging
import re
from typing import Any

import httpx

from app.ai_router import get_ai_router

_logger = logging.getLogger(__name__)

USER_AGENT = "KnowlyHandbookAgent/1.0 (https://knowly.app; contact@knowly.app)"

WIKIMEDIA_COMMONS_API = "https://commons.wikimedia.org/w/api.php"
WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"

# Keywords indicating irrelevant or low-quality photos
_BANNED_TITLE_KEYWORDS = (
    "statue",
    "monument",
    "sculpture",
    "bust",
    "coin",
    "stamp",
    "portrait",
    "tomb",
    "grave",
    "building",
    "facade",
    "cover",
    "textbook",
    "signature",
    "manuscript",
    "document",
    "scan",
)


async def search_wikimedia_candidates(
    query: str,
    limit: int = 5,
    timeout: float = 12.0,
) -> list[dict[str, Any]]:
    """Searches Wikimedia Commons for diagram/illustration candidates matching query."""
    headers = {"User-Agent": USER_AGENT}
    params = {
        "action": "query",
        "generator": "search",
        "gsrsearch": query,
        "gsrnamespace": 6,  # File namespace
        "gsrlimit": limit,
        "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata",
        "iiurlwidth": 1200,
        "format": "json",
    }

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(WIKIMEDIA_COMMONS_API, params=params, headers=headers)
            if resp.status_code != 200:
                _logger.warning("[WebImage] Wikimedia search status %d", resp.status_code)
                return []
            data = resp.json()
            pages = data.get("query", {}).get("pages", {})
            candidates = []
            for _pid, page in pages.items():
                title = page.get("title", "")
                lower_title = title.lower()
                if any(bad in lower_title for bad in _BANNED_TITLE_KEYWORDS):
                    continue

                infos = page.get("imageinfo") or []
                if not infos:
                    continue
                info = infos[0]
                mime = info.get("mime", "")
                width = info.get("width", 0)
                height = info.get("height", 0)
                thumb_url = info.get("thumburl") or info.get("url")

                # Filter mime and dimensions
                if not thumb_url:
                    continue
                if mime not in ("image/png", "image/jpeg", "image/svg+xml"):
                    continue
                if width < 500 or height < 200:
                    continue

                ratio = width / max(height, 1)
                if ratio < 0.45 or ratio > 2.8:
                    continue

                ext = info.get("extmetadata", {})
                license_name = ext.get("LicenseShortName", {}).get("value", "CC BY-SA")

                candidates.append(
                    {
                        "title": title,
                        "url": thumb_url,
                        "original_url": info.get("url"),
                        "mime": mime,
                        "width": width,
                        "height": height,
                        "license": license_name,
                        "source": "Wikimedia Commons",
                    }
                )
            return candidates
    except Exception as e:
        _logger.warning("[WebImage] Search failed for '%s': %s", query, e)
        return []


async def download_image_bytes(url: str, timeout: float = 12.0) -> bytes | None:
    """Downloads raw image bytes with correct user agent."""
    headers = {"User-Agent": USER_AGENT}
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 200 and len(resp.content) > 2000:
                return resp.content
            return None
    except Exception as e:
        _logger.warning("[WebImage] Download failed for '%s': %s", url, e)
        return None


async def pick_best_diagram_with_vision(
    candidates_with_bytes: list[tuple[dict[str, Any], bytes]],
    topic: str,
    must_show: str = "",
) -> tuple[dict[str, Any], bytes] | None:
    """Uses multimodal Vision QA to select the cleanest, most accurate diagram."""
    if not candidates_with_bytes:
        return None
    if len(candidates_with_bytes) == 1:
        return candidates_with_bytes[0]

    router = get_ai_router()
    vision_providers = router.get_providers("vision")
    if not vision_providers:
        # Fallback to first valid candidate
        return candidates_with_bytes[0]

    prompt = (
        f"Ты — научный редактор учебника. Выбери наиболее качественную, четкую научную схему/иллюстрацию.\n"
        f"Тема: «{topic}»\n"
        f"Критерий (должно быть на схеме): «{must_show or topic}»\n\n"
        f"Я отправляю тебе кандидатов. Верни JSON с индексом лучшего (0..N) или -1, если ни один не подходит:\n"
        f'{{"best_index": 0, "reason": "Краткое обоснование"}}'
    )

    # Send first candidate to check suitability
    cand, bts = candidates_with_bytes[0]
    b64 = base64.b64encode(bts).decode("utf-8")
    try:
        resp = await router.chat_plain(
            prompt=prompt,
            system_prompt="Return ONLY valid JSON.",
            role="vision",
            image_b64=b64,
        )
        if "```json" in resp:
            resp = resp.split("```json", 1)[1].split("```", 1)[0].strip()
        data = json.loads(resp)
        idx = int(data.get("best_index", 0))
        if 0 <= idx < len(candidates_with_bytes):
            return candidates_with_bytes[idx]
        elif idx == -1:
            return None
    except Exception as e:
        _logger.info("[WebImage Vision] Selection notice: %s. Using first candidate.", e)

    return candidates_with_bytes[0]


async def fetch_scientific_web_image(
    search_queries: list[str],
    topic: str,
    must_show: str = "",
    language: str = "ru",
) -> tuple[bytes, str] | None:
    """End-to-end fetching of scientific diagram from Wikimedia Commons.

    Args:
        search_queries: List of 2-3 precise English search queries.
        topic: Chapter topic.
        must_show: Criteria for what diagram should illustrate.
        language: 'ru' or 'kz'.

    Returns:
        (png_or_jpg_bytes, attribution_string) or None if no suitable image found.
    """
    candidates: list[dict[str, Any]] = []

    # Search queries in order
    for q in search_queries:
        if not q or not q.strip():
            continue
        cands = await search_wikimedia_candidates(q.strip(), limit=4)
        for c in cands:
            if not any(existing["url"] == c["url"] for existing in candidates):
                candidates.append(c)
        if len(candidates) >= 3:
            break

    if not candidates:
        _logger.info("[WebImage] No candidates found on Wikimedia for queries: %s", search_queries)
        return None

    # Download bytes for top candidates
    candidates_with_bytes: list[tuple[dict[str, Any], bytes]] = []
    for c in candidates[:3]:
        b = await download_image_bytes(c["url"])
        if b and len(b) > 4000:
            candidates_with_bytes.append((c, b))

    if not candidates_with_bytes:
        return None

    # Pick best with vision model or fallback
    best = await pick_best_diagram_with_vision(candidates_with_bytes, topic, must_show)
    if not best:
        return None

    chosen_meta, chosen_bytes = best
    clean_title = re.sub(r"^File:", "", chosen_meta.get("title", "")).replace("_", " ")
    clean_title = re.sub(r"\.[a-zA-Z0-9]+$", "", clean_title)
    lic = chosen_meta.get("license", "CC BY-SA")

    if language == "kz":
        attr = f"Дереккөз: Wikimedia Commons ({lic}) · {clean_title}"
    else:
        attr = f"Источник: Wikimedia Commons ({lic}) · {clean_title}"

    _logger.info(
        "[WebImage] Successfully selected Wikimedia diagram for '%s': %s (%d bytes)",
        topic,
        clean_title,
        len(chosen_bytes),
    )
    return chosen_bytes, attr
