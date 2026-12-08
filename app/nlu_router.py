"""app/nlu_router.py - Hybrid structured LLM-NLU + deterministic multilingual router.

Understands natural Russian, Kazakh, and English speech (including slang,
relative deadlines, chat/draft moderation, and pronoun coreferences against
``WorkingMemory``) without forcing rigid regex command prefixes.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from datetime import datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field

from app.session_context import (
    WorkingMemory,
    format_working_memory_block,
    resolve_context_references,
)

_log = logging.getLogger("knowly.nlu_router")

PrimaryIntent = Literal[
    "manage_tasks",
    "reschedule_or_plan",
    "chat_moderation_or_reply",
    "study_help_socratic",
    "generate_material",
    "clarification_answer",
    "general_conversation",
    "other",
]
TargetEntityRef = Literal["explicit", "from_working_memory", "none"]
LanguageCode = Literal["ru", "kk", "en"]


class IntentParseResult(BaseModel):
    """Structured NLU classification + extracted conversational slots."""

    primary_intent: PrimaryIntent = "general_conversation"
    target_entity_ref: TargetEntityRef = "none"
    extracted_slots: dict[str, Any] = Field(default_factory=dict)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    needs_clarification: bool = False
    clarification_question: str = ""
    clarification_slot: str = ""
    language: LanguageCode = "ru"
    source: str = "deterministic"


_KK_SPECIFIC_RE = re.compile(r"[әіңғүұқөһӘІҢҒҮҰҚӨҺ]")
_KK_WORDS_RE = re.compile(
    r"\b(ертең|бүгін|бүрсігүні|дүйсенбі|сейсенбі|сәрсенбі|бейсенбі|жұма|сенбі|жексенбі|"
    r"тапсырма|тапсырмалар|сабақ|пән|дайындық|ауыстыр|жібер|көрсет|не\s+бар|қай\s+күнге|"
    r"онда|оны|осыны|жаз|түзет|болды|керек\s+емес)\b",
    re.IGNORECASE,
)
_CYRILLIC_RE = re.compile(r"[а-яёА-ЯЁ]")
_LATIN_RE = re.compile(r"[a-zA-Z]")


def detect_user_language(text: str) -> LanguageCode:
    """Detects primary language (ru, kk, en) from script and key lexical markers."""
    raw = str(text or "").strip()
    if not raw:
        return "ru"
    if _KK_SPECIFIC_RE.search(raw) or _KK_WORDS_RE.search(raw):
        return "kk"
    cyr = len(_CYRILLIC_RE.findall(raw))
    lat = len(_LATIN_RE.findall(raw))
    if lat > 0 and cyr == 0:
        return "en"
    if lat > cyr * 2 and lat >= 6:
        return "en"
    return "ru"


_WEEKDAY_PATTERNS: list[tuple[int, str]] = [
    (0, r"понедельник\w*|пн\b|дүйсенбі\w*|monday|mon\b"),
    (1, r"вторник\w*|вт\b|сейсенбі\w*|tuesday|tue\b"),
    (2, r"сред[ауые]\w*|ср\b|сәрсенбі\w*|wednesday|wed\b"),
    (3, r"четверг\w*|чт\b|бейсенбі\w*|thursday|thu\b"),
    (4, r"пятниц\w*|пт\b|жұма\w*|friday|fri\b"),
    (5, r"суббот\w*|сб\b|сенбі\w*|saturday|sat\b"),
    (6, r"воскресень\w*|вс\b|жексенбі\w*|sunday|sun\b"),
]

_SUBJECT_ALIASES: list[tuple[str, tuple[str, ...]]] = [
    ("Физика", ("физик", "physics")),
    ("Алгебра", ("алгебр", "algebra")),
    ("Геометрия", ("геометр", "geometry")),
    ("Математика", ("матем", "math")),
    ("Химия", ("хим", "chemistry")),
    ("Биология", ("биолог", "biology")),
    ("История", ("истори", "тарих", "history")),
    ("Информатика", ("информат", "программ", "питон", "python", "coding", "cs")),
    ("Английский", ("английск", "english", "ағылшын")),
    ("Казахский", ("казахск", "қазақ")),
    ("Русский", ("русск", "орыс")),
    ("Литература", ("литератур", "әдебиет", "literature")),
    ("География", ("географ", "geography")),
]


def _extract_subject(text: str) -> str | None:
    low = str(text or "").lower()
    for canonical, stems in _SUBJECT_ALIASES:
        if any(stem in low for stem in stems):
            return canonical
    return None


def _resolve_tz(tz_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(str(tz_name or "Asia/Almaty"))
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def _parse_time_component(low: str) -> tuple[int, int] | None:
    # "в 18:00", "at 18:30", "18:00"
    m_colon = re.search(r"(?:^|\s|в|at|к|до)\s*(\d{1,2}):(\d{2})\b", low)
    if m_colon:
        hh, mm = int(m_colon.group(1)), int(m_colon.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return hh, mm

    # "at 6pm", "6 pm", "6am"
    m_ampm = re.search(r"\b(\d{1,2})\s*(am|pm)\b", low)
    if m_ampm:
        hh = int(m_ampm.group(1))
        mer = m_ampm.group(2).lower()
        if 1 <= hh <= 12:
            if mer == "pm" and hh != 12:
                hh += 12
            elif mer == "am" and hh == 12:
                hh = 0
            return hh, 0

    # "в 18", "к 14 часам"
    m_hour = re.search(r"\b(?:в|к|at)\s*(\d{1,2})(?:\s*(?:час\w*|ч\b))?", low)
    if m_hour:
        hh = int(m_hour.group(1))
        if 0 <= hh <= 23:
            return hh, 0

    # Word times of day
    if re.search(r"\b(?:до\s+обеда|түске\s+дейін|before\s+noon|noon|в\s+полдень)\b", low):
        return 12, 0
    if re.search(r"\b(?:утром|таңертең|morning)\b", low):
        return 9, 0
    if re.search(r"\b(?:днём|днем|түстен\s+кейін|afternoon)\b", low):
        return 15, 0
    if re.search(r"\b(?:вечером|кешке|evening|tonight)\b", low):
        return 19, 0
    return None


def parse_natural_deadline(
    text: str,
    reference_dt: datetime | None = None,
    tz_name: str = "Asia/Almaty",
) -> str | None:
    """Parses natural RU/KK/EN relative or explicit deadlines into ISO-8601 local timestamp."""
    raw = str(text or "").strip()
    if not raw:
        return None
    tz = _resolve_tz(tz_name)
    now = (
        reference_dt.astimezone(tz)
        if reference_dt and reference_dt.tzinfo
        else (reference_dt.replace(tzinfo=tz) if reference_dt else datetime.now(tz))
    )
    low = raw.lower()

    # 1. Explicit ISO date or DD.MM(.YYYY)
    m_iso = re.search(r"\b(\d{4}-\d{2}-\d{2})(?:[tT\s](\d{2}:\d{2})(?::\d{2})?)?\b", raw)
    if m_iso:
        date_part = m_iso.group(1)
        if m_iso.group(2):
            return f"{date_part}T{m_iso.group(2)}:00"
        t_comp = _parse_time_component(low) or (18, 0)
        return f"{date_part}T{t_comp[0]:02d}:{t_comp[1]:02d}:00"

    m_dmy = re.search(r"\b(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?\b", raw)
    if m_dmy:
        day = int(m_dmy.group(1))
        month = int(m_dmy.group(2))
        year = int(m_dmy.group(3)) if m_dmy.group(3) else now.year
        if year < 100:
            year += 2000
        try:
            t_comp = _parse_time_component(low) or (18, 0)
            dt = datetime(year, month, day, t_comp[0], t_comp[1], tzinfo=tz)
            return dt.strftime("%Y-%m-%dT%H:%M:00")
        except ValueError:
            pass

    # 2. "через N часа/дней" / "in N hours/days"
    m_rel = re.search(r"\b(?:через|in)\s+(\d+)\s*(час\w*|ч\b|hours?|hrs?|дн\w*|день|days?)\b", low)
    if m_rel:
        qty = int(m_rel.group(1))
        unit = m_rel.group(2)
        if unit.startswith(("ч", "h")):
            dt = (now + timedelta(hours=qty)).replace(second=0, microsecond=0)
            return dt.strftime("%Y-%m-%dT%H:%M:00")
        target_date = now.date() + timedelta(days=qty)
        t_comp = _parse_time_component(low) or (18, 0)
        return f"{target_date.isoformat()}T{t_comp[0]:02d}:{t_comp[1]:02d}:00"

    # 3. Relative days
    target_date = None
    if re.search(r"\b(?:послезавтра|бүрсігүні|day\s+after\s+tomorrow)\b", low):
        target_date = now.date() + timedelta(days=2)
    elif re.search(r"\b(?:завтра|ертең|tomorrow)\b", low):
        target_date = now.date() + timedelta(days=1)
    elif re.search(r"\b(?:сегодня|бүгін|today|tonight)\b", low):
        target_date = now.date()

    # 4. Weekday lookup
    if target_date is None:
        for wd_idx, pattern in _WEEKDAY_PATTERNS:
            if re.search(rf"(?<![a-zа-яёәіңғүұқөһ])(?:{pattern})(?![a-zа-яёәіңғүұқөһ])", low):
                delta = (wd_idx - now.weekday()) % 7
                if delta == 0:
                    delta = 7
                target_date = now.date() + timedelta(days=delta)
                break

    t_comp = _parse_time_component(low)
    if target_date is not None:
        hh, mm = t_comp or (18, 0)
        return f"{target_date.isoformat()}T{hh:02d}:{mm:02d}:00"

    if t_comp is not None and re.search(r"\b(?:на|к|в|до|at|by|for)\b", low):
        hh, mm = t_comp
        dt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if dt <= now:
            dt = dt + timedelta(days=1)
        return dt.strftime("%Y-%m-%dT%H:%M:00")

    return None


def _short_question(lang: LanguageCode, kind: str) -> str:
    questions = {
        "deadline": {
            "ru": "На какой день и время поставить дедлайн?",
            "kk": "Мерзімін қай күнге және уақытқа қояйын?",
            "en": "When should I set the deadline?",
        },
        "target_chat": {
            "ru": "В какой чат отправить ответ?",
            "kk": "Жауапты қай чатқа жіберейін?",
            "en": "Which chat should I reply to?",
        },
        "task_target": {
            "ru": "Какую именно задачу перенести?",
            "kk": "Нақты қай тапсырманы ауыстырайын?",
            "en": "Which task should I reschedule?",
        },
    }
    return questions.get(kind, {}).get(lang) or questions[kind]["ru"]


_CANCEL_OR_ESCAPE_RE = re.compile(
    r"\b(?:отмена|отмени|не\s+надо|забудь|хватит|стоп|пропусти|"
    r"болды|керек\s+емес|ұмыт|тоқта|"
    r"cancel|never\s*mind|forget\s+it|skip|stop)\b",
    re.IGNORECASE,
)

_CHAT_INSPECT_RE = re.compile(
    r"(?:что\s+нового\s+в\s+чат|что\s+там\s+в\s+чат|что\s+пишут\s+в\s+чат|"
    r"проверь\s+чат|покажи\s+чат|сводк\w*\s+по\s+чат|новости\s+из\s+чат|"
    r"чатында\s+не\s+бар|чатты\s+тексер|чатта\s+не\s+жазылған|"
    r"what'?s\s+new\s+in\s+(?:the\s+)?chat|check\s+(?:the\s+)?chat|anything\s+new\s+in\s+chat)",
    re.IGNORECASE,
)

_CHAT_TARGET_EXTRACT_RE = re.compile(
    r"(?:в\s+чат[еу]?\s+|по\s+чату\s+|из\s+чата\s+|чат[еа]?\s+|"
    r"in\s+(?:the\s+)?chat\s+|from\s+(?:the\s+)?chat\s+|"
    r"чатында\s+|чатқа\s+)"
    r"([«\"']?[^,.!?\n]{2,50}[»\"']?)",
    re.IGNORECASE,
)

_DRAFT_APPROVE_RE = re.compile(
    r"^(?:да[, ]*\s*)?(?:отправ\w+\s*(?:черновик|ответ|его|её|сообщение)?|подтвер\w+|ок[, ]*\s*отправ\w+|"
    r"жібере\s+бер|жібер|иә[,\s]+жібер|"
    r"(?:yes[, ]*)?send\s*(?:it|the\s+draft|now)?|approve\s*(?:the\s+draft)?)[.!?\s]*$",
    re.IGNORECASE,
)

_DRAFT_REJECT_RE = re.compile(
    r"^(?:не\s+отправляй|отмени\s+черновик|удали\s+черновик|не\s+надо\s+отправлять|"
    r"жіберме|өшір\s+черновикті|"
    r"don'?t\s+send|reject\s*(?:the\s+draft)?|discard\s*(?:it|draft)?)[.!?\s]*$",
    re.IGNORECASE,
)

_DRAFT_EDIT_RE = re.compile(
    r"\b(?:исправь|подправь|поменяй|измени|отредактируй|перепиши|түзет|өзгерт|"
    r"edit|change|update|fix)\b",
    re.IGNORECASE,
)

_SEND_ACTION_RE = re.compile(
    r"\b(?:и\s+отправ\w*|сразу\s+отправ\w*|жібер|және\s+жібер|and\s+send(?:\s+it)?)\b",
    re.IGNORECASE,
)

_CHAT_REPLY_RE = re.compile(
    r"(?:\b(?:ответь|напиши|скажи|передай|отпишись|жаз|жауап\s+бер|reply|respond|message|tell)\b"
    r".*?\b(?:туда|там|в\s+чат\w*|в\s+тот\s+чат|в\s+этот\s+чат|им|онда|чатқа|there|that\s+chat|this\s+chat)\b|"
    r"\b(?:ответь|reply)\s*,?\s*(?:что|that)\b)",
    re.IGNORECASE,
)

_RESCHEDULE_RE = re.compile(
    r"\b(?:перенес\w*|сдвин\w*|отлож\w*|передвин\w*|ауыстыр\w*|шегер\w*|"
    r"move|reschedule|postpone|push|shift)\b",
    re.IGNORECASE,
)

_PLAN_PREP_RE = re.compile(
    r"\b(?:поставь\s+подготовк\w*|запланируй\s+подготовк\w*|поставь\s+повторен\w*|"
    r"дайындық\w*\s+(?:қой|жоспарла)|schedule\s+prep\w*|plan\s+prep\w*|add\s+study\s+session)\b",
    re.IGNORECASE,
)

_TASK_LIST_RE = re.compile(
    r"(?:\b(?:покажи|какие|что\s+у\s+меня|список|көрсет|қандай|show|list|what(?:'s|\s+are)\s+my)\b.*\b(?:задач\w*|дз|домашк\w*|лаб\w*|дедлайн\w*|тапсырма\w*|tasks?|homework|assignments?|deadlines?)\b|"
    r"\b(?:а\s+)?что\s+по\s+(?:этому\s+предмету|нему|ней|физик\w*|матем\w*|алгебр\w*|геометр\w*|хим\w*|биолог\w*|истори\w*|информат\w*)\b|"
    r"\b(?:what\s+about|tasks?\s+for)\s+(?:this\s+subject|that\s+subject)\b|"
    r"\bосы\s+пән\w*\s+не\s+бар\b)",
    re.IGNORECASE,
)

_TASK_COMPLETE_RE = re.compile(
    r"\b(?:закрой|заверши|выполнил\w*|сделал\w*|сдал\w*|отметь\s+выполненн\w*|"
    r"аяқтадым|жап|орындадым|"
    r"mark\s+(?:it\s+)?(?:done|complete|completed)|close\s+(?:it|the\s+task)|finish(?:ed)?\s+(?:it|the\s+task))\b",
    re.IGNORECASE,
)

_TASK_CREATE_RE = re.compile(
    r"(?:\b(?:добавь|создай|запиши|поставь)\b.*\b(?:задач\w*|дз|домашк\w*|лаб\w*|эссе|дедлайн\w*|реферат\w*|напоминан\w*|тапсырма\w*|tasks?|homework|assignments?|essays?|reminders?)\b|"
    r"\b(?:надо\s+сдать|нужно\s+сдать|тапсырма\s+қос|need\s+to\s+submit)\b)",
    re.IGNORECASE,
)

_STUDY_MATERIAL_RE = re.compile(
    r"\b(?:сделай\s+(?:конспект|шпаргалку|памятку|презентацию|тест|карточки)|"
    r"составь\s+(?:конспект|шпаргалку)|"
    r"конспект\s+жаса|create\s+(?:notes|summary|cheatsheet|flashcards))\b",
    re.IGNORECASE,
)

_STUDY_HELP_RE = re.compile(
    r"\b(?:объясни|разбери|помоги\s+(?:понять|разобраться|решить)|почему|как\s+работает|"
    r"түсіндір|көмектес|"
    r"explain|help\s+me\s+(?:understand|solve))\b",
    re.IGNORECASE,
)


_TIME_OR_EXPLICIT_DATE_RE = re.compile(
    r"(?:\b\d{1,2}:\d{2}\b|\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}\.\d{1,2}\b|"
    r"\b\d{1,2}\s*(?:am|pm)\b|\b(?:в|к|at)\s*\d{1,2}\b|"
    r"понедельник|вторник|сред[ауые]|четверг|пятниц|суббот|воскресень|"
    r"дүйсенбі|сейсенбі|сәрсенбі|бейсенбі|жұма|сенбі|жексенбі|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"утром|днём|днем|вечером|до\s+обеда|таңертең|кешке|morning|afternoon|evening|tonight|через\s+\d+|in\s+\d+)",
    re.IGNORECASE,
)


def _clean_reschedule_query(clean: str) -> str:
    stripped = re.sub(
        r"\b(?:перенес\w*|сдвин\w*|отлож\w*|передвин\w*|ауыстыр\w*|шегер\w*|"
        r"move|reschedule|postpone|push|shift|"
        r"её|ее|его|их|оны|осыны|it|that|task|задачу|"
        r"на|в|к|до|to|at|for|on|сегодня|завтра|послезавтра|бүгін|ертең|today|tomorrow|"
        r"понедельник\w*|вторник\w*|сред[ауые]\w*|четверг\w*|пятниц\w*|суббот\w*|воскресень\w*|"
        r"дүйсенбі\w*|сейсенбі\w*|сәрсенбі\w*|бейсенбі\w*|жұма\w*|сенбі\w*|жексенбі\w*|"
        r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
        r"утром|вечером|днём|днем|до\s+обеда|\d{1,2}[:.]\d{2})\b",
        " ",
        clean,
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s+", " ", stripped).strip(" ,.?!:;\"'«»")


def _extract_chat_query(text: str) -> str:
    m = _CHAT_TARGET_EXTRACT_RE.search(text)
    if m:
        candidate = m.group(1).strip(" ?!.:;,\"'«»")
        candidate = re.sub(
            r"^(?:класса|группы|наш|нашем)\b",
            lambda mm: mm.group(0),
            candidate,
            flags=re.IGNORECASE,
        )
        if candidate and candidate.lower() not in ("туда", "там", "этот", "тот"):
            return candidate
    if re.search(
        r"\b(?:чате\s+класса|чат\s+класса|сынып\s+чаты|class\s+chat)\b", text, re.IGNORECASE
    ):
        return "класс"
    return ""


def _extract_reply_payload(text: str) -> str:
    # "ответь туда, что скину вечером" / "напиши в чат класса, что приду позже" / "reply there that ..."
    m = re.search(
        r"(?:,\s*что|,\s*чтобы|\s+что\s+|\s+that\s+|:)\s*(.+)$", text.strip(), re.IGNORECASE
    )
    if m:
        return m.group(1).strip(" .")
    m_kk = re.search(r"(.+?)\s+деп\s+(?:жаз|жібер|айт)", text.strip(), re.IGNORECASE)
    if m_kk:
        body = re.sub(
            r"^(?:онда|сол\s+чатқа|осы\s+чатқа)\s+", "", m_kk.group(1).strip(), flags=re.IGNORECASE
        )
        return body.strip(" ,.")
    return ""


def _extract_edit_payload(text: str) -> tuple[str, str]:
    """Extracts either replacement text or target token for draft modification."""
    m_full = re.search(
        r"(?:на\s+текст|текст\s+на|to\s+say|as)\s*[:\"«]?\s*(.+)$", text, re.IGNORECASE
    )
    if m_full:
        cleaned = _SEND_ACTION_RE.sub("", m_full.group(1)).strip(" \"'».,")
        return cleaned, ""
    m_short = re.search(r"\b(?:на|to)\s+(.+)$", text, re.IGNORECASE)
    if m_short:
        cleaned = _SEND_ACTION_RE.sub("", m_short.group(1)).strip(" \"'».,")
        return "", cleaned
    return "", text.strip()


def _parse_without_pending(
    clean: str,
    wm: WorkingMemory | None,
    lang: LanguageCode,
    refs: dict[str, Any],
    ref_dt: datetime | None,
    tz_name: str,
    *,
    clear_pending: bool = False,
) -> IntentParseResult:
    slots: dict[str, Any] = {}
    if clear_pending:
        slots["clear_pending_clarification"] = True

    def _finish(
        intent: PrimaryIntent,
        conf: float,
        target_ref: TargetEntityRef = "none",
        needs_clar: bool = False,
        clar_q: str = "",
        clar_slot: str = "",
    ) -> IntentParseResult:
        return IntentParseResult(
            primary_intent=intent,
            target_entity_ref=target_ref,
            extracted_slots=slots,
            confidence=conf,
            needs_clarification=needs_clar,
            clarification_question=clar_q,
            clarification_slot=clar_slot,
            language=lang,
            source="deterministic",
        )

    # 1. Draft approval / rejection / editing (only when draft is active or explicitly named)
    has_draft_ref = bool(refs.get("draft_id") or (wm and wm.active_draft_id))
    if has_draft_ref and _DRAFT_APPROVE_RE.match(clean):
        slots["action"] = "approve_draft"
        slots["draft_id"] = refs.get("draft_id") or (wm.active_draft_id if wm else None)
        slots["chat_id"] = refs.get("chat_id") or (wm.active_chat_id if wm else None)
        return _finish("chat_moderation_or_reply", 0.95, "from_working_memory")

    if has_draft_ref and _DRAFT_REJECT_RE.match(clean):
        slots["action"] = "reject_draft"
        slots["draft_id"] = refs.get("draft_id") or (wm.active_draft_id if wm else None)
        return _finish("chat_moderation_or_reply", 0.95, "from_working_memory")

    if has_draft_ref and _DRAFT_EDIT_RE.search(clean):
        auto_send = bool(_SEND_ACTION_RE.search(clean))
        new_text, replace_fragment = _extract_edit_payload(clean)
        slots["action"] = "edit_and_send_draft" if auto_send else "edit_draft"
        slots["draft_id"] = refs.get("draft_id") or (wm.active_draft_id if wm else None)
        slots["chat_id"] = refs.get("chat_id") or (wm.active_chat_id if wm else None)
        slots["auto_send"] = auto_send
        if new_text:
            slots["new_text"] = new_text
        if replace_fragment:
            slots["edit_fragment"] = replace_fragment
        return _finish("chat_moderation_or_reply", 0.92, "from_working_memory")

    # 2. Chat inspection ("что нового в чате класса?")
    if _CHAT_INSPECT_RE.search(clean):
        chat_q = _extract_chat_query(clean)
        slots["action"] = "inspect_chat"
        if chat_q:
            slots["chat_query"] = chat_q
            return _finish("chat_moderation_or_reply", 0.93, "explicit")
        if refs.get("chat_id") or (wm and wm.active_chat_id):
            slots["chat_id"] = refs.get("chat_id") or (wm.active_chat_id if wm else None)
            slots["chat_title"] = refs.get("chat_title") or (wm.active_chat_title if wm else None)
            return _finish("chat_moderation_or_reply", 0.9, "from_working_memory")
        return _finish("chat_moderation_or_reply", 0.85, "none")

    # 3. Draft a reply to a chat ("ответь туда, что скину вечером")
    if _CHAT_REPLY_RE.search(clean):
        chat_q = _extract_chat_query(clean)
        reply_text = _extract_reply_payload(clean)
        slots["action"] = "draft_reply"
        if reply_text:
            slots["reply_text"] = reply_text
        if chat_q:
            slots["chat_query"] = chat_q
            return _finish("chat_moderation_or_reply", 0.92, "explicit")
        chat_id = refs.get("chat_id") or (wm.active_chat_id if wm else None)
        if chat_id:
            slots["chat_id"] = chat_id
            slots["chat_title"] = refs.get("chat_title") or (wm.active_chat_title if wm else None)
            return _finish("chat_moderation_or_reply", 0.93, "from_working_memory")
        return _finish(
            "chat_moderation_or_reply",
            0.86,
            "none",
            needs_clar=True,
            clar_q=_short_question(lang, "target_chat"),
            clar_slot="target_chat",
        )

    # 4. Prep session planning ("поставь подготовку на четверг вечером")
    if _PLAN_PREP_RE.search(clean):
        deadline_iso = parse_natural_deadline(clean, reference_dt=ref_dt, tz_name=tz_name)
        slots["action"] = "plan_prep"
        task_id = refs.get("task_id") or (wm.active_task_id if wm else None)
        task_title = refs.get("task_title") or (wm.active_task_title if wm else None)
        subj = _extract_subject(clean) or refs.get("subject") or (wm.active_subject if wm else None)
        if task_id:
            slots["task_id"] = task_id
        if task_title:
            slots["task_title"] = task_title
        if subj:
            slots["subject"] = subj
        if deadline_iso:
            slots["new_deadline"] = deadline_iso
            ref_mode: TargetEntityRef = "from_working_memory" if (task_id or subj) else "none"
            return _finish("reschedule_or_plan", 0.92, ref_mode)
        return _finish(
            "reschedule_or_plan",
            0.85,
            "from_working_memory" if (task_id or subj) else "none",
            needs_clar=True,
            clar_q=_short_question(lang, "deadline"),
            clar_slot="deadline",
        )

    # 5. Task rescheduling ("перенеси её на пятницу в 18:00")
    if _RESCHEDULE_RE.search(clean):
        deadline_iso = parse_natural_deadline(clean, reference_dt=ref_dt, tz_name=tz_name)
        slots["action"] = "postpone_task"
        explicit_query = _clean_reschedule_query(clean)
        task_id = refs.get("task_id")
        task_title = refs.get("task_title")
        if not task_id and not explicit_query and wm and wm.active_task_id:
            task_id = wm.active_task_id
            task_title = wm.active_task_title
        if task_id:
            slots["task_id"] = task_id
            if task_title:
                slots["task_title"] = task_title
        elif explicit_query:
            slots["query"] = explicit_query
        if deadline_iso and _TIME_OR_EXPLICIT_DATE_RE.search(clean):
            slots["new_deadline"] = deadline_iso
        target_mode: TargetEntityRef = (
            "from_working_memory"
            if refs.get("task_id") or task_id
            else ("explicit" if explicit_query else "none")
        )
        if not task_id and not explicit_query:
            return _finish(
                "reschedule_or_plan",
                0.86,
                target_mode,
                needs_clar=True,
                clar_q=_short_question(lang, "task_target"),
                clar_slot="task_target",
            )
        if not deadline_iso:
            return _finish(
                "reschedule_or_plan",
                0.86,
                target_mode,
                needs_clar=True,
                clar_q=_short_question(lang, "deadline"),
                clar_slot="deadline",
            )
        return _finish("reschedule_or_plan", 0.94, target_mode)

    # 6. Task completion ("закрой её" / "отметь выполненной")
    if _TASK_COMPLETE_RE.search(clean):
        slots["action"] = "complete"
        task_id = refs.get("task_id") or (wm.active_task_id if wm else None)
        task_title = refs.get("task_title") or (wm.active_task_title if wm else None)
        if task_id:
            slots["task_id"] = task_id
            if task_title:
                slots["task_title"] = task_title
            return _finish("manage_tasks", 0.92, "from_working_memory")
        slots["query"] = clean
        return _finish("manage_tasks", 0.85, "explicit")

    # 7. Task listing by subject or pronoun ("покажи задачи по физике" / "а что по этому предмету?")
    if _TASK_LIST_RE.search(clean):
        slots["action"] = "list"
        explicit_subj = _extract_subject(clean)
        if explicit_subj:
            slots["subject"] = explicit_subj
            return _finish("manage_tasks", 0.93, "explicit")
        inherited_subj = refs.get("subject") or (wm.active_subject if wm else None)
        if inherited_subj:
            slots["subject"] = inherited_subj
            return _finish("manage_tasks", 0.9, "from_working_memory")
        return _finish("manage_tasks", 0.88, "none")

    # 8. Task creation ("добавь домашку по химии")
    if _TASK_CREATE_RE.search(clean):
        slots["action"] = "create_task"
        subj = _extract_subject(clean)
        if subj:
            slots["subject"] = subj
        title_clean = re.sub(
            r"^(?:добавь|создай|запиши|поставь|надо\s+сдать|нужно\s+сдать|қос|add\s+(?:a\s+)?(?:task|homework)|create\s+task)\s+",
            "",
            clean,
            flags=re.IGNORECASE,
        ).strip(" .,:;")
        slots["title"] = (title_clean or clean)[:140]
        deadline_iso = parse_natural_deadline(clean, reference_dt=ref_dt, tz_name=tz_name)
        if deadline_iso:
            slots["deadline"] = deadline_iso
            return _finish("manage_tasks", 0.92, "explicit")
        return _finish(
            "manage_tasks",
            0.88,
            "explicit",
            needs_clar=True,
            clar_q=_short_question(lang, "deadline"),
            clar_slot="deadline",
        )

    # 9. Study materials / Socratic tutoring
    if _STUDY_MATERIAL_RE.search(clean):
        subj = _extract_subject(clean) or refs.get("subject") or (wm.active_subject if wm else None)
        if subj:
            slots["subject"] = subj
        if refs.get("task_title"):
            slots["topic"] = refs["task_title"]
        return _finish(
            "generate_material",
            0.86,
            "from_working_memory" if refs.get("resolved_from_memory") else "explicit",
        )

    if _STUDY_HELP_RE.search(clean):
        subj = _extract_subject(clean) or refs.get("subject") or (wm.active_subject if wm else None)
        if subj:
            slots["subject"] = subj
        if refs.get("task_title"):
            slots["topic"] = refs["task_title"]
        return _finish(
            "study_help_socratic",
            0.85,
            "from_working_memory" if refs.get("resolved_from_memory") else "explicit",
        )

    return _finish("general_conversation", 0.45, "none")


def parse_intent_deterministic(
    text: str,
    working_memory: WorkingMemory | None = None,
    recent_turns: list[dict[str, str]] | None = None,
    reference_datetime: datetime | None = None,
    tz_name: str = "Asia/Almaty",
) -> IntentParseResult:
    """Deterministic multilingual (RU/KK/EN) NLU parser using WorkingMemory."""
    clean = str(text or "").strip()
    lang = detect_user_language(clean)
    if not clean:
        return IntentParseResult(
            primary_intent="other",
            confidence=0.0,
            language=lang,
            source="deterministic",
        )

    refs = resolve_context_references(clean, working_memory)
    pending = (
        working_memory.pending_clarification
        if working_memory and isinstance(working_memory.pending_clarification, dict)
        else None
    )

    if pending:
        # Cancel / explicit escape
        if _CANCEL_OR_ESCAPE_RE.search(clean):
            clean_after_escape = re.sub(_CANCEL_OR_ESCAPE_RE, "", clean).strip(" ,.!?:;-")
            if not clean_after_escape:
                return IntentParseResult(
                    primary_intent="general_conversation",
                    extracted_slots={
                        "action": "cancel_pending",
                        "clear_pending_clarification": True,
                    },
                    confidence=0.95,
                    language=lang,
                    source="deterministic",
                )
            return _parse_without_pending(
                clean_after_escape,
                working_memory,
                lang,
                refs,
                reference_datetime,
                tz_name,
                clear_pending=True,
            )

        # Check if the user switched topic to an unrelated high-confidence request (e.g., chat inspection)
        unrelated = _parse_without_pending(
            clean,
            working_memory,
            lang,
            refs,
            reference_datetime,
            tz_name,
            clear_pending=True,
        )
        pending_slot = str(pending.get("slot") or "")
        if unrelated.confidence >= 0.90 and unrelated.primary_intent in (
            "chat_moderation_or_reply",
            "manage_tasks",
            "reschedule_or_plan",
        ):
            if not (
                pending_slot == "target_chat"
                and unrelated.primary_intent == "chat_moderation_or_reply"
            ):
                return unrelated

        # Treat as answer to pending clarification
        slots: dict[str, Any] = {
            "clarification_kind": str(pending.get("kind") or ""),
            "clarification_slot": pending_slot,
            "raw_answer": clean,
        }
        if pending_slot == "deadline":
            deadline_iso = parse_natural_deadline(
                clean, reference_dt=reference_datetime, tz_name=tz_name
            )
            if deadline_iso:
                slots["deadline"] = deadline_iso
                slots["new_deadline"] = deadline_iso
            else:
                return IntentParseResult(
                    primary_intent="clarification_answer",
                    target_entity_ref="from_working_memory",
                    extracted_slots=slots,
                    confidence=0.82,
                    needs_clarification=True,
                    clarification_question=_short_question(lang, "deadline"),
                    clarification_slot="deadline",
                    language=lang,
                    source="deterministic",
                )
        elif pending_slot == "target_chat":
            slots["chat_query"] = clean.strip(" \"'«».")

        return IntentParseResult(
            primary_intent="clarification_answer",
            target_entity_ref="from_working_memory",
            extracted_slots=slots,
            confidence=0.95,
            language=lang,
            source="deterministic",
        )

    return _parse_without_pending(
        clean,
        working_memory,
        lang,
        refs,
        reference_datetime,
        tz_name,
        clear_pending=False,
    )


_NLU_SYSTEM_PROMPT = (
    "You are Knowly's compact multilingual NLU parser (Russian, Kazakh, English). "
    "Classify the user's message into IntentParseResult JSON using <working_memory> and recent turns. "
    "Resolve pronouns ('её', 'его', 'туда', 'оны', 'онда', 'it', 'there') using active IDs from <working_memory>. "
    "If a critical parameter is missing, set needs_clarification=true and ask ONE short natural question "
    "matching the user's language."
)


async def aparse_intent_with_nlu(
    text: str,
    *,
    working_memory: WorkingMemory | None = None,
    recent_turns: list[dict[str, str]] | None = None,
    reference_datetime: datetime | None = None,
    tz_name: str = "Asia/Almaty",
    timeout_sec: float = 4.0,
) -> IntentParseResult:
    """Hybrid NLU router: deterministic fast-path offline/high-confidence, structured LLM online."""
    det = parse_intent_deterministic(
        text,
        working_memory=working_memory,
        recent_turns=recent_turns,
        reference_datetime=reference_datetime,
        tz_name=tz_name,
    )
    if os.environ.get("KNOWLY_OFFLINE") == "1" or det.confidence >= 0.85:
        return det

    try:
        from app.ai_router import FreeAIRouter

        router = FreeAIRouter()
        wm_block = format_working_memory_block(working_memory)
        turns_text = "\n".join(
            f"{t.get('role', 'user')}: {str(t.get('text') or '')[:180]}"
            for t in (recent_turns or [])[-6:]
            if isinstance(t, dict) and t.get("text")
        )
        prompt_parts = []
        if wm_block:
            prompt_parts.append(wm_block)
        if turns_text:
            prompt_parts.append(f"Recent dialog:\n{turns_text}")
        prompt_parts.append(f"User message: {text}")
        prompt = "\n\n".join(prompt_parts)

        llm_res = await asyncio.wait_for(
            router.chat_structured(
                IntentParseResult,
                prompt,
                system_prompt=_NLU_SYSTEM_PROMPT,
                temperature=0.1,
                max_tokens=320,
                role="fast_nlu",
            ),
            timeout=float(timeout_sec),
        )
        llm_res.source = "llm_nlu"
        if llm_res.confidence >= det.confidence and llm_res.primary_intent != "other":
            return llm_res
    except Exception as exc:
        _log.debug("LLM-NLU fallback to deterministic: %s", exc)
    return det
