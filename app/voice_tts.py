"""Voice synthesis and audio lesson generation using Microsoft Edge-TTS."""

import re

from app.ai_router import ai_router

DEFAULT_VOICE = "ru-RU-DmitryNeural"
FEMALE_VOICE = "ru-RU-SvetlanaNeural"


def clean_markdown_for_speech(text: str) -> str:
    """Removes Markdown markup, code blocks, raw URLs and emojis for natural speech."""
    # Remove code blocks
    text = re.sub(r"```[\s\S]*?```", "", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    # Remove markdown headers
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)
    # Remove bold, italics, strikethrough
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"\*([^*]+)\*", r"\1", text)
    text = re.sub(r"__([^_]+)__", r"\1", text)
    text = re.sub(r"~~([^~]+)~~", r"\1", text)
    # Remove links [text](url) -> text
    text = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", text)
    # Remove bullet markers (- or * or numbered lists)
    text = re.sub(r"^\s*[-*•]\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*\d+\.\s*", "", text, flags=re.MULTILINE)
    # Remove excessive blank lines
    text = re.sub(r"\n{2,}", "\n", text)
    # Normalize formula symbols for natural Russian reading
    text = text.replace("&", " и ")
    text = text.replace("<", " меньше ")
    text = text.replace(">", " больше ")
    text = text.replace("=", " равно ")
    text = text.replace("•", " умножить на ")
    text = text.replace("·", " умножить на ")
    text = text.replace("*", " умножить на ")
    text = text.replace("/", " делить на ")
    text = text.replace("|", " ")
    text = text.replace("^2", " в квадрате ")
    text = text.replace("^3", " в кубе ")
    text = text.replace("^", " в степени ")
    text = text.replace("≈", " примерно равно ")
    text = text.replace("≠", " не равно ")
    text = text.replace("±", " плюс-минус ")
    text = text.replace("²", " в квадрате ")
    text = text.replace("³", " в кубе ")
    text = text.replace("%", " процентов ")
    # Clean up double spaces
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


async def synthesize_speech(
    text: str,
    voice: str = DEFAULT_VOICE,
) -> bytes:
    """Synthesizes text into natural MP3 audio using edge-tts."""
    cleaned = clean_markdown_for_speech(text)
    if not cleaned:
        cleaned = "Содержимое для озвучивания пусто."
    return await ai_router.text_to_speech(cleaned, voice=voice)


async def generate_study_note_audio(
    title: str,
    summary: str,
    formulas: list[dict[str, str]] | None = None,
    key_takeaways: list[str] | None = None,
    voice: str = DEFAULT_VOICE,
) -> bytes:
    """Generates an engaging spoken audio lesson for a study note."""
    lines: list[str] = [
        f"Привет! Это аудио-конспект по теме: {title}.",
        "",
        clean_markdown_for_speech(summary),
    ]

    if formulas:
        lines.append("\nКлючевые формулы и законы:")
        for f in formulas:
            name = f.get("name", "")
            formula = f.get("formula", "")
            notes = f.get("notes", "")
            formula_text = clean_markdown_for_speech(f"{name}: {formula}. {notes}".strip())
            lines.append(formula_text)

    if key_takeaways:
        lines.append("\nГлавные выводы для запоминания:")
        for idx, item in enumerate(key_takeaways, 1):
            lines.append(f"Пункт {idx}: {clean_markdown_for_speech(item)}")

    lines.append("\nУдачи в учёбе! Конспект всегда доступен в боте Knowly.")
    full_script = "\n".join(lines)
    return await synthesize_speech(full_script, voice=voice)
