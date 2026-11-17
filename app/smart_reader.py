"""app/smart_reader.py - Fast, clean article and diagram extraction.

Extracts core article text, stripping navigation/ads, and locates high-resolution
educational diagrams, illustrations, and schemas on the page.
"""

import asyncio
import html
import importlib.util
import logging
import re
from urllib.parse import urljoin

import httpx

from app.ssrf_guard import async_validate_public_http_url
from app.web_image_search import safe_image_url

HAS_LXML = importlib.util.find_spec("lxml.html") is not None

logger = logging.getLogger("knowly.smart_reader")


def extract_diagram_images(html_content: str, base_url: str = "") -> list[dict]:
    """Finds educational illustrations and diagrams in HTML, filtering out tiny icons and tracker pixels."""
    images = []
    seen = set()

    # Match all <img> tags and their attributes
    img_matches = re.finditer(r"<img\s+([^>]+)>", html_content, re.IGNORECASE)
    for m in img_matches:
        attrs_str = m.group(1)

        src_m = re.search(r'src=["\']([^"\']+)["\']', attrs_str, re.IGNORECASE)
        if not src_m:
            continue
        raw_src = src_m.group(1)

        # Resolve relative URL
        full_url = urljoin(base_url, raw_src) if base_url else raw_src
        valid_url = safe_image_url(full_url)
        if not valid_url or valid_url in seen:
            continue

        alt_m = re.search(r'alt=["\']([^"\']*)["\']', attrs_str, re.IGNORECASE)
        alt = html.unescape(alt_m.group(1).strip()) if alt_m else ""

        w_m = re.search(r'width=["\']?(\d+)["\']?', attrs_str, re.IGNORECASE)
        h_m = re.search(r'height=["\']?(\d+)["\']?', attrs_str, re.IGNORECASE)
        width = int(w_m.group(1)) if w_m else 0
        height = int(h_m.group(1)) if h_m else 0

        # Discard trackers, tiny icons, logos
        if (width and width < 120) or (height and height < 100):
            continue
        if any(bad in valid_url.lower() for bad in ("avatar", "tracker", "1x1", "pixel", "icon")):
            continue

        seen.add(valid_url)
        images.append(
            {
                "url": valid_url,
                "alt": alt,
                "width": width,
                "height": height,
            }
        )

    # Sort largest images first
    images.sort(key=lambda x: x["width"] * x["height"], reverse=True)
    return images


def extract_article_content(html_content: str, base_url: str = "") -> dict:
    """Extracts article title, clean readable body text, and embedded diagrams."""
    # Try Trafilatura if available
    try:
        import trafilatura

        extracted_text = trafilatura.extract(
            html_content,
            include_images=True,
            include_links=False,
            output_format="txt",
        )
        if extracted_text and len(extracted_text.strip()) > 50:
            metadata = trafilatura.extract_metadata(html_content)
            title = metadata.title if metadata and metadata.title else ""
            images = extract_diagram_images(html_content, base_url)
            return {
                "title": title or "Статья",
                "text": extracted_text.strip(),
                "images": images,
                "base_url": base_url,
            }
    except Exception:
        pass

    # High-quality fallback: clean DOM parser via lxml or regex
    title = ""
    title_m = re.search(r"<title>(.*?)</title>", html_content, re.IGNORECASE | re.DOTALL)
    if title_m:
        title = html.unescape(title_m.group(1).strip())

    h1_m = re.search(r"<h1[^>]*>(.*?)</h1>", html_content, re.IGNORECASE | re.DOTALL)
    if h1_m:
        h1_text = re.sub(r"<[^>]+>", " ", h1_m.group(1))
        h1_clean = " ".join(h1_text.split()).strip()
        if h1_clean:
            title = h1_clean

    # Clean HTML: remove scripts, styles, navs, footers, ad blocks
    cleaned_html = re.sub(
        r"<(?:script|style|nav|footer|header|aside)[^>]*>.*?</(?:script|style|nav|footer|header|aside)>",
        "",
        html_content,
        flags=re.IGNORECASE | re.DOTALL,
    )
    cleaned_html = re.sub(
        r'<[^>]*class=["\'][^"\']*(?:ad-|banner|cookie)[^"\']*["\'][^>]*>.*?</[^>]+>',
        "",
        cleaned_html,
        flags=re.IGNORECASE | re.DOTALL,
    )

    # Extract paragraph texts
    paragraphs = []
    p_matches = re.finditer(r"<p[^>]*>(.*?)</p>", cleaned_html, re.IGNORECASE | re.DOTALL)
    for p in p_matches:
        p_raw = p.group(1)
        p_text = re.sub(r"<[^>]+>", " ", p_raw)
        p_clean = html.unescape(" ".join(p_text.split())).strip()
        if len(p_clean) > 20:
            paragraphs.append(p_clean)

    body_text = "\n\n".join(paragraphs) if paragraphs else ""
    if not body_text:
        # Fallback raw text extraction
        body_text = re.sub(r"<[^>]+>", " ", cleaned_html)
        body_text = html.unescape(" ".join(body_text.split())).strip()

    images = extract_diagram_images(html_content, base_url)

    return {
        "title": title or "Материал",
        "text": body_text[:4000].strip(),
        "images": images,
        "base_url": base_url,
    }


async def fetch_and_read_article(url: str, timeout: float = 12.0) -> dict:
    """Fetches a public web page and extracts clean educational text with diagrams."""
    current_url = await async_validate_public_http_url(url)
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        resp = None
        for _ in range(4):
            resp = await client.get(current_url, headers=headers)
            if resp.status_code in (301, 302, 303, 307, 308):
                location = resp.headers.get("location") or resp.headers.get("Location")
                if not location:
                    raise ValueError("Redirect missing location header")
                current_url = await async_validate_public_http_url(urljoin(current_url, location))
                continue
            break
        else:
            raise ValueError("Too many redirects while fetching article")

        if resp is None or resp.status_code != 200:
            code = resp.status_code if resp is not None else "unknown"
            raise ValueError(f"Failed to fetch article: HTTP {code}")
        return await asyncio.to_thread(
            extract_article_content,
            resp.text,
            str(resp.url or current_url),
        )
