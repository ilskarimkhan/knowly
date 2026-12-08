"""app/reflex_gate.py - Level 1 Fast Semantic Intent Classifier (Reflex Gate).

Provides sub-200ms structured intent extraction using fast NLU models (Groq GPT-OSS /
Gemini 2.5 Flash via JSON Schema Structured Outputs) with deterministic fallback for
offline or high-latency scenarios.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

_log = logging.getLogger("knowly.reflex_gate")


class IntentType(str, Enum):
    CHAT = "chat"
    SOCRATIC_STEP = "socratic_step"
    CREATE_TASK = "create_task"
    GENERATE_VISUAL = "generate_visual"
    MODIFY_VISUAL = "modify_visual"
    RESEARCH = "research"
    WATCH_WEB = "watch_web"
    TRAVEL_CHOICE = "travel_choice"
    STUDY_ARTIFACT = "study_artifact"
    MANAGE_TASKS = "manage_tasks"
    FSRS_REVIEW = "fsrs_review"
    INTEGRATIONS = "integrations"
    PROACTIVE_DIGEST = "proactive_digest"
    NEWS_DIGEST = "news_digest"
    MEDIA_VIDEO = "media_video"
    GENERATE_VIDEO = "generate_video"
    EDIT_ARTIFACT = "edit_artifact"
    PLUGIN_INFO = "plugin_info"
    COMPLEX_AGENTIC = "complex_agentic"


class StructuredIntent(BaseModel):
    intent: IntentType = IntentType.CHAT
    confidence: float = 0.9
    entity: str = ""
    attributes: dict[str, Any] = Field(default_factory=dict)
    is_modification: bool = False
    requires_agentic_loop: bool = False
    direct_reply: str = ""


COLOR_HEX_MAP = {
    "красн": "#DC2626",
    "син": "#2563EB",
    "голуб": "#0284C7",
    "зелен": "#059669",
    "желт": "#D97706",
    "оранжев": "#EA580C",
    "фиолетов": "#7C3AED",
    "черн": "#0F172A",
    "бел": "#FFFFFF",
    "red": "#DC2626",
    "blue": "#2563EB",
    "green": "#059669",
}

COLOR_NAME_MAP = {
    "красн": "red",
    "син": "blue",
    "голуб": "cyan",
    "зелен": "green",
    "желт": "yellow",
    "оранжев": "orange",
    "фиолетов": "purple",
    "черн": "black",
    "бел": "white",
    "red": "red",
    "blue": "blue",
    "green": "green",
    "yellow": "yellow",
}


def _extract_color(text: str) -> str:
    low = text.lower()
    for prefix, name in COLOR_NAME_MAP.items():
        if re.search(rf"\b{re.escape(prefix)}[а-яa-z]*\b", low):
            return name
    return ""


def _extract_color_hex(text: str) -> str:
    name = _extract_color(text)
    if not name:
        return ""
    for prefix, n in COLOR_NAME_MAP.items():
        if n == name and prefix in COLOR_HEX_MAP:
            return COLOR_HEX_MAP[prefix]
    return COLOR_HEX_MAP.get(name, "")


def _extract_schedule_attrs(clean: str) -> dict[str, Any]:
    low = clean.lower()
    subj = "Общее"
    for prefix, label in (
        ("математик", "Математика"),
        ("физик", "Физика"),
        ("биолог", "Биология"),
        ("хим", "Химия"),
        ("информатик", "Информатика"),
        ("язык", "Языки"),
    ):
        if prefix in low:
            subj = label
            break

    duration = 45
    m_dur = re.search(r"на\s+(\d{1,3})\s*(?:мин|минут|ч|час)", low)
    if m_dur:
        val = int(m_dur.group(1))
        duration = val * 60 if "ч" in m_dur.group(0) else val
        duration = max(5, min(duration, 480))

    day_part = (
        "послезавтра" if "послезавтра" in low else ("сегодня" if "сегодня" in low else "завтра")
    )
    time_part = "18:00"
    m_time = re.search(r"(?:в|к|до)\s+(\d{1,2}):(\d{2})", low)
    if m_time:
        hh, mm = int(m_time.group(1)), int(m_time.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            time_part = f"{hh:02d}:{mm:02d}"
    else:
        m_hr = re.search(r"(?:в|к|до)\s+(\d{1,2})\s*(?:ч|час|часов)?\b", low)
        if m_hr:
            hh = int(m_hr.group(1))
            if 0 <= hh <= 23:
                time_part = f"{hh:02d}:00"

    return {
        "title": clean[:100],
        "subject": subj,
        "duration_minutes": duration,
        "deadline": f"{day_part} в {time_part}",
    }


_VIDEO_CREATE_PHRASES = (
    "сделай видео",
    "создай видео",
    "сгенерируй видео",
    "собери видео",
    "сними видео",
    "сделай ролик",
    "создай ролик",
    "сгенерируй ролик",
    "собери ролик",
    "сделай рилс",
    "создай рилс",
    "сделай reels",
    "создай reels",
    "сделай shorts",
    "создай shorts",
    "сделай шортс",
    "создай шортс",
    "launch video",
    "product launch",
    "лаунч видео",
    "лаунч-видео",
    "продукт лаунч",
    "рекламный ролик",
    "промо-ролик",
    "промо ролик",
    "анимационное видео",
    "моушн видео",
    "моушн-видео",
    "create a video",
    "generate a video",
    "make a video",
    "create video",
    "generate video",
    "make a reels",
    "make a short",
    "make a promo video",
)

_VIDEO_CREATE_RX = re.compile(
    r"\b(?:сделай|создай|сгенерируй|собери|запиши|подготовь|сними|make|create|generate)\b"
    r".{0,40}\b(?:видео(?:ролик)?|ролик|видос|reels|рилс|shorts|шортс|video)\b"
)

_VIDEO_CREATE_LEAD_RX = re.compile(
    r"^\s*(?:пожалуйста[,\s]+)?"
    r"(?:сделай|создай|сгенерируй|собери|запиши|подготовь|сними|make|create|generate)\b"
    r".{0,48}\b(?:launch\s+video|product\s+launch|лаунч[- ]?видео|промо[- ]?ролик|рекламн\w*\s+ролик|видео(?:ролик)?|ролик|видос|reels|рилс|shorts|шортс|video)\b"
)

_STUDY_ARTIFACT_LEAD_RX = re.compile(
    r"\b(?:сделай|создай|составь|подготовь|напиши|сгенерируй|сформируй|make|create|generate)\b"
    r".{0,32}\b(?:конспект[а-я]*|презентаци[а-я]*|слайд[а-я]*|pptx|pdf|пдф|docx|xlsx|документ[а-я]*|таблиц[а-я]*|шпаргалк[а-я]*|учебный\s+комплект|study\s+pack)\b"
)

_VIDEO_SOURCE_REF_RX = re.compile(
    r"\b(?:по\s+(?:этому\s+)?(?:видео|ролику)|из\s+(?:этого\s+)?(?:видео|ролика)|на\s+основе\s+(?:видео|ролика)|from\s+this\s+video)\b"
)

_VIDEO_SEARCH_RX = re.compile(
    r"\b(?:найди|поищи|подбери|посоветуй|покажи|скинь)\b"
    r".{0,25}\b(?:видео(?:урок[а-я]*)?|ролик|ютуб|youtube)\b"
)


def _is_video_generation_request(low: str) -> bool:
    if "youtube.com/" in low or "youtu.be/" in low:
        return False
    if _VIDEO_SOURCE_REF_RX.search(low):
        return False
    if re.match(r"^\s*(?:конспект|презентац|pptx|pdf|docx|xlsx)\b", low):
        return False
    if _VIDEO_SEARCH_RX.search(low) and not any(p in low for p in _VIDEO_CREATE_PHRASES):
        return False

    positions: list[int] = []
    m_lead = _VIDEO_CREATE_LEAD_RX.search(low)
    if m_lead:
        positions.append(m_lead.start())
    for phrase in _VIDEO_CREATE_PHRASES:
        idx = low.find(phrase)
        if idx != -1:
            positions.append(idx)
    m_rx = _VIDEO_CREATE_RX.search(low)
    if m_rx:
        positions.append(m_rx.start())
    if not positions:
        return False

    vid_pos = min(positions)
    m_study = _STUDY_ARTIFACT_LEAD_RX.search(low)
    if m_study and m_study.start() <= vid_pos:
        return False
    return True


def _extract_video_generation_topic(clean: str) -> str:
    stripped = re.sub(
        r"^(?:сделай|создай|сгенерируй|собери|запиши|подготовь|сними|make|create|generate)\s+"
        r"(?:мне\s+|пожалуйста\s+)?"
        r"(?:(?:a|an)\s+)?"
        r"(?:(?:коротк[а-я]+|обучающ[а-я]+|рекламн[а-я]+|анимационн[а-я]+|моушн[- ]?графическ[а-я]+|информативн[а-я]+|развлекательн[а-я]+|вертикальн[а-я]+|горизонтальн[а-я]+|продуктов[а-я]*|презентационн[а-я]*|динамичн[а-я]*|эффектн[а-я]*|крут[а-я]*|ярк[а-я]*|стильн[а-я]*|объясняющ[а-я]*|short|educational|promo|launch|product|лаунч|animated)\s+)*"
        r"(?:видео(?:ролик)?|ролик|reels|рилс|shorts|шортс|video)\s*"
        r"(?:(?:для\s+(?:reels|рилс|shorts|шортс|tiktok|youtube|ютуб)\s*)?"
        r"(?:в\s+формате\s+(?:16:9|9:16)\s*)?"
        r"(?:по\s+теме|на\s+тему|про|о|об|для|about|on|for)\s+)?",
        "",
        clean.strip(),
        flags=re.IGNORECASE,
    ).strip(" :.,;?!\"'«»")
    if stripped.lower() in ("видео", "ролик", "video", "reels", "shorts", "рилс", "шортс", ""):
        return ""
    return stripped[:180]


_EDIT_HISTORY_OR_ROLLBACK_PHRASES = (
    "история версий",
    "историю версий",
    "истории версий",
    "покажи версии",
    "какие версии",
    "список версий",
    "откати версию",
    "откати назад",
    "верни прошлую версию",
    "верни предыдущую версию",
    "верни версию",
    "отмени последнюю правку",
    "отмени правку",
    "rollback",
)

_EDIT_ARTIFACT_PATTERNS = (
    re.compile(
        r"\b(?:переделай|измени|обнови|поменяй|удали|убери|сократи|дополни|исправь|добавь)\b.{0,32}\bслайд[а-я]*\b"
    ),
    re.compile(
        r"\bслайд[а-я]*\s*(?:№|#)?\d+\b.{0,28}\b(?:переделай|измени|удали|сократи|обнови)\b"
    ),
    re.compile(
        r"\b(?:пересними|переделай|измени|обнови|поменяй|удали|убери|добавь|сократи)\b.{0,32}\bсцен[а-я]*\b"
    ),
    re.compile(r"\b(?:смени|поменяй|измени|переключи)\b.{0,22}\bголос[а-я]*\b"),
    re.compile(
        r"\b(?:убери|выключи|включи|отключи)\b.{0,22}\b(?:субтитр[а-я]*|фонов\w*\s+музык[а-я]*|музык[а-я]*)\b"
    ),
    re.compile(
        r"\b(?:сократи|упрости|дополни|переделай|исправь)\b.{0,24}\b(?:конспект|документ|презентац|аудио)\b"
    ),
)


def _is_artifact_edit_request(low: str) -> bool:
    if any(w in low for w in ("перекрась", "на этом фото", "поезд", "вектор")):
        return False
    if any(p in low for p in _EDIT_HISTORY_OR_ROLLBACK_PHRASES):
        return True
    if any(w in low for w in ("другой голос", "голос на женск", "голос на мужск")):
        return True
    return any(rx.search(low) for rx in _EDIT_ARTIFACT_PATTERNS)


def _detect_subject(low: str) -> str:
    for prefix, label in (
        ("математик", "Математика"),
        ("алгебр", "Математика"),
        ("геометр", "Математика"),
        ("физик", "Физика"),
        ("кулон", "Физика"),
        ("кинематик", "Физика"),
        ("ньютон", "Физика"),
        ("биолог", "Биология"),
        ("фотосинтез", "Биология"),
        ("клеточн", "Биология"),
        ("хим", "Химия"),
        ("информатик", "Информатика"),
        ("истор", "История"),
        ("психолог", "Психология"),
        ("фокусир", "Психология"),
        ("памят", "Психология"),
        ("язык", "Языки"),
        ("англ", "Языки"),
    ):
        if prefix in low:
            return label
    if re.search(r"\bзакон[а-я]*\s+ома?\b|\bома\b", low):
        return "Физика"
    return "Общее"


def clean_research_topic(raw_text: str) -> str:
    """Strips conversational boilerplate, action requests, formats, slide counts,
    style wrappers, and talk prepositions, leaving the pure educational/scientific topic.
    e.g. 'Сделай презентацию на 6 слайдов в минималистичном стиле по квантовой физике'
    -> 'Квантовая физика'
    e.g. 'Сделай презентацию в очень дизайнерском стиле по выступлению на тему Как фокусироваться'
    -> 'Как фокусироваться'
    """
    if not raw_text:
        return ""
    topic = raw_text.strip()
    topic = re.sub(
        r"^(?:пожалуйста\s+)?(?:сделай|создай|составь|подготовь|напиши|сгенерируй|проведи|выполни|организуй|покажи|дай|исследуй|расскажи|нарисуй|собери|оформи)\s+",
        "",
        topic,
        flags=re.IGNORECASE,
    )
    # 2. Slide / page counts FIRST (e.g. "на 6 слайдов", "из 10 слайдов", "6 слайдов", "на 8 страниц")
    topic = re.sub(
        r"\b(?:на|из)?\s*\d+\s*(?:слайд[а-я]*|страниц[а-я]*|стр)\b",
        " ",
        topic,
        flags=re.IGNORECASE,
    )
    # 3. Modifiers and format words
    topic = re.sub(
        r"\b(?:комплексн[а-я]*|глубок[а-я]*|подробн[а-я]*|полн[а-я]*|научн[а-я]*|академическ[а-я]*|красив[а-я]*|классн[а-я]*)\s+",
        "",
        topic,
        flags=re.IGNORECASE,
    )
    topic = re.sub(
        r"\b(?:исследовани[ея]|ресерч|презентаци[юя]|слайд[ыа-я]*|конспект[а-я]*|суперконспект[а-я]*|оқулық[а-я]*|учебник[а-я]*|пособи[ея]|методичк[уа]|отч[её]т[а-я]*|доклад[а-я]*|стать[юя]|шпаргалк[уа]|памятк[уа]|материал[ыа-я]*)\b",
        " ",
        topic,
        flags=re.IGNORECASE,
    )
    # Style descriptions (e.g. "в минималистичном стиле", "в очень дизайнерском стиле", "в светлом стиле")
    topic = re.sub(
        r"\bв\s+(?:очень\s+)?(?:минималистичн[а-я]*|дизайнерск[а-я]*|современн[а-я]*|строг[а-я]*|темн[а-я]*|светл[а-я]*|академическ[а-я]*|бизнес|премиум|ярк[а-я]*|стильн[а-я]*)\s+стиле\b",
        " ",
        topic,
        flags=re.IGNORECASE,
    )
    topic = re.sub(r"\bстил[еья]\s+[а-я]+\b", " ", topic, flags=re.IGNORECASE)
    # Speech / presentation context (e.g. "по выступлению", "для выступления", "для доклада", "к уроку")
    topic = re.sub(
        r"\b(?:по|для|к|на)\s+(?:выступлени[юя]|вебинар[а-я]*|доклад[а-я]*|урок[а-я]*|лекци[юя]|заняти[ея]|семинар[а-я]*)\b",
        " ",
        topic,
        flags=re.IGNORECASE,
    )
    # Leading connectors and topic prepositions
    topic = re.sub(r"^\s*(?:и\s+|а\s+также\s+|с\s+)", "", topic, flags=re.IGNORECASE)
    topic = re.sub(r"\b(?:по\s+теме|на\s+тему|про|по|о|об)\b:?", " ", topic, flags=re.IGNORECASE)
    # Formats and file extensions
    topic = re.sub(
        r"\b(?:в\s+формате|в\s+виде|в\s+pptx|в\s+pdf|в\s+пдф|в\s+docx|в\s+xlsx|pptx|powerpoint|pdf|пдф|docx|xlsx|html|mp3)\b",
        " ",
        topic,
        flags=re.IGNORECASE,
    )
    topic = re.sub(r"\s+", " ", topic).strip(" :.,;!?\"'»«-")
    # Normalize common dative/prepositional endings to nominative
    topic = re.sub(r"\b([а-яё]+)ой\s+([а-яё]+)(?:е|а)\b", r"\1ая \2а", topic, flags=re.IGNORECASE)
    topic = re.sub(r"\b([а-яё]+)ому\s+([а-яё]+)ю\b", r"\1ое \2е", topic, flags=re.IGNORECASE)
    if topic:
        topic = topic[:1].upper() + topic[1:]
    return topic or raw_text.strip()[:100]


def _is_non_task_completion_phrase(text: str) -> bool:
    return bool(
        re.search(
            r"\b(?:перевод\s+в\s+си|в\s+си|расч[её]т|подстановк|замен|вывод|уравнени|формул)\b",
            text,
            re.IGNORECASE,
        )
    )


def _is_external_export_phrase(low: str) -> bool:
    return bool(
        re.search(
            r"(?:экспортир|выгрузи|сохрани|синхрониз)\w*.*?\b(?:notion|ноушен|ноушн|google\s*docs|google|гугл)\b",
            low,
        )
    )


def extract_strict_study_topic(raw_text: str) -> str:
    """Returns empty string when query only contains artifact request/pronouns with no concrete topic."""
    if not raw_text:
        return ""
    from app.session_context import is_placeholder_topic

    cleaned = clean_research_topic(raw_text)
    if is_placeholder_topic(cleaned) or is_placeholder_topic(raw_text):
        return ""
    return cleaned


def _extract_study_artifact_attrs(clean: str) -> dict[str, Any]:
    low = clean.lower()
    table_type = "auto"
    if any(
        k in low
        for k in (
            "учебный комплект",
            "учебный набор",
            "полный набор",
            "набор материалов",
            "стади-пак",
            "стади пак",
            "study pack",
            "все материалы",
            "пак материалов",
            "комплект материалов",
            "полный набор",
            "набор материалов",
            "все форматы",
            "zip",
            "архив материалов",
        )
    ):
        fmt = "bundle"
    elif any(
        k in low
        for k in (
            "чек-лист",
            "чеклист",
            "список дел",
            "список задач",
            "трекер задач",
            "план подготовки",
            "план повторения",
            "список задач",
            "трекер задач",
            "план подготовки",
            "план повторения",
        )
    ):
        fmt = "xlsx"
        table_type = "checklist"
    elif any(k in low for k in ("pptx", "презентац", "слайд", "powerpoint")):
        if any(k in low for k in ("pdf", "пдф")):
            fmt = "presentation_pdf"
        else:
            fmt = "pptx"
    elif any(k in low for k in ("xlsx", "excel", "эксель", "расчетн", "расчётн", "таблиц")):
        fmt = "xlsx"
    elif any(k in low for k in ("docx", "ворд", "word")):
        fmt = "docx"
    elif any(k in low for k in ("html", "веб-конспект", "веб конспект")):
        fmt = "html"
    elif any(k in low for k in ("аудио", "mp3", "мп3", "озвуч", "подкаст", "голосов")):
        fmt = "audio"
    else:
        fmt = "pdf"

    topic = extract_strict_study_topic(clean)
    detected_subj = _detect_subject(low)
    if detected_subj == "Общее":
        detected_subj = ""

    return {
        "format": fmt,
        "table_type": table_type,
        "topic": topic[:120],
        "subject": detected_subj,
        "raw_query": clean,
    }


def _count_distinct_action_buckets(low: str, has_url: bool) -> int:
    """Counts distinct macro-tool action categories present in a single user utterance."""
    buckets = 0
    if has_url and any(
        kw in low for kw in ("следи", "отслеживай", "монитор", "проверяй", "проверь сайт")
    ):
        buckets += 1
    if any(
        kw in low
        for kw in (
            "найди информацию",
            "проведи исследование",
            "исследуй",
            "deep research",
            "сделай ресерч",
            "ресерч",
            "исследование",
        )
    ):
        buckets += 1
    if any(
        kw in low
        for kw in (
            "запланируй",
            "добавь в календарь",
            "добавь задачу",
            "поставь занятие",
            "спланируй",
            "добавь подготовк",
        )
    ):
        buckets += 1
    if any(
        kw in low
        for kw in (
            "нарисуй",
            "изобрази",
            "сделай инфографик",
            "иллюстрац",
            "2д-схем",
            "2д схем",
            "схему",
            "сделай фото",
        )
    ):
        buckets += 1
    is_research_action = any(
        kw in low
        for kw in (
            "найди информацию",
            "проведи исследование",
            "исследуй тему",
            "исследуй ",
            "исследуй",
            "deep research",
            "сделай ресерч",
            "ресерч",
            "научный ресерч",
            "исследование по теме",
            "исследование",
        )
    )
    has_presentation_request = any(
        kw in low for kw in ("презентаци", "pptx", "слайд", "powerpoint")
    )
    if (has_presentation_request or not is_research_action) and any(
        kw in low
        for kw in (
            "составь конспект",
            "сделай конспект",
            "создай конспект",
            "подготовь конспект",
            "презентаци",
            "pptx",
            "docx",
            "pdf",
            "пдф",
            "xlsx",
            "excel",
            "эксель",
            "html",
            "аудио-урок",
            "аудиоурок",
            "аудио конспект",
            "аудиоконспект",
        )
    ):
        buckets += 1
    if any(
        kw in low
        for kw in ("сравни отели", "сравни билеты", "сравни варианты", "матрица сравнения")
    ):
        buckets += 1
    is_spreadsheet_list = any(
        w in low for w in ("excel", "xlsx", "эксель", "таблиц", "чек-лист", "чеклист")
    )
    if (
        any(
            kw in low
            for kw in (
                "покажи мои задачи",
                "мои задачи",
                "список задач" if not is_spreadsheet_list else "__skip__",
                "активные задачи",
                "завершил задачу",
            )
        )
        or (
            any(kw in low for kw in ("я сделал ", "выполнил "))
            and not _is_non_task_completion_phrase(low)
        )
        or ("перенеси " in low and "невыполненн" not in low)
    ):
        buckets += 1
    if any(
        kw in low
        for kw in (
            "что повторить",
            "карточки к повторению",
            "интервальное повторение",
            "повторить по карточкам",
            "сессия повторения",
        )
    ):
        buckets += 1
    if any(
        kw in low
        for kw in (
            "помоги решить",
            "разбери задачу",
            "начни разбор задачи",
            "разбор задачи по шагам",
        )
    ):
        buckets += 1
    if _is_external_export_phrase(low) or any(
        kw in low
        for kw in (
            "покажи интеграции",
            "подключенные сервисы",
            "подключи google",
            "подключи notion",
            "подключи github",
            "репозитории github",
        )
    ):
        buckets += 1
    if any(
        kw in low
        for kw in (
            "утренний дайджест",
            "утренний брифинг",
            "вечерний разбор",
            "вечерний дайджест",
            "итоги дня",
            "перенеси невыполненное",
        )
    ):
        buckets += 1
    if any(
        kw in low
        for kw in (
            "учебные новости",
            "дайджест новостей",
            "новости по науке",
            "новости образования",
        )
    ):
        buckets += 1
    if any(
        kw in low
        for kw in (
            "youtube",
            "youtu.be",
            "ютуб",
            "транскрипт",
            "unity",
            "юнити",
            "teams",
            "тимс",
            "инстаграм",
            "instagram",
            "esp32",
            "arduino",
            "датчик",
            "сенсор",
            "телеметри",
        )
    ):
        buckets += 1
    return buckets


def extract_deterministic_intent(
    user_text: str,
    recent_context: str = "",
    active_visual: Any = None,
) -> StructuredIntent:
    """Fast, zero-latency rule-based classifier used as primary filter and resilient fallback."""
    clean = user_text.strip()
    low = clean.lower()

    from app.session_context import detect_visual_entity

    entity = detect_visual_entity(clean)
    if not entity and active_visual and isinstance(active_visual, dict):
        entity = active_visual.get("entity", "")

    # 1. Complex multi-step agentic signals (both URL and non-URL compound requests!)
    m_url = re.search(r"https?://[^\s,;)»\"]+", clean)
    has_url = m_url is not None
    is_video_gen = _is_video_generation_request(low)
    has_explicit_multi_step_with_video = has_url or any(
        c in low
        for c in (
            "и составь конспект",
            "и сделай презентаци",
            "и проведи исследование",
            "и добавь в календарь",
            "и запланируй",
            "и спланируй",
            "и что повторить",
            "и начни разбор",
            "а потом ",
            "а затем ",
            "сначала ",
        )
    )
    is_pure_video_gen = is_video_gen and not has_explicit_multi_step_with_video
    has_compound_connector = any(
        conj in low
        for conj in (
            "если изменилось",
            "если обновилось",
            "и составь конспект",
            "и сделай презентаци",
            "и презентаци",
            "и слайд",
            "и проведи исследование",
            "и исследование",
            "и ресерч",
            "и добавь в календарь",
            "и запланируй",
            "и спланируй",
            "и что повторить",
            "и начни разбор",
            "а потом ",
            "а затем ",
            "сначала ",
        )
    )
    distinct_buckets = _count_distinct_action_buckets(low, has_url)
    if not is_pure_video_gen and (
        distinct_buckets >= 2 or (has_compound_connector and distinct_buckets >= 1)
    ):
        clean_top = clean_research_topic(clean)
        return StructuredIntent(
            intent=IntentType.COMPLEX_AGENTIC,
            confidence=0.95,
            entity=entity,
            attributes={
                "url": m_url.group(0) if m_url else "",
                "raw_query": clean,
                "topic": clean_top,
                "subject": _detect_subject(low),
            },
            requires_agentic_loop=True,
        )

    # 2. Web Watcher intent
    if has_url and any(
        kw in low for kw in ("следи", "отслеживай", "монитор", "проверяй страницу", "проверь сайт")
    ):
        return StructuredIntent(
            intent=IntentType.WATCH_WEB,
            confidence=0.95,
            attributes={"url": m_url.group(0) if m_url else ""},
            requires_agentic_loop=False,
        )

    # 2.0. Plugins and MCP dashboard / query intent
    if any(
        kw in low
        for kw in (
            "какие плагины",
            "список плагинов",
            "какие есть плагины",
            "покажи плагины",
            "плагины и mcp",
            "список mcp",
            "какие mcp",
            "что умеешь подключать",
            "что ты умеешь подключать",
            "панель плагинов",
            "каталог плагинов",
        )
    ) or clean.strip().lower() in ("/plugins", "/mcp"):
        return StructuredIntent(
            intent=IntentType.PLUGIN_INFO,
            confidence=0.98,
            requires_agentic_loop=False,
        )

    # 2.1. External integrations & plugins intent (YouTube, Unity, Teams, Instagram, IoT devices)
    if not is_pure_video_gen and any(
        kw in low
        for kw in (
            "youtube.com",
            "youtu.be",
            "ютуб",
            "транскрипт видео",
            "сцену в unity",
            "в unity",
            "в юнити",
            "в teams",
            "в тимс",
            "канал teams",
            "в instagram",
            "в инстаграм",
            "пост в инстаграм",
            "esp32",
            "arduino",
            "телеметрия с устройства",
            "датчик температуры",
        )
    ):
        return StructuredIntent(
            intent=IntentType.COMPLEX_AGENTIC,
            confidence=0.95,
            entity=entity,
            attributes={"url": m_url.group(0) if m_url else "", "raw_query": clean},
            requires_agentic_loop=True,
        )

    # 3. Travel & MCDA smart choice intent
    if any(
        kw in low
        for kw in (
            "сравни отели",
            "выбрать отель",
            "сравни билеты",
            "сравни коворкинг",
            "какой ноутбук выбрать",
            "сравни варианты",
            "матрица сравнения",
        )
    ):
        return StructuredIntent(
            intent=IntentType.TRAVEL_CHOICE,
            confidence=0.92,
            attributes={"query": clean},
            requires_agentic_loop=False,
        )

    # 4. Modification of active visual (Coreferences) & color changes
    color_val = _extract_color(low)
    has_color_request = bool(color_val) and any(
        kw in low
        for kw in (
            "сделай",
            "покрась",
            "перекрась",
            "измени цвет",
            "поменяй цвет",
            "цвет",
            "красным",
            "синим",
            "зеленым",
            "желтым",
            "черным",
        )
    )
    is_missing_element_complaint = (
        "не вижу" in low or "где " in low or "почему нет" in low
    ) and any(w in low for w in ("фото", "картинк", "схем", "рисунк", "график"))
    is_visual_mod_phrase = any(
        kw in low
        for kw in (
            "на этом фото",
            "на этой схеме",
            "на картинке",
            "сделай его",
            "сделай её",
            "перекрась",
            "поменяй цвет",
            "измени цвет",
            "добавь силу",
            "добавь ускорение",
            "добавь вектор",
            "включи больше",
            "убери силу",
        )
    )

    is_mod = (
        (
            bool(active_visual)
            and (is_visual_mod_phrase or has_color_request or is_missing_element_complaint)
        )
        or has_color_request
        or is_missing_element_complaint
        or any(
            kw in low
            for kw in (
                "перекрась в",
                "поменяй цвет",
                "сделай поезд красным",
                "сделай вагон синим",
            )
        )
    )

    if not is_pure_video_gen and is_mod:
        attrs: dict[str, Any] = {"raw_query": clean}
        if color_val:
            attrs["color"] = color_val
            attrs["color_hex"] = _extract_color_hex(low) or color_val

        if "график" in low:
            detected_ent = "график"
        elif entity:
            detected_ent = entity
        elif active_visual and isinstance(active_visual, dict) and active_visual.get("entity"):
            detected_ent = active_visual["entity"]
        else:
            detected_ent = "тело m"

        return StructuredIntent(
            intent=IntentType.MODIFY_VISUAL,
            confidence=0.94,
            entity=detected_ent,
            attributes=attrs,
            is_modification=True,
            requires_agentic_loop=False,
        )

    # 5. Integrations Hub (Google, Notion, GitHub)
    if _is_external_export_phrase(low) or any(
        kw in low
        for kw in (
            "интеграц",
            "подключенные сервисы",
            "подключи google",
            "подключи гугл",
            "подключи notion",
            "подключи github",
            "репозитори",
            "экспорт в notion",
            "экспорт в google",
        )
    ):
        target = "hub"
        if any(w in low for w in ("google", "гугл", "docs", "докс", "calendar", "drive")):
            target = "google"
        elif any(w in low for w in ("notion", "ноушен", "ноушн")):
            target = "notion"
        elif any(w in low for w in ("github", "гитхаб", "репозитор")):
            target = "github"

        if _is_external_export_phrase(low) or any(
            w in low for w in ("экспорт", "выгрузи", "синхрониз")
        ):
            action = "export_doc"
        elif (
            "репозитор" in low
            or target == "github"
            and "подключи" not in low
            and "статус" not in low
        ):
            action = "list_repos" if "репозитор" in low else "status"
        else:
            action = "status"

        return StructuredIntent(
            intent=IntentType.INTEGRATIONS,
            confidence=0.93,
            attributes={"target": target, "action": action, "raw_query": clean},
            requires_agentic_loop=False,
        )

    # 6. Proactive Digest (morning briefing / evening review)
    if any(
        kw in low
        for kw in (
            "утренний дайджест",
            "утренний брифинг",
            "вечерний разбор",
            "вечерний дайджест",
            "итоги дня",
            "перенеси невыполненное",
        )
    ):
        digest_type = (
            "evening"
            if any(w in low for w in ("вечер", "итог", "перенеси невыполненное"))
            else "morning"
        )
        return StructuredIntent(
            intent=IntentType.PROACTIVE_DIGEST,
            confidence=0.93,
            attributes={"digest_type": digest_type, "raw_query": clean},
            requires_agentic_loop=False,
        )

    # 7. Curated Educational News Digest
    if any(
        kw in low
        for kw in (
            "учебные новости",
            "дайджест новостей",
            "новости по науке",
            "новости науки",
            "новости образования",
            "свежие новости",
        )
    ):
        m_topic = re.search(r"новост[а-я]*\s+(?:по|про|о)\s+(.+)$", clean, re.IGNORECASE)
        topic = m_topic.group(1).strip(" :.,;!?") if m_topic else ""
        return StructuredIntent(
            intent=IntentType.NEWS_DIGEST,
            confidence=0.92,
            attributes={"topic": topic, "raw_query": clean},
            requires_agentic_loop=False,
        )

    # 8. FSRS Spaced Repetition Review
    if any(
        kw in low
        for kw in (
            "что повторить",
            "карточки к повторению",
            "интервальное повторение",
            "повторить по карточкам",
            "сессия повторения",
            "какие карточки повторить",
        )
    ):
        return StructuredIntent(
            intent=IntentType.FSRS_REVIEW,
            confidence=0.93,
            attributes={"query": clean},
            requires_agentic_loop=False,
        )

    # 9. Manage Tasks (list / complete / postpone)
    is_spreadsheet_tasklist = any(
        w in low for w in ("xlsx", "excel", "эксель", "таблиц", "скачать")
    ) or any(
        kw in low
        for kw in (
            "сделай список задач",
            "составь список задач",
            "создай список задач",
            "чек-лист",
            "чеклист",
        )
    )
    if not is_spreadsheet_tasklist and any(
        kw in low
        for kw in (
            "покажи мои задачи",
            "мои задачи",
            "список задач",
            "какие у меня задачи",
            "активные задачи",
        )
    ):
        return StructuredIntent(
            intent=IntentType.MANAGE_TASKS,
            confidence=0.93,
            attributes={"operation": "list", "query": ""},
            requires_agentic_loop=False,
        )

    m_comp = re.match(
        r"^(?:я\s+)?(?:сделал[а-я]?|выполнил[а-я]?|завершил[а-я]?|закончил[а-я]?)\s+(.+)$",
        clean,
        re.IGNORECASE,
    )
    if m_comp and not clean.endswith("?") and not _is_non_task_completion_phrase(m_comp.group(1)):
        return StructuredIntent(
            intent=IntentType.MANAGE_TASKS,
            confidence=0.91,
            attributes={"operation": "complete", "query": m_comp.group(1).strip(" :.,;!")},
            requires_agentic_loop=False,
        )

    m_post = re.match(
        r"^(?:перенеси|отложи)(?:\s+задачу)?\s+(.+)$",
        clean,
        re.IGNORECASE,
    )
    if m_post and not clean.endswith("?") and "невыполненн" not in low:
        post_query = re.sub(
            r"\s+на\s+(?:завтра|послезавтра|сегодня|час).*$",
            "",
            m_post.group(1),
            flags=re.IGNORECASE,
        ).strip(" :.,;!")
        return StructuredIntent(
            intent=IntentType.MANAGE_TASKS,
            confidence=0.9,
            attributes={"operation": "postpone", "query": post_query or m_post.group(1).strip()},
            requires_agentic_loop=False,
        )

    # 9a. Surgical Dirty-Node Artifact Edits & Version Rollback
    if not is_pure_video_gen and _is_artifact_edit_request(low):
        return StructuredIntent(
            intent=IntentType.EDIT_ARTIFACT,
            confidence=0.95,
            attributes={"instruction": clean, "raw_query": clean},
            is_modification=True,
            requires_agentic_loop=False,
        )

    # 9b. Video Generation Pipeline (16:9 & 9:16, 8 genres)
    if is_video_gen:
        from app.video_schema import detect_video_intent_defaults

        defaults = detect_video_intent_defaults(clean)
        vid_topic = _extract_video_generation_topic(clean)
        return StructuredIntent(
            intent=IntentType.GENERATE_VIDEO,
            confidence=0.94,
            attributes={
                "topic": vid_topic,
                "style": defaults["style"],
                "aspect_ratio": defaults["aspect_ratio"],
                "language": defaults["language"],
                "raw_query": clean,
            },
            requires_agentic_loop=False,
        )

    # 10. Study Artifacts (PPTX, PDF, DOCX, HTML, XLSX, MP3 Audio, Study Pack ZIP)
    is_research_request = any(
        kw in low
        for kw in (
            "ресерч",
            "исследуй",
            "исследование",
            "deep research",
            "найди информацию",
            "научный обзор",
        )
    )
    if not is_research_request and any(
        kw in low
        for kw in (
            "учебный комплект",
            "учебный набор",
            "стади-пак",
            "стади пак",
            "study pack",
            "все материалы",
            "пак материалов",
            "комплект материалов",
            "полный набор",
            "набор материалов",
            "все форматы",
            "презентац",
            "pptx",
            "powerpoint",
            "конспект",
            "суперконспект",
            "оқулық",
            "учебник",
            "пособие",
            "методичка",
            "тжб",
            "соч",
            "бжб",
            "сор",
            "шпаргалк",
            "памятк",
            "docx",
            "ворд",
            "word",
            "pdf",
            "пдф",
            "xlsx",
            "excel",
            "эксель",
            "расчетную таблицу",
            "расчётную таблицу",
            "чек-лист",
            "чеклист",
            "список дел",
            "список задач",
            "трекер задач",
            "план подготовки",
            "план повторения",
            "html",
            "аудио-урок",
            "аудиоурок",
            "аудио конспект",
            "аудиоконспект",
            "озвучь",
        )
    ):
        return StructuredIntent(
            intent=IntentType.STUDY_ARTIFACT,
            confidence=0.92,
            entity=entity,
            attributes=_extract_study_artifact_attrs(clean),
            requires_agentic_loop=False,
        )

    # 11. Visual generation (diagram / 2D / photo / scheme / web image search)
    if any(
        kw in low
        for kw in (
            "нарисуй",
            "изобрази",
            "схема",
            "схему",
            "чертеж",
            "чертёж",
            "2д",
            "2d",
            "инфографик",
            "фото с объяснением",
            "сделай фото поезда",
            "найди фото",
            "скинь фото",
            "покажи фото",
            "найди картинку",
            "скинь картинку",
            "покажи картинку",
            "найди изображение",
            "найди схему",
            "покажи схему",
            "рисунок",
            "векторы кинематики",
        )
    ):
        color = _extract_color(low)
        attrs = {"raw_query": clean}
        if color:
            attrs["color"] = color
            attrs["color_hex"] = _extract_color_hex(low) or color
        return StructuredIntent(
            intent=IntentType.GENERATE_VISUAL,
            confidence=0.9,
            entity=entity or "физический объект",
            attributes=attrs,
            is_modification=False,
            requires_agentic_loop=False,
        )

    # 12. Socratic tutoring / problem solving
    is_pure_conceptual_explanation = (
        bool(re.match(r"^(?:объясни|расскажи|что\s+такое)\b", low))
        and "задач" not in low
        and not re.search(r"\d", low)
    )
    if not is_pure_conceptual_explanation and any(
        kw in low
        for kw in (
            "помоги решить",
            "как решить",
            "разбери задачу",
            "задача по физике",
            "задача по математике",
            "объясни задачу",
            "второй закон ньютона",
            "закон сохранения",
        )
    ):
        return StructuredIntent(
            intent=IntentType.SOCRATIC_STEP,
            confidence=0.91,
            entity=entity,
            attributes={"query": clean, "subject": _detect_subject(low)},
            requires_agentic_loop=False,
        )

    # 13. Task scheduling
    if any(
        kw in low
        for kw in (
            "запланируй",
            "добавь задачу",
            "поставь занятие",
            "создай задачу",
            "напомни в",
            "завтра в",
            "сегодня в",
        )
    ) and any(kw in low for kw in ("завтра", "сегодня", "минут", "мин", ":", "в ", "на ")):
        return StructuredIntent(
            intent=IntentType.CREATE_TASK,
            confidence=0.9,
            attributes=_extract_schedule_attrs(clean),
            requires_agentic_loop=False,
        )

    # 14. Deep research
    if any(
        kw in low
        for kw in (
            "найди информацию",
            "проведи исследование",
            "исследуй тему",
            "исследуй ",
            "исследуй",
            "deep research",
            "сделай ресерч",
            "проведи глубокий ресерч",
            "глубокий ресерч",
            "ресерч",
            "научный ресерч",
            "исследование по теме",
            "исследование",
        )
    ):
        export_fmt = (
            "pdf" if any(w in low for w in ("pdf", "пдф", "документ", "отчет", "файл")) else ""
        )
        clean_top = clean_research_topic(clean)
        return StructuredIntent(
            intent=IntentType.RESEARCH,
            confidence=0.88,
            attributes={
                "query": clean_top,
                "topic": clean_top,
                "subject": _detect_subject(low),
                "export_format": export_fmt,
            },
            requires_agentic_loop=False,
        )

    # 15. Educational Video Search & Recommendation
    if any(
        kw in low
        for kw in (
            "найди видео",
            "поищи видео",
            "покажи видео",
            "скинь видео",
            "подбери видео",
            "посоветуй видео",
            "видеоурок",
            "видео урок",
            "видео про ",
            "видео по ",
            "ролик про ",
            "ролик по ",
            "ютуб про ",
            "ютуб по ",
        )
    ) or (
        ("youtube.com/" in low or "youtu.be/" in low)
        and "конспект" not in low
        and "презентац" not in low
    ):
        vid_topic = re.sub(
            r"^(?:найди|поищи|покажи|скинь|подбери|посоветуй)\s+(?:обучающ[а-я]*\s+)?(?:видео(?:урок[и]?)?|ролик[и]?|ютуб)\s*(?:по|про|о|об|на\s+тему)?\s*",
            "",
            clean,
            flags=re.IGNORECASE,
        ).strip(" :.,;?")
        return StructuredIntent(
            intent=IntentType.MEDIA_VIDEO,
            confidence=0.91,
            attributes={
                "topic": (vid_topic or clean)[:120],
                "subject": "" if _detect_subject(low) == "Общее" else _detect_subject(low),
                "raw_query": clean,
            },
            requires_agentic_loop=False,
        )

    return StructuredIntent(
        intent=IntentType.CHAT,
        confidence=0.85,
        direct_reply="",
        requires_agentic_loop=False,
    )


async def _call_llm_classifier(
    user_text: str,
    recent_context: str = "",
    active_visual: Any = None,
    timeout_seconds: float = 0.35,
) -> StructuredIntent:
    """Calls fast NLU LLM via native JSON Schema Structured Output (`chat_structured`)."""
    from app.ai_router import FreeAIRouter

    router = FreeAIRouter()
    system_prompt = (
        "You are the Reflex Gate of Knowly AI assistant. Classify the user query into a StructuredIntent JSON.\n"
        "Use <working_memory> in the context to understand pronouns like 'её', 'туда', 'оны', 'it', 'there'.\n"
        "Set requires_agentic_loop=true and intent='complex_agentic' whenever the user requests 2+ distinct actions "
        "in a single message (e.g. research + schedule, watch URL + schedule, visual + quiz)."
    )
    ctx_info = f"Recent context:\n{recent_context}\n" if recent_context else ""
    visual_info = f"Active visual: {active_visual}\n" if active_visual else ""
    user_msg = f"{ctx_info}{visual_info}User input: {user_text}"

    async with asyncio.timeout(timeout_seconds):
        return await router.chat_structured(
            StructuredIntent,
            user_msg,
            system_prompt=system_prompt,
            temperature=0.1,
            max_tokens=512,
            role="fast_nlu",
        )


async def classify_intent_fast(
    user_text: str,
    recent_context: str = "",
    active_visual: Any = None,
    timeout_ms: int = 350,
    allow_cloud: bool = True,
) -> StructuredIntent:
    """Sub-200ms structured intent classifier combining fast Structured Outputs with resilient fallback."""
    deterministic = extract_deterministic_intent(user_text, recent_context, active_visual)
    if deterministic.intent != IntentType.CHAT:
        return deterministic

    low = user_text.strip().lower()
    if (
        not allow_cloud
        or os.getenv("KNOWLY_OFFLINE") == "1"
        or any(
            low.startswith(g)
            for g in (
                "привет",
                "здравств",
                "добрый день",
                "добрый вечер",
                "что ты умеешь",
                "кто ты",
            )
        )
    ):
        return deterministic

    try:
        llm_intent = await _call_llm_classifier(
            user_text,
            recent_context=recent_context,
            active_visual=active_visual,
            timeout_seconds=timeout_ms / 1000.0,
        )
        if not llm_intent.entity and deterministic.entity:
            llm_intent.entity = deterministic.entity
        return llm_intent
    except Exception as exc:
        _log.debug("Reflex Gate fast LLM bypassed or timed out (%s), using deterministic rule", exc)
        return deterministic
