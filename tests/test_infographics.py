"""Unit tests for infographic generator."""

import io
import unittest

from PIL import Image


class TestInfographics(unittest.IsolatedAsyncioTestCase):
    def test_generate_infographic_png_coulomb(self):
        from app.infographics import generate_infographic_png

        data = generate_infographic_png("Закон Кулона", "Физика")
        self.assertIsInstance(data, bytes)
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))

        img = Image.open(io.BytesIO(data))
        self.assertGreaterEqual(img.width, 800)
        self.assertGreaterEqual(img.height, 600)

    def test_generate_infographic_svg_coulomb(self):
        from app.infographics import generate_infographic_svg

        svg = generate_infographic_svg("Закон Кулона", "Физика")
        self.assertIsInstance(svg, str)
        self.assertIn("<svg", svg)
        self.assertIn("</svg>", svg)
        self.assertIn("кулон", svg.lower())

    def test_generate_infographic_png_kinematics(self):
        from app.infographics import generate_infographic_png

        data = generate_infographic_png("Кинематика", "Физика")
        self.assertIsInstance(data, bytes)
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_generate_infographic_png_quadratic(self):
        from app.infographics import generate_infographic_png

        data = generate_infographic_png("Квадратные уравнения", "Математика")
        self.assertIsInstance(data, bytes)
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_generate_infographic_fallback(self):
        from app.infographics import generate_infographic_png

        data = generate_infographic_png("Клеточная теория", "Биология")
        self.assertIsInstance(data, bytes)
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_get_realistic_photo_prompt_2d_and_3d(self):
        from app.infographics import get_realistic_photo_prompt

        # 3D default
        prompt_3d, cap_3d = get_realistic_photo_prompt("Кинематика", "Физика")
        self.assertIn("bullet train", prompt_3d.lower())
        self.assertIn("photography", prompt_3d.lower())
        self.assertIn("NO text", prompt_3d)

        # 2D explicit style
        prompt_2d, cap_2d = get_realistic_photo_prompt(
            "поезд в 2д с элементами кинематики", "Физика"
        )
        self.assertIn("vector", prompt_2d.lower())
        self.assertIn("2d", cap_2d.lower())
        self.assertIn("NO text", prompt_2d)

    async def test_generate_contextual_image_prompt(self):
        from app.infographics import generate_contextual_image_prompt

        prompt, caption = await generate_contextual_image_prompt(
            user_query="а можешь сделать фото этого поезда в 2д и включить элементы кинематики",
            recent_context="Предыдущее фото: разгоняющийся скоростной поезд по кинематике",
            topic="Основы кинематики",
            subject="Физика",
        )
        self.assertIsInstance(prompt, str)
        self.assertIsInstance(caption, str)
        self.assertIn("no text", prompt.lower())
        self.assertTrue(len(prompt) > 20)
        self.assertTrue(len(caption) > 10)
