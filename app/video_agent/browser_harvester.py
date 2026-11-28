"""app/video_agent/browser_harvester.py - Playwright harvester for Mixkit / Coverr stock videos."""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

import httpx

_log = logging.getLogger("knowly.video_agent.browser_harvester")


async def harvest_mixkit_coverr_videos(
    query: str,
    dest_dir: Path,
    *,
    max_results: int = 2,
    timeout_sec: float = 18.0,
) -> list[dict[str, Any]]:
    """Uses Playwright Chromium to extract direct MP4 URLs from Mixkit or Coverr search pages."""
    if os.getenv("KNOWLY_OFFLINE", "").strip().lower() in ("1", "true", "yes"):
        return []

    try:
        from playwright.async_api import async_playwright
    except Exception:
        return []

    clean_q = re.sub(r"\s+", " ", str(query or "").strip())
    if not clean_q:
        return []

    dest_dir.mkdir(parents=True, exist_ok=True)
    found_urls: list[tuple[str, str]] = []
    targets = [
        ("mixkit", f"https://mixkit.co/free-stock-video/{quote_plus(clean_q).replace('+', '-')}/"),
        ("coverr", f"https://coverr.co/s?q={quote_plus(clean_q)}"),
    ]

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
                )
            )
            page = await context.new_page()

            def _on_response(resp: Any) -> None:
                try:
                    u = str(resp.url or "")
                    if ".mp4" in u.lower() and (
                        "mixkit" in u.lower() or "coverr" in u.lower() or "cloudfront" in u.lower()
                    ):
                        found_urls.append(("playwright_stream", u))
                except Exception:
                    pass

            page.on("response", _on_response)

            for source_name, page_url in targets:
                if len(found_urls) >= max_results:
                    break
                try:
                    await page.goto(
                        page_url, wait_until="domcontentloaded", timeout=int(timeout_sec * 1000)
                    )
                    await page.wait_for_timeout(1200)
                    dom_urls = await page.evaluate(
                        """() => {
                            const out = [];
                            document.querySelectorAll('video, video source').forEach((el) => {
                                const src = el.getAttribute('src') || el.currentSrc || '';
                                if (src && src.includes('.mp4')) out.push(src);
                            });
                            return out;
                        }"""
                    )
                    for u in dom_urls or []:
                        if str(u).startswith("https://"):
                            found_urls.append((source_name, str(u)))
                except Exception as exc:
                    _log.debug("Browser harvest miss for %s (%s): %s", source_name, clean_q, exc)

            await browser.close()
    except Exception as exc:
        _log.debug("Playwright browser harvester failed: %s", exc)
        return []

    seen: set[str] = set()
    downloaded: list[dict[str, Any]] = []
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        )
    }
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True, headers=headers) as client:
        for src_name, mp4_url in found_urls:
            if len(downloaded) >= max_results:
                break
            if mp4_url in seen or not mp4_url.startswith("https://"):
                continue
            seen.add(mp4_url)
            try:
                resp = await client.get(mp4_url)
                if resp.status_code != 200 or len(resp.content) < 40_000:
                    continue
                if len(resp.content) > 35 * 1024 * 1024:
                    continue
                slug = re.sub(r"[^a-zA-Z0-9]+", "_", clean_q.lower()).strip("_")[:24] or "clip"
                out_path = dest_dir / f"{src_name}_{slug}_{len(downloaded)}.mp4"
                out_path.write_bytes(resp.content)
                downloaded.append(
                    {
                        "path": str(out_path),
                        "url": mp4_url,
                        "source": src_name,
                        "mediaType": "video",
                        "title": clean_q,
                    }
                )
            except Exception:
                continue

    return downloaded
