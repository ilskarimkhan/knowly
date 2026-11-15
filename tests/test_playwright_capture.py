"""Unit tests for headless browser page capture and element screenshots."""

import unittest
from unittest.mock import AsyncMock, patch

from app.playwright_capture import capture_page_or_element, is_playwright_available


class TestPlaywrightCapture(unittest.IsolatedAsyncioTestCase):
    def test_availability_check(self):
        # Function should return a boolean without throwing exceptions
        avail = is_playwright_available()
        self.assertIsInstance(avail, bool)

    @patch("app.playwright_capture.async_playwright", create=True)
    async def test_capture_mocked_success(self, mock_playwright_func):
        mock_p = AsyncMock()
        mock_browser = AsyncMock()
        mock_context = AsyncMock()
        mock_page = AsyncMock()

        mock_page.goto.return_value = None
        mock_page.screenshot.return_value = b"\x89PNG\r\n\x1a\nFakePngData"

        mock_browser.new_context.return_value = mock_context
        mock_context.new_page.return_value = mock_page
        mock_p.chromium.launch.return_value = mock_browser

        class MockAsyncPlaywrightCM:
            async def __aenter__(self):
                return mock_p

            async def __aexit__(self, exc_type, exc_val, exc_tb):
                return None

        with patch("app.playwright_capture.async_playwright", return_value=MockAsyncPlaywrightCM()):
            data = await capture_page_or_element(
                "https://example.org/simulation", timeout_seconds=5.0
            )
            self.assertEqual(data, b"\x89PNG\r\n\x1a\nFakePngData")

    async def test_capture_invalid_url_fails_gracefully(self):
        res = await capture_page_or_element("http://127.0.0.1:8080/evil")
        self.assertIsNone(res)


if __name__ == "__main__":
    unittest.main()
