import unittest

from app.telegram_format import format_reply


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
