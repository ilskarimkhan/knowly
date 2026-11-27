import unittest

from app.telegram_format import _math, format_reply, format_telegram_html


class TelegramFormat(unittest.TestCase):
    def test_coulomb_math_and_unicode_entities(self):
        value, entities = format_reply(
            "⚡ **Закон Кулона**\n\\[F = k \\frac{|q_1 q_2|}{r^2}\\]\nгде k = 8,99 \\times 10^9 \\text{Н·м}^2"
        )
        self.assertEqual(value, "⚡ Закон Кулона\nF = k (|q₁ q₂|)/(r²)\nгде k = 8,99 × 10⁹ Н·м²")
        self.assertEqual(entities, [{"type": "bold", "offset": 2, "length": 12}])

    def test_json_escape_damage_and_plain_text(self):
        value, entities = format_reply("F = k \x0crac{q_1 q_2}{r^2}; 8,99 \times 10^9; \text{Н}")
        self.assertEqual(value, "F = k (q₁ q₂)/(r²); 8,99 × 10⁹; Н")
        self.assertEqual(entities, [])
        self.assertEqual(format_reply("x < 5 & y > 2")[0], "x < 5 & y > 2")
        self.assertEqual(format_reply("От $5 до $10")[0], "От $5 до $10")

    def test_code_is_preserved_and_surrogate_offsets(self):
        value, entities = format_reply("😀 **Важно**: `q_1` и ```\\frac{x}{y}```")
        self.assertEqual(value, "😀 Важно: `q_1` и ```\\frac{x}{y}```")
        self.assertEqual(entities, [{"type": "bold", "offset": 3, "length": 5}])

    def test_physics_kinematics_and_russian_decimal_commas(self):
        raw = (
            "v^(2)=v(0)^(2)-2g h, v=0 на вершине.\n"
            "h=\\frac{v(0)^(2)}{2g}= \\frac{20^(2)}{2·9{,}8}\\approx\\frac{400}{19{,}6}\\approx20{,}4\\ м.\n"
            "При приближённом значении g\\approx 10\\ м/c^(2) получаем h\\approx 20\\ м."
        )
        val, _ = format_reply(raw)
        self.assertNotIn(r"\frac", val)
        self.assertNotIn(r"\approx", val)
        self.assertNotIn("{,}", val)
        self.assertNotIn(r"\ ", val)
        self.assertIn("v²=v₀²-2g h", val)
        self.assertIn("h=(v₀²)/(2g)", val)
        self.assertIn("20,4 м", val)
        self.assertIn("g≈ 10 м/c² получаем h≈ 20 м", val)

    def test_vertical_throw_exact_screenshot_elimination(self):
        raw = (
            "Максимальная высота h определяется из уравнения энергии (или kinematics):\n\n"
            "v^(2)=v(0)^(2)-2g h, v=0 на вершине.\n\n"
            "Отсюда\n\n"
            "h=\\frac{v(0)^(2)}{2g}=\\frac{20^(2)}{2\\cdot 9{,}8}\\approx\\frac{400}{19{,}6}\\approx 20{,}4\\ м.\n\n"
            "При приближённом значении g\\approx 10\\ м/с^(2) получаем h\\approx 20\\ м."
        )
        cleaned = _math(raw)
        self.assertNotIn(r"\frac", cleaned)
        self.assertNotIn(r"\approx", cleaned)
        self.assertNotIn(r"\cdot", cleaned)
        self.assertNotIn(r"\ ", cleaned)
        self.assertNotIn(r"\\", cleaned)
        self.assertIn("v²=v₀²-2g h", cleaned)
        self.assertIn("20,4 м", cleaned)

        html_val = format_telegram_html(raw)
        self.assertIn("<code>v²=v₀²-2g h, v=0 на вершине.</code>", html_val)
        self.assertIn("<code>h=(v₀²)/(2g)=(20²)/(2· 9,8)≈(400)/(19,6)≈ 20,4 м.</code>", html_val)
        self.assertNotIn(r"\frac", html_val)

    def test_logic_arrows_and_greek_symbols(self):
        raw = (
            "0 = v_0 - at \\implies at = v_0 \\implies t = \\frac{v_0}{a} \\iff a = \\frac{v_0}{t}"
        )
        res = _math(raw)
        self.assertIn("⇒", res)
        self.assertIn("⇔", res)
        self.assertNotIn(r"\implies", res)
        self.assertNotIn(r"\iff", res)

    def test_blockquotes_and_rich_html_decorations(self):
        raw = (
            "**Закон Ньютона:**\n"
            "> Сила пропорциональна ускорению: `F = ma`\n"
            "__Важное замечание:__ ~~сила не всегда постоянна~~\n"
            "_Применимо для материальной точки._"
        )
        html_val = format_telegram_html(raw)
        self.assertIn("<b>Закон Ньютона:</b>", html_val)
        self.assertIn(
            "<blockquote>Сила пропорциональна ускорению: <code>F = ma</code></blockquote>", html_val
        )
        self.assertIn("<u>Важное замечание:</u>", html_val)
        self.assertIn("<s>сила не всегда постоянна</s>", html_val)
        self.assertIn("<i>Применимо для материальной точки.</i>", html_val)

    def test_markdown_links_headings_and_bullets_to_telegram_html(self):
        raw = (
            "### Фотосинтез\n"
            "- Световая фаза идёт на тилакоидах [1]\n"
            "* Темновая фаза — цикл Кальвина\n\n"
            "🔗 **Источники:**\n"
            "• [1] [Фотосинтез — Википедия (RU)](https://ru.wikipedia.org/wiki/Photosynthesis)"
        )
        html_val = format_telegram_html(raw)
        self.assertIn("<b>Фотосинтез</b>", html_val)
        self.assertNotIn("###", html_val)
        self.assertIn("• Световая фаза идёт на тилакоидах [1]", html_val)
        self.assertIn("• Темновая фаза — цикл Кальвина", html_val)
        self.assertIn(
            '<a href="https://ru.wikipedia.org/wiki/Photosynthesis">Фотосинтез — Википедия (RU)</a>',
            html_val,
        )
