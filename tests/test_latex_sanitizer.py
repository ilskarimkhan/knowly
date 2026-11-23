"""Unit tests for app.latex_sanitizer."""

import unittest

from app.latex_sanitizer import (
    clean_terminology_calques,
    sanitize_json_latex_preparse,
    sanitize_markdown_and_latex,
)


class TestLatexSanitizer(unittest.TestCase):
    def test_json_preparse_no_doubling(self):
        json_sample = '{"math": "\\\\text{м/с}", "raw": "\\frac{a}{b}"}'
        preparsed = sanitize_json_latex_preparse(json_sample)
        self.assertNotIn("\\\\\\\\text", preparsed)
        self.assertIn("\\\\frac", preparsed)

    def test_collapse_double_backslashes(self):
        text = r"Скорость v=2\\text{м/с}"
        clean = sanitize_markdown_and_latex(text)
        self.assertNotIn(r"\\text", clean)
        self.assertIn(r"\text", clean)

    def test_decimal_commas(self):
        text = "Значение 0{,}16 вне формулы и 0{,}5"
        clean = sanitize_markdown_and_latex(text)
        self.assertNotIn("{,}", clean)
        self.assertIn("0,16", clean)
        self.assertIn("0,5", clean)

    def test_terminology_calques_ru(self):
        text = "Гаппоны и нодсы Ранвье обеспечивают релаксационный потенциал."
        clean = clean_terminology_calques(text, language="ru")
        self.assertIn("щелевые контакты", clean)
        self.assertIn("перехваты Ранвье", clean)
        self.assertIn("потенциал покоя", clean)
        self.assertNotIn("гаппоны", clean.lower())
        self.assertNotIn("нодсы", clean.lower())

    def test_terminology_calques_kz(self):
        text = "Бұл жерде тұздық өткізгіштік және нодстар байқалады."
        clean = clean_terminology_calques(text, language="kz")
        self.assertIn("секірмелі өткізгіштік", clean)
        self.assertIn("Ранвье үзілістері", clean)
        self.assertNotIn("тұздық", clean)

    def test_bare_math_wrapping(self):
        text = r"Угол \operatorname{tg} \alpha и \sin\left(\frac{\pi}{2}\pm\alpha\right)=1"
        clean = sanitize_markdown_and_latex(text)
        self.assertIn("$", clean)

    def test_cyrillic_in_math_wrapping(self):
        text = r"$d = \text{длина} + длина участка$"
        clean = sanitize_markdown_and_latex(text)
        self.assertIn(r"\text{длина участка}", clean)


if __name__ == "__main__":
    unittest.main()
