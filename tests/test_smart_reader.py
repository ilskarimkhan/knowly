"""Unit tests for smart article and diagram extraction."""

import unittest
from unittest.mock import patch

from app.smart_reader import (
    extract_article_content,
    extract_diagram_images,
    fetch_and_read_article,
)


class TestSmartReader(unittest.IsolatedAsyncioTestCase):
    def test_extract_article_content_clean_html(self):
        sample_html = """
        <!DOCTYPE html>
        <html>
        <head><title>Закон сохранения энергии - Физика</title></head>
        <body>
            <header><nav><a href="/">Главная</a></nav></header>
            <main>
                <h1>Закон сохранения энергии</h1>
                <p>Полная механическая энергия замкнутой системы тел остаётся постоянной при любых взаимодействиях внутри системы.</p>
                <div class="ad-banner">Реклама здесь</div>
                <p>Формула закона: E = E_k + E_p = const.</p>
                <figure>
                    <img src="https://upload.wikimedia.org/wikipedia/commons/pendulum.png" alt="Схема маятника" width="800" height="600" />
                    <figcaption>Рис 1. Колебания математического маятника</figcaption>
                </figure>
            </main>
            <footer><p>Копирайт 2026</p></footer>
        </body>
        </html>
        """
        article = extract_article_content(sample_html, base_url="https://physics.example.org/law")
        self.assertIn("Закон сохранения энергии", article["title"])
        self.assertIn("механическая энергия", article["text"])
        self.assertNotIn("Реклама", article["text"])  # Ads stripped
        self.assertNotIn("Копирайт", article["text"])

        # Check extracted diagrams
        self.assertTrue(len(article["images"]) >= 1)
        self.assertIn("pendulum.png", article["images"][0]["url"])
        self.assertEqual(article["images"][0]["alt"], "Схема маятника")

    def test_extract_diagram_images_filters_trackers(self):
        html_with_trackers = """
        <div>
            <img src="https://example.com/tracker.gif" width="1" height="1" />
            <img src="https://example.com/badge.png" width="32" height="32" />
            <img src="https://example.com/engine_diagram.png" width="900" height="700" alt="Схема ДВС" />
        </div>
        """
        images = extract_diagram_images(html_with_trackers, base_url="https://example.com")
        self.assertEqual(len(images), 1)
        self.assertIn("engine_diagram.png", images[0]["url"])
        self.assertEqual(images[0]["width"], 900)

    @patch("httpx.AsyncClient.get")
    async def test_fetch_and_read_article(self, mock_get):
        mock_resp = unittest.mock.MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = """
        <html>
        <head><title>Устройство поезда</title></head>
        <body>
            <article>
                <h1>Как устроен поезд</h1>
                <p>Современный электропоезд состоит из головных и моторных вагонов с пантографами.</p>
                <img src="https://upload.wikimedia.org/wikipedia/commons/train.jpg" width="1024" height="768" alt="Поезд" />
            </article>
        </body>
        </html>
        """
        mock_get.return_value = mock_resp

        result = await fetch_and_read_article("https://example.com/train")
        self.assertIn("Как устроен поезд", result["title"])
        self.assertIn("электропоезд", result["text"])
        self.assertTrue(len(result["images"]) >= 1)


if __name__ == "__main__":
    unittest.main()
