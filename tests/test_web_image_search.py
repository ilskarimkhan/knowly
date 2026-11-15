"""Unit tests for web image search and direct downloading."""

import io
import unittest
from unittest.mock import AsyncMock, patch

from PIL import Image

from app.web_image_search import (
    download_verified_image,
    parse_wikimedia_results,
    safe_image_url,
    search_web_images,
)


class TestWebImageSearch(unittest.IsolatedAsyncioTestCase):
    def test_safe_image_url(self):
        # Valid HTTPS URLs
        self.assertEqual(
            safe_image_url("https://upload.wikimedia.org/wikipedia/commons/test.jpg"),
            "https://upload.wikimedia.org/wikipedia/commons/test.jpg",
        )
        self.assertEqual(
            safe_image_url("https://example.com/images/train.png?w=800"),
            "https://example.com/images/train.png?w=800",
        )

        # Invalid URLs (HTTP, localhost, internal IP, bad characters)
        self.assertIsNone(safe_image_url("http://insecure.org/img.jpg"))
        self.assertIsNone(safe_image_url("https://127.0.0.1/evil.png"))
        self.assertIsNone(safe_image_url("https://localhost/photo.jpg"))
        self.assertIsNone(safe_image_url("https://example.com/bad\x00.png"))
        self.assertIsNone(safe_image_url("ftp://example.com/file.jpg"))

    def test_parse_wikimedia_results(self):
        sample_api_response = {
            "query": {
                "pages": {
                    "101": {
                        "title": "File:Plant cell structure.png",
                        "imageinfo": [
                            {
                                "url": "https://upload.wikimedia.org/wikipedia/commons/plant_cell.png",
                                "width": 1200,
                                "height": 900,
                                "mime": "image/png",
                                "descriptionurl": "https://commons.wikimedia.org/wiki/File:Plant_cell_structure.png",
                            }
                        ],
                    },
                    "102": {
                        "title": "File:Icon tiny.png",
                        "imageinfo": [
                            {
                                "url": "https://upload.wikimedia.org/wikipedia/commons/icon.png",
                                "width": 64,
                                "height": 64,
                                "mime": "image/png",
                            }
                        ],
                    },
                }
            }
        }
        results = parse_wikimedia_results(sample_api_response, min_width=300, min_height=200)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["width"], 1200)
        self.assertEqual(results[0]["height"], 900)
        self.assertIn("plant_cell.png", results[0]["url"])
        self.assertEqual(results[0]["source"], "Wikimedia Commons")

    @patch("httpx.AsyncClient.get")
    async def test_search_web_images_wikimedia_fallback(self, mock_get):
        mock_response = unittest.mock.MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "query": {
                "pages": {
                    "201": {
                        "title": "File:Four stroke engine.jpg",
                        "imageinfo": [
                            {
                                "url": "https://upload.wikimedia.org/wikipedia/commons/engine.jpg",
                                "width": 1600,
                                "height": 1200,
                                "mime": "image/jpeg",
                                "descriptionurl": "https://commons.wikimedia.org/wiki/File:Four_stroke_engine.jpg",
                            }
                        ],
                    }
                }
            }
        }
        mock_get.return_value = mock_response

        images = await search_web_images("двигатель внутреннего сгорания", count=1)
        self.assertTrue(len(images) >= 1)
        self.assertEqual(images[0]["mime"], "image/jpeg")
        self.assertIn("engine.jpg", images[0]["url"])

    @patch("httpx.AsyncClient.stream")
    async def test_download_verified_image(self, mock_stream):
        # Create a valid 400x300 image in memory
        img = Image.new("RGB", (400, 300), color="#2563EB")
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        valid_bytes = buf.getvalue()

        # Mock streaming response context manager
        mock_resp = AsyncMock()
        mock_resp.status_code = 200
        mock_resp.headers = {"Content-Type": "image/jpeg"}

        async def aiter_bytes(chunk_size=8192):
            yield valid_bytes

        mock_resp.aiter_bytes = aiter_bytes

        class MockContext:
            async def __aenter__(self):
                return mock_resp

            async def __aexit__(self, exc_type, exc_val, exc_tb):
                return None

        mock_stream.return_value = MockContext()

        result_bytes, mime, meta = await download_verified_image(
            "https://upload.wikimedia.org/wikipedia/commons/engine.jpg"
        )
        self.assertEqual(mime, "image/jpeg")
        self.assertEqual(meta["width"], 400)
        self.assertEqual(meta["height"], 300)
        self.assertEqual(result_bytes, valid_bytes)


if __name__ == "__main__":
    unittest.main()
