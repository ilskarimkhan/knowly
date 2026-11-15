"""Unit tests for infographic generator."""

import io
import unittest

from PIL import Image


class TestInfographics(unittest.TestCase):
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
