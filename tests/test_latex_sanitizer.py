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

    def test_heal_json_control_char_collisions(self):
        from app.latex_sanitizer import heal_json_control_char_latex

        # Simulate json.loads corrupting \neq, \frac, \times, \beta into control chars
        corrupted = "при условии x\neq0 и \x0crac{1}{2} \x09imes \x08eta"
        healed = heal_json_control_char_latex(corrupted)
        self.assertIn(r"\neq", healed)
        self.assertIn(r"\frac{1}{2}", healed)
        self.assertIn(r"\times", healed)
        self.assertIn(r"\beta", healed)

    def test_tautology_and_prefix_cleaners(self):
        from app.latex_sanitizer import (
            clean_definition_text,
            clean_example_title,
            clean_step_action,
        )

        self.assertEqual(
            clean_definition_text("Место", "Место – конкретный географический пункт."),
            "Конкретный географический пункт.",
        )
        self.assertEqual(
            clean_definition_text(
                "Пространство", "Географическое пространство – совокупность всех мест."
            ),
            "Совокупность всех мест.",
        )
        self.assertEqual(
            clean_example_title("Пример 1.1: Пример 1.1 (Кейс-анализ)"),
            "Кейс-анализ",
        )
        self.assertEqual(
            clean_step_action("1. Шаг 1: Выделяем природные признаки."),
            "Выделяем природные признаки.",
        )

    def test_inline_markdown_list_prose_rendering(self):
        from app.html_pdf_renderer import render_prose_html

        raw = (
            "Это включает: * Изменение ландшафта: Застройка территорий. "
            "* Загрязнение атмосферы: Выбросы газов."
        )
        html = render_prose_html(raw)
        self.assertIn('<ul class="editorial-list">', html)
        self.assertIn("<strong>Изменение ландшафта:</strong>", html)
        self.assertNotIn("* Изменение", html)

    def test_truncated_fraction_and_cyrillic_subscript_repair(self):
        from app.html_pdf_renderer import format_math_block, normalize_latex_for_katex

        broken_half_angle = r"\operatorname{tg}^2 \frac{\alpha}{2} = \frac{1 - \cos\alpha}"
        fixed_block = format_math_block(broken_half_angle)
        self.assertIn(r"{1 + \cos \alpha}", fixed_block)

        sub_prose = "Мощность P_реальная рассчитывается с учётом КПД."
        norm_sub = normalize_latex_for_katex(sub_prose)
        self.assertIn(r"P_{\text{реальная}}", norm_sub)

    def test_inlined_katex_css_embeds_woff2_fonts(self):
        from app.html_pdf_renderer import _get_inlined_katex_css

        css = _get_inlined_katex_css()
        self.assertIn("data:font/woff2;base64,", css)
        self.assertNotIn("url(fonts/", css)


if __name__ == "__main__":
    unittest.main()
