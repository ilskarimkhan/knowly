"""Integration tests for the 4-tier Adaptive Web & Visual Engine."""

import unittest
from unittest.mock import patch

from app.infographics import classify_visual_track, generate_educational_image


class TestAdaptiveEngine(unittest.IsolatedAsyncioTestCase):
    def test_routing_classification(self):
        # Track 1: Real-world photos / web search
        self.assertEqual(
            classify_visual_track("найди фото строения растительной клетки"), "web_image"
        )
        self.assertEqual(classify_visual_track("поищи фото поезда Сапсан"), "web_image")
        self.assertEqual(
            classify_visual_track("скинь фото с примером применении кинематики"), "flux"
        )
        self.assertEqual(classify_visual_track("покажи реалистичное фото поезда в жизни"), "flux")

        # Track 2: Article inspection
        self.assertEqual(
            classify_visual_track("прочитай статью про теорию относительности"), "web_inspect"
        )

        # Track 3: Browser screenshot
        self.assertEqual(
            classify_visual_track("зайди на сайт https://phet.colorado.edu и сделай скриншот"),
            "browser_screenshot",
        )
        self.assertEqual(classify_visual_track("скриншот сайта симуляций"), "browser_screenshot")

        # Track 4: 2D technical schematics & code
        self.assertEqual(
            classify_visual_track(
                "а можешь сделать фото этого поезда в 2д и включить элементы кинематики"
            ),
            "code",
        )
        self.assertEqual(classify_visual_track("нарисуй схему закона Кулона"), "code")
        self.assertEqual(classify_visual_track("покажи график квадратичной функции"), "code")

    @patch("app.web_image_search.search_web_image")
    @patch("app.web_image_search.download_verified_image")
    async def test_track1_web_image_execution(self, mock_download, mock_search):
        mock_search.return_value = [
            {
                "url": "https://upload.wikimedia.org/wikipedia/commons/test_train.jpg",
                "title": "Скоростной поезд Сапсан",
                "source_domain": "upload.wikimedia.org",
                "source_page": "https://commons.wikimedia.org/wiki/File:Test_Train.jpg",
            }
        ]
        mock_download.return_value = (
            b"\x89PNG\r\n\x1a\nFakeDownloadedImage",
            "image/jpeg",
            "https://upload.wikimedia.org/wikipedia/commons/test_train.jpg",
        )

        img_bytes, caption, track, source_url = await generate_educational_image(
            user_query="найди фото поезда Сапсан",
            topic="Скоростной поезд",
            subject="Физика",
        )

        self.assertEqual(track, "web_image")
        self.assertEqual(img_bytes, b"\x89PNG\r\n\x1a\nFakeDownloadedImage")
        self.assertIn("Сапсан", caption)
        self.assertIn("upload.wikimedia.org", caption)
        self.assertEqual(
            source_url, "https://upload.wikimedia.org/wikipedia/commons/test_train.jpg"
        )

    @patch("app.playwright_capture.capture_page_or_element")
    async def test_track3_browser_screenshot_execution(self, mock_capture):
        mock_capture.return_value = b"\x89PNG\r\n\x1a\nFakeScreenshotBytes"

        img_bytes, caption, track, target_url = await generate_educational_image(
            user_query="зайди на сайт https://example.org/physics и сделай скриншот",
            topic="Интерактивная физика",
            subject="Физика",
        )

        self.assertEqual(track, "browser_screenshot")
        self.assertEqual(img_bytes, b"\x89PNG\r\n\x1a\nFakeScreenshotBytes")
        self.assertIn("example.org", caption)
        self.assertEqual(target_url, "https://example.org/physics")

    async def test_track4_code_execution_for_schematics(self):
        img_bytes, caption, track, executed_code = await generate_educational_image(
            user_query="нарисуй поезд в 2д и включи элементы кинематики",
            topic="Кинематика поезда",
            subject="Физика",
        )

        self.assertEqual(track, "code")
        self.assertIsInstance(img_bytes, bytes)
        self.assertTrue(img_bytes.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertTrue(len(caption) > 0)


if __name__ == "__main__":
    unittest.main()
