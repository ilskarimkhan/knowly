import json
import unittest

from app.json_utils import safe_json_loads, sanitize_json_latex


class TestJsonLatexSanitizer(unittest.TestCase):
    def test_raw_latex_in_json(self):
        raw = r"""{
            "formula": "\frac{\sin\theta}{\cos\theta} = \tan\theta",
            "inline": "Рассмотрим \(\sin 75^\circ\)",
            "symbols": "\alpha, \beta, \gamma, \neq, \rho, \le, \ge",
            "escaped_normal_newline": "Line 1\nLine 2",
            "escaped_normal_tab": "Col 1\tCol 2"
        }"""
        sanitized = sanitize_json_latex(raw)
        data = json.loads(sanitized)

        self.assertEqual(data["formula"], r"\frac{\sin\theta}{\cos\theta} = \tan\theta")
        self.assertEqual(data["inline"], r"Рассмотрим \(\sin 75^\circ\)")
        self.assertIn(r"\beta", data["symbols"])
        self.assertIn(r"\neq", data["symbols"])
        self.assertIn(r"\rho", data["symbols"])
        self.assertEqual(data["escaped_normal_newline"], "Line 1\nLine 2")
        self.assertEqual(data["escaped_normal_tab"], "Col 1\tCol 2")

    def test_markdown_fence_stripping(self):
        raw = '```json\n{"test": "\\sqrt3"}\n```'
        data = safe_json_loads(raw)
        self.assertEqual(data["test"], r"\sqrt3")


if __name__ == "__main__":
    unittest.main()
