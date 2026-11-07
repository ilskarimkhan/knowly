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
