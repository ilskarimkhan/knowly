"""app/web_image_search.py - Multi-provider educational web image search & verification.

Supports Tavily, Google CSE, Brave Search Images, and keyless Wikimedia Commons API fallback.
Safely downloads, validates MIME type, image resolution, and decodability.
"""

import io
import ipaddress
import logging
import os
import re
import unicodedata
from urllib.parse import quote_plus, urlsplit, urlunsplit

import httpx
from PIL import Image

logger = logging.getLogger("knowly.web_image_search")

MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB maximum
MIN_WIDTH = 300
MIN_HEIGHT = 200


def safe_image_url(url: str) -> str | None:
    """Validates that a URL is a clean, public HTTPS link suitable for downloading."""
    if not isinstance(url, str) or not url or len(url) > 240:
        return None
    if "\\" in url or any(unicodedata.category(c).startswith("C") or c.isspace() for c in url):
        return None

    try:
        parts = urlsplit(url)
        if parts.scheme != "https":
            return None
        host = (parts.hostname or "").lower().encode("idna").decode("ascii")
        if not host or not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", host):
            return None
        if host.endswith((".local", ".internal", ".localhost", ".test")):
            return None
        try:
            ipaddress.ip_address(host)
            return None  # Disallow raw IP addresses
        except ValueError:
            pass

        return urlunsplit(("https", host, parts.path or "/", parts.query, ""))
    except Exception:
        return None


def parse_wikimedia_results(
    data: dict, min_width: int = MIN_WIDTH, min_height: int = MIN_HEIGHT
) -> list[dict]:
    """Parses Wikimedia Commons API JSON response into verified image candidate dictionaries."""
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
        raw_url = info.get("url")
        url = safe_image_url(raw_url)
        width = info.get("width", 0)
        height = info.get("height", 0)
        mime = info.get("mime", "image/jpeg")

        # Skip files that are not raster images, or are too small
        if not url or mime not in ("image/jpeg", "image/png", "image/webp"):
            continue
        if width < min_width or height < min_height:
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
        "format": "json",
    }
    headers = {"User-Agent": "KnowlyEducationalAgent/1.0 (https://knowly.app; info@knowly.app)"}

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(endpoint, params=params, headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                return parse_wikimedia_results(data)[:count]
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
                    valid_url = safe_image_url(img_url)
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
                    img_url = safe_image_url(item.get("link"))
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


async def search_web_images(query: str, count: int = 3) -> list[dict]:
    """Multi-provider image search: queries Tavily/Google first, falling back to Wikimedia Commons."""
    clean_query = query.strip()
    if not clean_query:
        return []

    # 1. Try Tavily if configured
    results = await search_tavily_images(clean_query, count)
    if results:
        return results

    # 2. Try Google CSE if configured
    results = await search_google_cse_images(clean_query, count)
    if results:
        return results

    # 3. Always fallback to Wikimedia Commons (reliable, educational, no keys required)
    results = await search_wikimedia_commons(clean_query, count)
    return results


search_web_image = search_web_images


async def download_verified_image(
    url: str, output_path: str | None = None
) -> tuple[bytes, str, dict]:
    """Downloads an image from a verified URL, verifies PIL decodability, and returns (bytes, mime, meta)."""
    valid_url = safe_image_url(url)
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
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
        async with client.stream("GET", valid_url, headers=headers) as resp:
            if resp.status_code != 200:
                raise ValueError(f"Failed to fetch image: HTTP {resp.status_code}")

            content_type = resp.headers.get("Content-Type", "").lower()

            async for chunk in resp.aiter_bytes(chunk_size=16384):
                raw_bytes.extend(chunk)
                if len(raw_bytes) > MAX_IMAGE_BYTES:
                    raise ValueError(f"Image exceeded maximum size of {MAX_IMAGE_BYTES} bytes")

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
