import asyncio
import unittest
from unittest.mock import patch

from app.voice_tts import clean_markdown_for_speech, generate_study_note_audio


class TestVoiceTTS(unittest.TestCase):
    def test_clean_markdown_for_speech(self):
        raw = """# Заголовок темы
Это **важная** формула `F = k * q1 * q2 / r^2`.
- Пункт 1: [ссылка](http://example.com)
- Пункт 2: F • d ≈ const
```python
x = 10
```
"""
        cleaned = clean_markdown_for_speech(raw)
        self.assertNotIn("#", cleaned)
        self.assertNotIn("**", cleaned)
        self.assertNotIn("```", cleaned)
        self.assertNotIn("http://", cleaned)
        self.assertIn("умножить на", cleaned)
        self.assertIn("примерно равно", cleaned)
        self.assertIn("Пункт 1", cleaned)

    def test_generate_study_note_audio(self):
        async def run_test():
            with patch("app.voice_tts.ai_router.text_to_speech") as mock_tts:
                mock_tts.return_value = b"MOCK_MP3_BYTES"
                audio = await generate_study_note_audio(
                    title="Закон Кулона",
                    summary="Взаимодействие точечных зарядов",
                    formulas=[{"name": "Сила Кулона", "formula": "F = k*q1*q2/r^2"}],
                    key_takeaways=["Сила прямо пропорциональна зарядам"],
                )
                self.assertEqual(audio, b"MOCK_MP3_BYTES")
                self.assertTrue(mock_tts.called)
                called_text = mock_tts.call_args[0][0]
                self.assertIn("Закон Кулона", called_text)
                self.assertIn("Сила Кулона", called_text)

        asyncio.run(run_test())


if __name__ == "__main__":
    unittest.main()
