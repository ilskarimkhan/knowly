"""Headless browser capture module for interactive web pages and simulations.

Uses Playwright with safe sandbox isolation, targeted element screenshots,
and graceful fallback when browsers or network access are unavailable.
"""

from __future__ import annotations

import logging
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

try:
    from playwright.async_api import async_playwright  # pyright: ignore[reportMissingImports]
except ImportError:
    async_playwright = None


def is_playwright_available() -> bool:
    """Check if Playwright async API is installed and importable."""
    return async_playwright is not None


def safe_browser_url(url: str) -> bool:
    """Validate URL safety: only public http/https, no localhost or loopback."""
    if not url or not isinstance(url, str):
        return False
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    blocked = [
        "localhost",
        "127.0.0.1",
        "::1",
        "0.0.0.0",
        "169.254.",
        "10.",
        "192.168.",
        "172.16.",
        "172.17.",
        "172.18.",
        "172.19.",
        "172.20.",
        "172.21.",
        "172.22.",
        "172.23.",
        "172.24.",
        "172.25.",
        "172.26.",
        "172.27.",
        "172.28.",
        "172.29.",
        "172.30.",
        "172.31.",
    ]
    for b in blocked:
        if host == b or host.startswith(b):
            return False
    return True


async def capture_page_or_element(
    url: str,
    selector: str | None = None,
    timeout_seconds: float = 12.0,
) -> bytes | None:
    """Capture a screenshot of a web page or specific DOM element.

    Args:
        url: Target web page URL.
        selector: Optional CSS/XPath selector for an element (e.g. '#simulation', 'canvas').
        timeout_seconds: Navigation and render timeout.

    Returns:
        PNG image bytes if successful, None otherwise.
    """
    if not safe_browser_url(url):
        logger.warning("Unsafe or invalid browser URL rejected: %s", url)
        return None

    if async_playwright is None:
        logger.info("Playwright is not installed or importable. Skipping browser capture.")
        return None

    timeout_ms = int(max(timeout_seconds, 2.0) * 1000)

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-gpu",
                    "--disable-dev-shm-usage",
                    "--disable-setuid-sandbox",
                ],
            )
            try:
                context = await browser.new_context(
                    viewport={"width": 1280, "height": 800},
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/124.0.0.0 Safari/537.36 KnowlyEducationalBot/1.0"
                    ),
                )
                page = await context.new_page()
                try:
                    await page.goto(url, timeout=timeout_ms, wait_until="load")
                except Exception as nav_err:
                    logger.warning("Playwright navigation timeout/error for %s: %s", url, nav_err)

                if selector:
                    loc = page.locator(selector)
                    screenshot_bytes = await loc.screenshot(timeout=timeout_ms)
                else:
                    screenshot_bytes = await page.screenshot(full_page=False)

                return screenshot_bytes
            finally:
                await browser.close()
    except Exception as exc:
        logger.error("Playwright capture exception for %s: %s", url, exc)
        return None
