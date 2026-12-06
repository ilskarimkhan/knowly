"""Voice synthesis, word/sentence timings, subtitles, and audio lesson generation using Edge-TTS."""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field

import edge_tts

from app.ai_router import ai_router

_log = logging.getLogger("knowly.voice_tts")

DEFAULT_VOICE = "ru-RU-DmitryNeural"
FEMALE_VOICE = "ru-RU-SvetlanaNeural"

VOICE_PRESETS: dict[str, str] = {
    "ru_male": "ru-RU-DmitryNeural",
    "ru_female": "ru-RU-SvetlanaNeural",
    "en_male": "en-US-AndrewNeural",
    "en_female": "en-US-EmmaMultilingualNeural",
    "kk_male": "kk-KZ-DauletNeural",
    "kk_female": "kk-KZ-AigulNeural",
}


@dataclass
class WordTiming:
    text: str
    start_ms: int
    end_ms: int


@dataclass
class SubtitleCue:
    index: int
    start_ms: int
    end_ms: int
    text: str
    words: list[WordTiming] = field(default_factory=list)


@dataclass
class TimedSpeechResult:
    audio_bytes: bytes
    duration_ms: int
    voice: str
    text: str
    word_timings: list[WordTiming] = field(default_factory=list)
    cues: list[SubtitleCue] = field(default_factory=list)
    boundary_type: str = "WordBoundary"


def resolve_voice(
    voice_or_preset: str = "",
    language: str = "ru",
    gender: str = "male",
) -> str:
    """Resolves a voice preset key, explicit Edge-TTS voice name, or (language, gender) pair."""
    raw = str(voice_or_preset or "").strip()
    if raw:
        preset = VOICE_PRESETS.get(raw.lower())
        if preset:
            return preset
        if "Neural" in raw or "-" in raw:
            return raw

    lang_norm = str(language or "ru").strip().lower()
    if lang_norm.startswith("ru"):
        lang_key = "ru"
    elif lang_norm.startswith(("kk", "kz", "kaz")):
        lang_key = "kk"
    elif lang_norm.startswith("en"):
        lang_key = "en"
    else:
        lang_key = "ru"

    gender_norm = str(gender or "male").strip().lower()
    gender_key = "female" if gender_norm in ("female", "f", "woman", "ж") else "male"
    return VOICE_PRESETS.get(f"{lang_key}_{gender_key}", DEFAULT_VOICE)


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


def _distribute_words_in_span(
    text: str,
    start_ms: int,
    end_ms: int,
) -> list[WordTiming]:
    """Distributes words proportionally by character length inside [start_ms, end_ms]."""
    tokens = [tok for tok in str(text or "").split() if tok]
    if not tokens:
        return []
    safe_start = max(0, int(start_ms))
    safe_end = max(safe_start + len(tokens) * 30, int(end_ms))
    total_span = safe_end - safe_start
    weights = [max(1, len(tok)) for tok in tokens]
    weight_sum = sum(weights)

    out: list[WordTiming] = []
    cursor = safe_start
    for idx, (tok, w) in enumerate(zip(tokens, weights, strict=True)):
        if idx == len(tokens) - 1:
            w_end = safe_end
        else:
            share = max(25, round(total_span * (w / weight_sum)))
            remaining_min = (len(tokens) - idx - 1) * 25
            w_end = min(safe_end - remaining_min, cursor + share)
        out.append(WordTiming(text=tok, start_ms=cursor, end_ms=max(cursor + 20, w_end)))
        cursor = out[-1].end_ms
    return out


def _estimate_word_timings(text: str, duration_ms: int) -> list[WordTiming]:
    return _distribute_words_in_span(text, 0, max(200, int(duration_ms)))


def group_words_into_cues(
    word_timings: list[WordTiming],
    *,
    max_words: int = 6,
    max_chars: int = 42,
    max_gap_ms: int = 450,
) -> list[SubtitleCue]:
    """Groups word timings into crisp subtitle cues respecting punctuation and pause gaps."""
    if not word_timings:
        return []

    cues: list[SubtitleCue] = []
    buf: list[WordTiming] = []
    prev_cue_end = 0

    def _flush() -> None:
        nonlocal buf, prev_cue_end
        if not buf:
            return
        raw_start = max(prev_cue_end, int(buf[0].start_ms))
        raw_end = max(raw_start + 80, int(buf[-1].end_ms))
        cue_text = " ".join(w.text for w in buf).strip()
        if cue_text:
            cues.append(
                SubtitleCue(
                    index=len(cues) + 1,
                    start_ms=raw_start,
                    end_ms=raw_end,
                    text=cue_text,
                    words=list(buf),
                )
            )
            prev_cue_end = raw_end
        buf = []

    for word in word_timings:
        tok = str(word.text or "").strip()
        if not tok:
            continue
        clean_word = WordTiming(
            text=tok,
            start_ms=max(0, int(word.start_ms)),
            end_ms=max(int(word.start_ms) + 20, int(word.end_ms)),
        )
        if buf:
            gap = clean_word.start_ms - buf[-1].end_ms
            projected_chars = sum(len(w.text) for w in buf) + len(buf) + len(tok)
            if (
                gap > max_gap_ms
                or len(buf) >= max(1, max_words)
                or projected_chars > max(12, max_chars)
            ):
                _flush()

        buf.append(clean_word)
        if tok.endswith((".", "!", "?", "…", ";", ":")):
            _flush()

    _flush()
    return cues


def build_timeline_cues(
    scene_results: list[tuple[TimedSpeechResult, int]],
) -> tuple[list[SubtitleCue], list[dict[str, int]]]:
    """Shifts cues and word timings onto a unified multi-scene timeline with pauses."""
    merged_cues: list[SubtitleCue] = []
    scene_markers: list[dict[str, int]] = []
    offset_ms = 0

    for res, pause_ms in scene_results:
        safe_pause = max(0, int(pause_ms))
        speech_dur = max(0, int(res.duration_ms))
        scene_markers.append(
            {
                "start_ms": offset_ms,
                "speech_end_ms": offset_ms + speech_dur,
                "end_ms": offset_ms + speech_dur + safe_pause,
                "pause_ms": safe_pause,
            }
        )
        for cue in res.cues:
            shifted_words = [
                WordTiming(
                    text=w.text,
                    start_ms=w.start_ms + offset_ms,
                    end_ms=w.end_ms + offset_ms,
                )
                for w in cue.words
            ]
            merged_cues.append(
                SubtitleCue(
                    index=len(merged_cues) + 1,
                    start_ms=cue.start_ms + offset_ms,
                    end_ms=cue.end_ms + offset_ms,
                    text=cue.text,
                    words=shifted_words,
                )
            )
        offset_ms += speech_dur + safe_pause

    return merged_cues, scene_markers


def _format_srt_ts(ms: int) -> str:
    safe_ms = max(0, int(ms))
    hours, rem = divmod(safe_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def _format_ass_ts(ms: int) -> str:
    safe_ms = max(0, int(ms))
    hours, rem = divmod(safe_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1_000)
    centis = min(99, millis // 10)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{centis:02d}"


def _escape_ass_text(text: str) -> str:
    escaped = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    escaped = escaped.replace("\\", " ").replace("{", r"\{").replace("}", r"\}")
    return escaped.replace("\n", r"\N")


def format_srt(cues: list[SubtitleCue]) -> str:
    """Formats subtitle cues into standard SubRip (.srt) text."""
    blocks: list[str] = []
    for pos, cue in enumerate(cues, start=1):
        idx = cue.index if cue.index > 0 else pos
        start_s = _format_srt_ts(cue.start_ms)
        end_s = _format_srt_ts(max(cue.start_ms + 50, cue.end_ms))
        blocks.append(f"{idx}\n{start_s} --> {end_s}\n{cue.text.strip()}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def format_ass(
    cues: list[SubtitleCue],
    *,
    width: int = 1920,
    height: int = 1080,
    style_preset: str = "clean_modern",
    highlight_words: bool = True,
) -> str:
    """Formats subtitle cues into Styled ASS v4+ text tailored for 16:9 or 9:16 video."""
    is_vertical = int(height) > int(width)
    preset = str(style_preset or "clean_modern").strip().lower()

    if is_vertical:
        font_size = 62 if preset != "academic_minimal" else 52
        margin_v = 340
        margin_lr = 72
    else:
        font_size = 54 if preset != "academic_minimal" else 46
        margin_v = 68
        margin_lr = 110

    if preset == "bold_reels":
        font_name = "DejaVu Sans"
        bold_flag = -1
        primary = "&H0000E5FF"  # Bright amber/yellow fill when swept
        secondary = "&H00FFFFFF"  # Crisp white before sweep
        outline_col = "&H00121212"
        back_col = "&H80000000"
        border_style = 1
        outline_w = 4
        shadow_d = 1
    elif preset == "academic_minimal":
        font_name = "DejaVu Sans"
        bold_flag = 0
        primary = "&H00FFFFFF"
        secondary = "&H00CBD5E1"
        outline_col = "&H001E293B"
        back_col = "&H990F172A"
        border_style = 3
        outline_w = 2
        shadow_d = 0
    else:  # clean_modern
        font_name = "DejaVu Sans"
        bold_flag = -1
        primary = "&H00FFFFFF"
        secondary = "&H00A5B4FC"
        outline_col = "&H000F172A"
        back_col = "&H70000000"
        border_style = 1
        outline_w = 3
        shadow_d = 1

    header = "\n".join(
        [
            "[Script Info]",
            "Title: Knowly Video Subtitles",
            "ScriptType: v4.00+",
            f"PlayResX: {int(width)}",
            f"PlayResY: {int(height)}",
            "WrapStyle: 0",
            "ScaledBorderAndShadow: yes",
            "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
            "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding",
            f"Style: Default,{font_name},{font_size},{primary},{secondary},{outline_col},{back_col},"
            f"{bold_flag},0,0,0,100,100,0,0,{border_style},{outline_w},{shadow_d},2,{margin_lr},{margin_lr},{margin_v},1",
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        ]
    )

    events: list[str] = []
    for cue in cues:
        start_s = _format_ass_ts(cue.start_ms)
        end_s = _format_ass_ts(max(cue.start_ms + 80, cue.end_ms))
        if highlight_words and cue.words:
            parts: list[str] = []
            for idx, word in enumerate(cue.words):
                cs = max(1, round((word.end_ms - word.start_ms) / 10))
                prefix = "" if idx == 0 else " "
                parts.append(f"{{\\kf{cs}}}{prefix}{_escape_ass_text(word.text)}")
            line_text = "".join(parts)
        else:
            line_text = _escape_ass_text(cue.text)
        events.append(f"Dialogue: 0,{start_s},{end_s},Default,,0,0,0,,{line_text}")

    return header + ("\n" + "\n".join(events) if events else "") + "\n"


async def _stream_edge_tts_with_boundary(
    cleaned_text: str,
    voice: str,
    *,
    boundary: str,
    rate: str = "+0%",
    volume: str = "+0%",
    pitch: str = "+0Hz",
) -> tuple[bytes, list[WordTiming]]:
    communicate = edge_tts.Communicate(
        cleaned_text,
        voice,
        rate=rate,
        volume=volume,
        pitch=pitch,
        boundary=boundary,
    )
    audio_chunks: list[bytes] = []
    raw_timings: list[WordTiming] = []
    async for chunk in communicate.stream():
        ctype = chunk.get("type")
        if ctype == "audio":
            data = chunk.get("data")
            if data:
                audio_chunks.append(bytes(data))
        elif ctype in ("WordBoundary", "SentenceBoundary"):
            tok = str(chunk.get("text") or "").strip()
            offset_ticks = float(chunk.get("offset") or 0.0)
            dur_ticks = float(chunk.get("duration") or 0.0)
            start_ms = max(0, int(round(offset_ticks / 10_000.0)))
            end_ms = max(start_ms + 20, int(round((offset_ticks + dur_ticks) / 10_000.0)))
            if tok:
                raw_timings.append(WordTiming(text=tok, start_ms=start_ms, end_ms=end_ms))
    return b"".join(audio_chunks), raw_timings


async def synthesize_speech_with_timings(
    text: str,
    *,
    voice: str = DEFAULT_VOICE,
    rate: str = "+0%",
    volume: str = "+0%",
    pitch: str = "+0Hz",
    max_words_per_cue: int = 6,
    max_chars_per_cue: int = 42,
    timeout: float = 25.0,
) -> TimedSpeechResult:
    """Synthesizes speech audio and extracts word-level timings and subtitle cues."""
    cleaned = clean_markdown_for_speech(text)
    if not cleaned:
        cleaned = "Содержимое для озвучивания пусто."
    resolved_voice = resolve_voice(voice)

    boundary_type = "WordBoundary"
    audio_bytes, raw_timings = await asyncio.wait_for(
        _stream_edge_tts_with_boundary(
            cleaned,
            resolved_voice,
            boundary="WordBoundary",
            rate=rate,
            volume=volume,
            pitch=pitch,
        ),
        timeout=timeout,
    )

    if audio_bytes and not raw_timings:
        boundary_type = "SentenceBoundary"
        audio_fb, sentence_timings = await asyncio.wait_for(
            _stream_edge_tts_with_boundary(
                cleaned,
                resolved_voice,
                boundary="SentenceBoundary",
                rate=rate,
                volume=volume,
                pitch=pitch,
            ),
            timeout=timeout,
        )
        if audio_fb:
            audio_bytes = audio_fb
        for st in sentence_timings:
            raw_timings.extend(_distribute_words_in_span(st.text, st.start_ms, st.end_ms))

    probed_ms = 0
    if audio_bytes:
        try:
            from app.ffmpeg_engine import probe_audio_duration_ms

            probed_ms = probe_audio_duration_ms(audio_bytes, suffix=".mp3")
        except Exception as exc:
            _log.debug("probe_audio_duration_ms skipped: %s", exc)

    max_word_end = max((w.end_ms for w in raw_timings), default=0)
    duration_ms = max(probed_ms, max_word_end, 200)

    if not raw_timings:
        boundary_type = "estimated"
        raw_timings = _estimate_word_timings(cleaned, duration_ms)

    cues = group_words_into_cues(
        raw_timings,
        max_words=max_words_per_cue,
        max_chars=max_chars_per_cue,
    )
    return TimedSpeechResult(
        audio_bytes=audio_bytes,
        duration_ms=duration_ms,
        voice=resolved_voice,
        text=cleaned,
        word_timings=raw_timings,
        cues=cues,
        boundary_type=boundary_type,
    )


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
