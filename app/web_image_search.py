"""app/web_image_search.py - Multi-provider educational web image search & verification.

Supports Tavily, Google CSE, Brave Search Images, and keyless Wikimedia Commons API fallback.
Safely downloads, validates MIME type, image resolution, and decodability.
"""

import asyncio
import io
import ipaddress
import logging
import os
import re
from urllib.parse import quote_plus, urljoin, urlsplit

import httpx
from PIL import Image

from app.ssrf_guard import async_validate_public_http_url, validate_public_http_url

logger = logging.getLogger("knowly.web_image_search")

MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB maximum
MIN_WIDTH = 300
MIN_HEIGHT = 200


def _check_https_image_url(normalized: str) -> str | None:
    parts = urlsplit(normalized)
    if parts.scheme != "https":
        return None

    host = (parts.hostname or "").lower()
    if host.endswith(".test"):
        return None
    try:
        ipaddress.ip_address(host.strip("[]"))
        return None  # Disallow raw IP addresses
    except ValueError:
        pass

    return normalized


def safe_image_url(url: str) -> str | None:
    """Validates that a URL is a clean, public HTTPS link suitable for downloading."""
    try:
        normalized = validate_public_http_url(url, max_length=1000)
    except ValueError:
        return None
    return _check_https_image_url(normalized)


async def async_safe_image_url(url: str) -> str | None:
    """Async variant of safe_image_url avoiding blocking DNS on the event loop."""
    try:
        normalized = await async_validate_public_http_url(url, max_length=1000)
    except ValueError:
        return None
    return _check_https_image_url(normalized)


def parse_wikimedia_results(
    data: dict, min_width: int = MIN_WIDTH, min_height: int = MIN_HEIGHT
) -> list[dict]:
    """Parses Wikimedia Commons API JSON response into verified image candidate dictionaries."""
    from app.media_orchestrator import normalize_wikimedia_thumb_url, passes_media_stage12_filter

    results = []
    pages = data.get("query", {}).get("pages", {})
    if not isinstance(pages, dict):
        return results

    for page_info in pages.values():
        if not isinstance(page_info, dict):
            continue
        title = page_info.get("title", "").replace("File:", "")
        image_info_list = page_info.get("imageinfo", [])
        if not image_info_list or not isinstance(image_info_list, list):
            continue

        info = image_info_list[0]
        raw_url = normalize_wikimedia_thumb_url(
            str(info.get("thumburl") or info.get("url") or ""), width=1280
        )
        url = safe_image_url(raw_url)
        width = info.get("thumbwidth") or info.get("width", 0)
        height = info.get("thumbheight") or info.get("height", 0)
        mime = info.get("mime", "image/jpeg")

        # Skip files that are not raster images, are too small, or have foreign/junk tags
        if not url or mime not in ("image/jpeg", "image/png", "image/webp"):
            continue
        if width < min_width or height < min_height:
            continue
        if not passes_media_stage12_filter(f"{title} {url}", "", "ru", visual_kind="diagram"):
            continue

        desc_url = safe_image_url(info.get("descriptionurl", "")) or url

        results.append(
            {
                "url": url,
                "title": title.strip(),
                "width": width,
                "height": height,
                "mime": mime,
                "source": "Wikimedia Commons",
                "source_url": desc_url,
            }
        )
    return results


async def search_wikimedia_commons(query: str, count: int = 4) -> list[dict]:
    """Searches Wikimedia Commons for educational diagrams, photos and scientific schemas."""
    endpoint = "https://commons.wikimedia.org/w/api.php"
    params = {
        "action": "query",
        "generator": "search",
        "gsrnamespace": "6",  # File namespace
        "gsrsearch": f"{query} filetype:bitmap",
        "gsrlimit": str(count * 2),
        "prop": "imageinfo",
        "iiprop": "url|size|mime",
        "iiurlwidth": "1280",
        "format": "json",
    }
    headers = {"User-Agent": "KnowlyEducationalAgent/1.0 (https://knowly.app; info@knowly.app)"}

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(endpoint, params=params, headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                return (await asyncio.to_thread(parse_wikimedia_results, data))[:count]
    except Exception as e:
        logger.warning(f"Wikimedia Commons search error: {e}")
    return []


async def search_tavily_images(query: str, count: int = 4) -> list[dict]:
    """Searches Tavily API with include_images=True when TAVILY_API_KEY is configured."""
    api_key = os.getenv("TAVILY_API_KEY")
    if not api_key:
        return []

    url = "https://api.tavily.com/search"
    payload = {
        "api_key": api_key,
        "query": query,
        "include_images": True,
        "search_depth": "basic",
        "max_results": count,
    }
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.post(url, json=payload)
            if resp.status_code == 200:
                data = resp.json()
                images = data.get("images", [])
                results = []
                for img_url in images:
                    valid_url = await async_safe_image_url(img_url)
                    if valid_url:
                        results.append(
                            {
                                "url": valid_url,
                                "title": query,
                                "source": "Tavily Web Search",
                                "source_url": valid_url,
                                "mime": "image/jpeg",
                            }
                        )
                return results[:count]
    except Exception as e:
        logger.warning(f"Tavily search error: {e}")
    return []


async def search_google_cse_images(query: str, count: int = 4) -> list[dict]:
    """Searches Google Custom Search API when GOOGLE_SEARCH_KEY & GOOGLE_CSE_ID are set."""
    api_key = os.getenv("GOOGLE_SEARCH_KEY")
    cse_id = os.getenv("GOOGLE_CSE_ID")
    if not api_key or not cse_id:
        return []

    url = f"https://www.googleapis.com/customsearch/v1?key={api_key}&cx={cse_id}&q={quote_plus(query)}&searchType=image&num={count}&safe=active"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url)
            if resp.status_code == 200:
                items = resp.json().get("items", [])
                results = []
                for item in items:
                    img_url = await async_safe_image_url(item.get("link"))
                    if img_url:
                        results.append(
                            {
                                "url": img_url,
                                "title": item.get("title", query),
                                "width": item.get("image", {}).get("width", 0),
                                "height": item.get("image", {}).get("height", 0),
                                "mime": item.get("mime", "image/jpeg"),
                                "source": item.get("displayLink", "Google Images"),
                                "source_url": item.get("image", {}).get("contextLink", img_url),
                            }
                        )
                return results[:count]
    except Exception as e:
        logger.warning(f"Google CSE error: {e}")
    return []


def normalize_image_query(query: str) -> list[str]:
    """Generates clean, search-engine-friendly variants of Russian/multilingual queries."""
    clean = re.sub(
        r"^(?:скинь|найди|покажи|отправь|скачай|сделай|нарисуй)?\s*(?:пожалуйста|плиз)?\s*(?:мне|нам)?\s*"
        r"(?:реальное|настоящее|красивое|наглядное|точную|научную|подробную)?\s*"
        r"(?:фото(?:графию)?|картинку|изображение|схему|рисунок|график|чертеж|чертёж)?\s*"
        r"(?:\b(?:с|со|на\s+тему|про|о|об|для)\b\s*)?",
        "",
        query,
        flags=re.IGNORECASE,
    ).strip(" :.,;?")
    if not clean:
        clean = query.strip(" :.,;?")

    variants = [clean]

    # 1. Oblique declension normalization (e.g. скоростного поезда -> скоростной поезд)
    norm1 = re.sub(r"(\w+)ого\b", r"\1ой", clean, flags=re.IGNORECASE)
    norm2 = re.sub(r"(\w+)ого\b", r"\1ый", clean, flags=re.IGNORECASE)
    norm3 = re.sub(r"(\w+)его\b", r"\1ий", clean, flags=re.IGNORECASE)
    for n in (norm1, norm2, norm3):
        n = re.sub(r"поезда\b", "поезд", n, flags=re.IGNORECASE)
        n = re.sub(r"самолета\b", "самолет", n, flags=re.IGNORECASE)
        n = re.sub(r"самолёта\b", "самолёт", n, flags=re.IGNORECASE)
        n = re.sub(r"автомобиля\b", "автомобиль", n, flags=re.IGNORECASE)
        n = re.sub(r"применении\b", "применение", n, flags=re.IGNORECASE)
        n = re.sub(r"примером\b", "", n, flags=re.IGNORECASE).strip()
        if n and n != clean and n not in variants:
            variants.append(n)

    # 2. Extract capitalized / acronym terms (e.g. Сапсан, TGV, ICE, Shinkansen, Tesla)
    caps = re.findall(r"\b[A-ZА-ЯЁ][a-zA-Zа-яА-ЯёЁ0-9-]+\b", clean)
    for c in caps:
        c_low = c.lower()
        if c_low not in (
            "найди",
            "скинь",
            "покажи",
            "сделай",
            "фото",
            "пример",
            "тема",
            "новое",
            "основы",
        ):
            combo = f"поезд {c}" if "поезд" in clean.lower() else c
            if combo not in variants:
                variants.append(combo)
            if c not in variants:
                variants.append(c)

    # 3. Key noun phrases (words >= 4 chars, skipping noise)
    noise = {
        "фото",
        "картинка",
        "изображение",
        "пример",
        "применение",
        "реальное",
        "настоящее",
        "красивое",
        "пожалуйста",
        "основы",
    }
    words = [
        w
        for w in re.findall(r"[a-zA-Zа-яА-ЯёЁ0-9-]+", clean)
        if len(w) >= 4 and w.lower() not in noise
    ]
    if words:
        kw = " ".join(words)
        if kw not in variants:
            variants.append(kw)
        if len(words) > 1:
            for w in reversed(words):
                if w not in variants:
                    variants.append(w)

    return variants


async def search_web_images(query: str, count: int = 3) -> list[dict]:
    """Multi-provider image search: Tavily/Google/MediaOrchestrator -> Wikimedia Commons."""
    clean_query = query.strip()
    if not clean_query:
        return []

    variants = normalize_image_query(clean_query)
    for variant in variants:
        # 1. Try Tavily if configured
        results = await search_tavily_images(variant, count)
        if results:
            return results

        # 2. Try Google CSE if configured
        results = await search_google_cse_images(variant, count)
        if results:
            return results

    # 3. Try Unified Media Orchestrator (PubChem + Wikipedia REST + Wikimedia 1280px + Openverse + cache)
    try:
        from app.media_orchestrator import search_verified_images

        verified = await search_verified_images(
            variants[:3],
            visual_kind="photo"
            if any(w in clean_query.lower() for w in ("фото", "реальное", "photo", "портрет"))
            else "diagram",
            language="ru",
            topic=clean_query,
            count=count,
            enable_vision=False,
        )
        if verified:
            return [
                {
                    "url": a.url,
                    "title": a.title,
                    "width": a.width,
                    "height": a.height,
                    "mime": "image/png",
                    "source": a.source_name,
                    "source_url": a.source_url or a.url,
                    "_cached_png_bytes": a.png_bytes,
                }
                for a in verified
            ]
    except Exception as exc:
        logger.debug("MediaOrchestrator image bridge skipped: %s", exc)

    # 4. Direct Wikimedia Commons fallback
    for variant in variants:
        results = await search_wikimedia_commons(variant, count)
        if results:
            return results

    return []


search_web_image = search_web_images


async def download_verified_image(
    url: str, output_path: str | None = None, timeout_seconds: float = 15.0
) -> tuple[bytes, str, dict]:
    """Downloads an image from a verified URL, verifies PIL decodability, and returns (bytes, mime, meta)."""
    valid_url = await async_safe_image_url(url)
    if not valid_url:
        raise ValueError(f"Invalid or insecure image URL: {url}")

    # Respect Wikimedia User-Agent policy to avoid HTTP 429
    if "wikimedia.org" in valid_url or "wikipedia.org" in valid_url:
        user_agent = "KnowlyEducationalBot/1.0 (https://knowly.app; contact@knowly.app)"
    else:
        user_agent = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        )

    headers = {
        "User-Agent": user_agent,
        "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
    }

    raw_bytes = bytearray()
    current_url = valid_url
    from app.media_orchestrator import normalize_wikimedia_thumb_url

    current_url = normalize_wikimedia_thumb_url(current_url, width=1280)
    retried_960 = False
    async with httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=False) as client:
        for _ in range(5):
            async with client.stream("GET", current_url, headers=headers) as resp:
                if resp.status_code in (301, 302, 303, 307, 308):
                    location = resp.headers.get("location") or resp.headers.get("Location")
                    if not location:
                        raise ValueError("Image redirect missing location")
                    next_url = await async_safe_image_url(urljoin(current_url, location))
                    if not next_url:
                        raise ValueError(f"Blocked unsafe redirect URL: {location}")
                    current_url = next_url
                    continue
                if (
                    resp.status_code in (400, 404)
                    and not retried_960
                    and "wikimedia.org" in current_url
                ):
                    retried_960 = True
                    alt_url = normalize_wikimedia_thumb_url(current_url, width=960)
                    if alt_url != current_url:
                        current_url = alt_url
                        continue
                if resp.status_code != 200:
                    raise ValueError(f"Failed to fetch image: HTTP {resp.status_code}")

                content_type = resp.headers.get("Content-Type", "").lower()

                async for chunk in resp.aiter_bytes(chunk_size=16384):
                    raw_bytes.extend(chunk)
                    if len(raw_bytes) > MAX_IMAGE_BYTES:
                        raise ValueError(f"Image exceeded maximum size of {MAX_IMAGE_BYTES} bytes")
                break
        else:
            raise ValueError("Too many image redirects")

    # Verify PIL can decode it and extract true dimensions
    try:
        with Image.open(io.BytesIO(raw_bytes)) as pil_img:
            width, height = pil_img.size
            img_format = pil_img.format or "JPEG"
            mime = (
                f"image/{img_format.lower()}"
                if "image" not in content_type
                else content_type.split(";")[0]
            )
    except Exception as e:
        raise ValueError(f"Corrupt or non-decodable image payload: {e}") from e

    final_bytes = bytes(raw_bytes)
    meta = {"width": width, "height": height, "format": img_format, "size_bytes": len(final_bytes)}

    if output_path:
        with open(output_path, "wb") as f:
            f.write(final_bytes)

    return final_bytes, mime, meta
