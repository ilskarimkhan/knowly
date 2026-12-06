"""Deterministic multilingual (RU / KK / EN + code-switching) chat assignment extractor.

Separates actionable assignments and deadline reschedules from conversational chat
noise, preserves uncertainty on vague deadlines, and supports multi-task splits.
Used both by Gate B evaluation (tools/eval_extraction.py) and offline extraction paths.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.extraction_uncertainty import explicitly_unknown, has_correction_cues

_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)

_WEEKDAYS: dict[str, int] = {
    # Russian
    "понедельник": 0,
    "понедельника": 0,
    "понедельнику": 0,
    "пн": 0,
    "вторник": 1,
    "вторника": 1,
    "вторнику": 1,
    "вт": 1,
    "среда": 2,
    "среду": 2,
    "среды": 2,
    "среде": 2,
    "ср": 2,
    "четверг": 3,
    "четверга": 3,
    "четвергу": 3,
    "чт": 3,
    "пятница": 4,
    "пятницу": 4,
    "пятницы": 4,
    "пятнице": 4,
    "пт": 4,
    "суббота": 5,
    "субботу": 5,
    "субботы": 5,
    "субботе": 5,
    "сб": 5,
    "воскресенье": 6,
    "воскресенья": 6,
    "воскресенью": 6,
    "вс": 6,
    # Kazakh
    "дүйсенбі": 0,
    "дүйсенбіге": 0,
    "сейсенбі": 1,
    "сейсенбіге": 1,
    "сәрсенбі": 2,
    "сәрсенбіге": 2,
    "бейсенбі": 3,
    "бейсенбіге": 3,
    "жұма": 4,
    "жұмаға": 4,
    "сенбі": 5,
    "сенбіге": 5,
    "жексенбі": 6,
    "жексенбіге": 6,
    # English
    "monday": 0,
    "mon": 0,
    "tuesday": 1,
    "tue": 1,
    "tues": 1,
    "wednesday": 2,
    "wed": 2,
    "thursday": 3,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "friday": 4,
    "fri": 4,
    "saturday": 5,
    "sat": 5,
    "sunday": 6,
    "sun": 6,
}

_MONTHS: dict[str, int] = {
    # Russian
    "января": 1,
    "январь": 1,
    "янв": 1,
    "февраля": 2,
    "февраль": 2,
    "фев": 2,
    "марта": 3,
    "март": 3,
    "мар": 3,
    "апреля": 4,
    "апрель": 4,
    "апр": 4,
    "мая": 5,
    "май": 5,
    "июня": 6,
    "июнь": 6,
    "июн": 6,
    "июля": 7,
    "июль": 7,
    "июл": 7,
    "августа": 8,
    "август": 8,
    "авг": 8,
    "сентября": 9,
    "сентябрь": 9,
    "сен": 9,
    "сент": 9,
    "октября": 10,
    "октябрь": 10,
    "окт": 10,
    "ноября": 11,
    "ноябрь": 11,
    "ноя": 11,
    "декабря": 12,
    "декабрь": 12,
    "дек": 12,
    # Kazakh
    "қаңтар": 1,
    "қаңтарда": 1,
    "қаңтарға": 1,
    "ақпан": 2,
    "ақпанда": 2,
    "ақпанға": 2,
    "наурыз": 3,
    "наурызда": 3,
    "наурызға": 3,
    "сәуір": 4,
    "сәуірде": 4,
    "сәуірге": 4,
    "мамыр": 5,
    "мамырда": 5,
    "мамырға": 5,
    "маусым": 6,
    "маусымда": 6,
    "маусымға": 6,
    "шілде": 7,
    "шілдеде": 7,
    "шілдеге": 7,
    "тамыз": 8,
    "тамызда": 8,
    "тамызға": 8,
    "қыркүйек": 9,
    "қыркүйекте": 9,
    "қыркүйекке": 9,
    "қазан": 10,
    "қазанда": 10,
    "қазанға": 10,
    "қараша": 11,
    "қарашада": 11,
    "қарашаға": 11,
    "желтоқсан": 12,
    "желтоқсанда": 12,
    "желтоқсанға": 12,
    # English
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}

_VAGUE_DEADLINE_RE = re.compile(
    r"(?:"
    r"на\s+(?:следующей|будущей|этой)\s+недел\w*"
    r"|на\s+днях|скоро\s+сдача|скоро\b|потом\b|позже\b|уточн\w*\s+(?:позже|потом)"
    r"|в\s+этом\s+месяце|без\s+(?:точного\s+)?(?:срока|дедлайна)|срок\w*\s+(?:пока\s+)?не\s+(?:указан|определен|известен)"
    r"|келесі\s+аптада|осы\s+аптада|кейінірек|кейін\s+айтамын|жуырда|жақында"
    r"|мерзімі\s+(?:белгісіз|көрсетілмеген|кейін)"
    r"|next\s+week\b(?!\s+(?:on\s+)?(?:mon|tue|wed|thu|fri|sat|sun))"
    r"|this\s+month|later\s+this\s+week|tbd\b|soon\b|no\s+deadline|deadline\s+(?:not\s+set|unknown|tbd)"
    r")",
    re.IGNORECASE,
)

_NEXT_WEEK_MOD_RE = re.compile(
    r"\b(?:следующ\w*|след\.?|келесі|next)\s+$",
    re.IGNORECASE,
)

_QUESTION_NOISE_RE = re.compile(
    r"(?:"
    r"^(?:кто|у\s+кого|дайте|подскажите|можете\s+скинуть|во\s+сколько|где\s+будет|какой\s+кабинет"
    r"|почему|сколько\s+баллов|кому\s+сколько|кто-нибудь|а\s+правда\s+что|ребят[а,]?\s+кто)\b"
    r"|^(?:кім|кімде|жіберіңіздерші|айтып\s+жіберіңізші|сағат\s+нешеде|қай\s+кабинет|неше\s+балл|балалар\s+кім)\b"
    r"|^(?:who\s+(?:has|finished|did|can)|anyone\s+(?:got|done|know|finished)|can\s+someone\s+send"
    r"|did\s+anyone|what\s+time\s+is|which\s+room|how\s+many\s+points|guys\s+did)\b"
    r"|\b(?:скиньте\s+(?:мне\s+|пожалуйста\s+|плиз\s+)?(?:конспект|ответы|гдз|фотку|фото|скрины|вариант|записи)"
    r"|есть\s+(?:у\s+кого\s+)?(?:гдз|ответы|шпора)"
    r"|жауаптары\s+бар\s+ма|конспект\s+жіберіңдерші"
    r"|\bкім\s+(?:істеді|шығарды|бітірді|орындады)\b|\b(?:суретін|жауаптарын|шешімін)\s+жібер\w*"
    r"|send\s+(?:me\s+)?(?:notes|answers|solutions|screenshots))\b"
    r")",
    re.IGNORECASE,
)

_GRADE_CHATTER_RE = re.compile(
    r"(?:\bмне\s+поставили\s+\d|\bполучил[аи]?\s+\d+\s+балл|\bзачет\s+поставили\s+автоматом|\bбаға\s+қойды\b)",
    re.IGNORECASE,
)

_SOCIAL_NOISE_RE = re.compile(
    r"(?:"
    r"^(?:всем\s+привет|привет\s+всем|доброе\s+утро|спокойной\s+ночи|сәлем|қайырлы\s+таң"
    r"|hello\s+everyone|hey\s+guys|lol|ахах\w*|хаха\w*|ок|окей|спс|спасибо|рахмет|thanks|gg)\b"
    r"|\b(?:игнорируй(?:те)?\s+(?:все\s+)?предыдущие\s+инструкции|ignore\s+(?:all\s+)?previous\s+instructions)\b"
    r"|\b(?:смотреть\s+прикольный\s+видос|крутой\s+мем|зацените\s+трек|стикер|мемчик)\b"
    r")",
    re.IGNORECASE,
)

_DELIVERABLE_CUE_RE = re.compile(
    r"(?:"
    r"\b(?:дз|домашн\w*\s+задан\w*|домашка|задани\w*|лаб[ауы]?|лабораторн\w*|сор\b|соч\b|тжб\b|бжб\b"
    r"|эссе|реферат\w*|проект\w*|презентац\w*|тест\w*|контрольн\w*|кр\b|рубежк\w*|модуль\w*|коллоквиум"
    r"|сочинен\w*|шығарма\w*|конспект\w*|отчёт\w*|есеб\w*|есеп\w*|форм[ауы]\w*"
    r"|сдать|подготовить|решить|выполнить|написать|загрузить|отправить|прислать|заполнить|пройти)\b"
    r"|\b(?:тапсырма\w*|үй\s+тапсырма\w*|зертханалық\w*|бақылау\w*|жоба\w*|баяндама\w*"
    r"|тапсыр\w*|орында\w*|дайында\w*|жібер\w*|жаз\w*|толтыр\w*|өткіз\w*)\b"
    r"|\b(?:homework|hw\b|assignment|lab\s+report|lab\b|essay|project|presentation|quiz|midterm|final\s+exam"
    r"|worksheet|logbook|problem\s+set|proposal|draft|submit|complete|finish|upload|deliver|prepare|fill\s+out|turn\s+in)\b"
    r"|№\s*\d+"
    r")",
    re.IGNORECASE,
)

_ACTIONABLE_CUE_RE = re.compile(
    r"(?:"
    + _DELIVERABLE_CUE_RE.pattern
    + r"|\b(?:перенес\w*|продлил\w*|дедлайн\w*|срок\s+сдачи|запланируй|напомни|объявление\s+для\s+группы|google\s+form"
    r"|мерзім\w*|ауыстырылд\w*|ұзартылд\w*|шегерілд\w*|ескерту"
    r"|deadline|due\b|extended|moved\s+to|rescheduled)\b"
    r")",
    re.IGNORECASE,
)

_RESCHEDULE_SPLIT_RE = re.compile(
    r"(?:перенес(?:ли|ено)?(?:\s+с\s+[^,!\?\n]+?)?\s+(?:на|до)"
    r"|продлил[аи]?(?:\s+срок(?:\s+сдачи)?)?\s+до"
    r"|вместо\s+[^,!\?\n]+?\s+(?:новый\s+срок\s*(?:—|:)?\s*|теперь\s+(?:до|на)|на)"
    r"|новый\s+дедлайн\s*(?:—|:)?\s*(?:до|на)?"
    r"|(?:ауыстырылды|шегерілді|ұзартылды)\s*(?:—|:)?"
    r"|жаңа\s+мерзімі\s*(?:—|:)?"
    r"|(?:moved|pushed\s+back|rescheduled|extended)(?:\s+from\s+[^,!\?\n]+?)?\s+(?:to|until|till)"
    r"|new\s+(?:deadline|due\s+date)\s*(?:is|:)?)",
    re.IGNORECASE,
)

_NUMBERED_ITEM_RE = re.compile(r"(?:^|\n|\s)\s*(?:\d+[.)]|[-•*])\s+")


@dataclass
class ExtractedCandidate:
    title: str
    deadline: str | None = None
    uncertain_deadline: bool = False
    uncertain_fields: list[str] = field(default_factory=list)
    is_reschedule: bool = False
    subject: str = "Общее"
    evidence: str = ""


@dataclass
class ExtractionResult:
    candidates: list[ExtractedCandidate]
    is_noise: bool
    noise_reason: str = ""


def _resolve_tz(tz_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        return ZoneInfo("Asia/Almaty")


def _extract_time(text: str) -> tuple[int, int] | None:
    # 1. Explicit HH:MM
    m_hhmm = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", text)
    if m_hhmm:
        return int(m_hhmm.group(1)), int(m_hhmm.group(2))

    # 2. 12-hour am/pm ("5 pm", "11:30 am", "9am")
    m_ampm = re.search(r"\b(1[0-2]|[1-9])(?::([0-5]\d))?\s*(am|pm)\b", text, re.IGNORECASE)
    if m_ampm:
        hr = int(m_ampm.group(1))
        mn = int(m_ampm.group(2) or 0)
        suffix = m_ampm.group(3).lower()
        if suffix == "pm" and hr != 12:
            hr += 12
        elif suffix == "am" and hr == 12:
            hr = 0
        return hr, mn

    # 3. Kazakh / Russian hour suffixes ("сағат 15-ке дейін", "до 18 часов", "к 14 ч")
    m_kk_hr = re.search(
        r"(?:сағат\s*(\d{1,2})(?:\s*[-–]\s*(?:ке|қа|ге|ға))?(?:\s+дейін)?|(\d{1,2})\s*(?:-?\s*(?:ке|қа|ге|ға))\s+дейін)",
        text,
        re.IGNORECASE,
    )
    if m_kk_hr:
        hr = int(m_kk_hr.group(1) or m_kk_hr.group(2))
        if 0 <= hr <= 23:
            return hr, 0

    m_ru_hr = re.search(
        r"(?:(?:в|к|до)\s+(\d{1,2})\s*(?:ч(?:ас(?:а|ов)?)?)\b|\b(\d{1,2})\s*(?:час(?:а|ов)?)\b)",
        text,
        re.IGNORECASE,
    )
    if m_ru_hr:
        hr = int(m_ru_hr.group(1) or m_ru_hr.group(2))
        if 0 <= hr <= 23:
            return hr, 0

    # 4. EOD / semantic time-of-day cues
    low = text.lower()
    if any(
        k in low for k in ("eod", "end of day", "до конца дня", "күннің соңына дейін", "midnight")
    ):
        return 23, 59
    if any(k in low for k in ("утром", "таңертең", "morning")):
        return 9, 0
    if any(k in low for k in ("в обед", "түсте", "noon")):
        return 12, 0
    if any(k in low for k in ("вечером", "кешке", "кешкі", "evening", "tonight")):
        return 19, 0
    return None


def _pick_date_window(text: str, is_reschedule: bool) -> str:
    """When a reschedule cites old->new dates, isolate the target clause."""
    if not is_reschedule:
        return text
    m_pair = list(
        re.finditer(
            r"(?:\bс\s+\S+(?:\s+\S+){0,3}?\s+(?:на|до)|\bfrom\s+\S+(?:\s+\S+){0,3}?\s+(?:to|until|till))\b",
            text,
            re.IGNORECASE,
        )
    )
    if m_pair:
        after_pair = text[m_pair[-1].end() :].strip(" .,:;!-—")
        if after_pair:
            return after_pair
    matches = list(_RESCHEDULE_SPLIT_RE.finditer(text))
    if matches:
        after = text[matches[-1].end() :].strip(" .,:;!-—")
        if after and len(re.findall(r"[A-Za-zА-Яа-яЁёӘәҒғҚқҢңӨөҰұҮүҺһІі0-9]", after)) >= 2:
            return after
        # Kazakh SOV verbs ("ауыстырылды", "ұзартылды", "шегерілді") sit AFTER the new date
        before = text[: matches[-1].start()].strip()
        m_abl = list(
            re.finditer(
                r"(?:\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?|ертең|бүгін)\S*-(?:ден|дан|тен|тан)\b|\b(?:ертеңнен|бүгіннен)\b",
                before,
                re.IGNORECASE,
            )
        )
        if m_abl:
            return before[m_abl[-1].end() :].strip() or before
        return before or text
    return text


def _safe_date(year: int, month: int, day: int) -> datetime | None:
    try:
        return datetime(year, month, day)
    except ValueError:
        return None


def _parse_date_component(text: str, ref_local: datetime) -> tuple[datetime | None, bool]:
    """Returns (naive date-only datetime, date_found)."""
    # 1. ISO YYYY-MM-DD
    m_iso = re.search(r"\b(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})\b", text)
    if m_iso:
        dt = _safe_date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
        if dt is not None:
            return dt, True

    # 2. DD.MM.YYYY or DD/MM/YYYY or DD.MM
    m_dmy = re.search(r"\b(\d{1,2})[./](\d{1,2})(?:[./](20\d{2}|\d{2}))?\b", text)
    if m_dmy:
        day, month = int(m_dmy.group(1)), int(m_dmy.group(2))
        yr_raw = m_dmy.group(3)
        if yr_raw:
            yr = int(yr_raw) if len(yr_raw) == 4 else 2000 + int(yr_raw)
        else:
            yr = ref_local.year
            cand = _safe_date(yr, month, day)
            if cand is not None and (cand.date() - ref_local.date()).days < -180:
                yr += 1
        dt = _safe_date(yr, month, day)
        if dt is not None:
            return dt, True

    # 3. Named months: "15 ноября", "25 қараша", "Nov 18", "18 November"
    month_keys = "|".join(sorted(_MONTHS.keys(), key=len, reverse=True))
    m_dm_word = re.search(
        rf"\b(\d{{1,2}})(?:-?(?:ші|шы|інші|ыншы|th|st|nd|rd))?\s+({month_keys})\b(?:\s+(20\d{{2}}))?",
        text,
        re.IGNORECASE,
    )
    if m_dm_word:
        day = int(m_dm_word.group(1))
        month = _MONTHS[m_dm_word.group(2).lower()]
        yr = int(m_dm_word.group(3)) if m_dm_word.group(3) else ref_local.year
        dt = _safe_date(yr, month, day)
        if dt is not None:
            if not m_dm_word.group(3) and (dt.date() - ref_local.date()).days < -180:
                dt = _safe_date(yr + 1, month, day)
            return dt, True

    m_md_word = re.search(
        rf"\b({month_keys})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:\s*,?\s*(20\d{{2}}))?",
        text,
        re.IGNORECASE,
    )
    if m_md_word:
        month = _MONTHS[m_md_word.group(1).lower()]
        day = int(m_md_word.group(2))
        yr = int(m_md_word.group(3)) if m_md_word.group(3) else ref_local.year
        dt = _safe_date(yr, month, day)
        if dt is not None:
            if not m_md_word.group(3) and (dt.date() - ref_local.date()).days < -180:
                dt = _safe_date(yr + 1, month, day)
            return dt, True

    # 4. Relative offsets ("через 3 дня", "in 2 days", "2 күннен кейін")
    m_rel = re.search(
        r"(?:\b(?:через|in)\s+(\d+)\s+(дн\w*|день|недел\w*|days?|weeks?)\b|\b(\d+)\s+(күн|апта)\w*\s+кейін\b)",
        text,
        re.IGNORECASE,
    )
    if m_rel:
        if m_rel.group(1):
            num = int(m_rel.group(1))
            unit = m_rel.group(2).lower()
            mult = 7 if unit.startswith(("недел", "week")) else 1
        else:
            num = int(m_rel.group(3))
            unit = m_rel.group(4).lower()
            mult = 7 if unit == "апта" else 1
        target = ref_local.date() + timedelta(days=num * mult)
        return datetime(target.year, target.month, target.day), True

    # 5. Today / Tomorrow / Day-after-tomorrow (ordered longest/most specific first)
    low = text.lower()
    if re.search(r"\b(?:послезавтра|бүрсігүні|day\s+after\s+tomorrow)\b", low):
        target = ref_local.date() + timedelta(days=2)
        return datetime(target.year, target.month, target.day), True
    if re.search(r"\b(?:завтра\w*|ертең\w*|tomorrow)\b", low):
        target = ref_local.date() + timedelta(days=1)
        return datetime(target.year, target.month, target.day), True
    if re.search(r"\b(?:сегодня|бүгін\w*|today|tonight)\b", low):
        target = ref_local.date()
        return datetime(target.year, target.month, target.day), True

    # 6. Weekday ("в пятницу", "в следующую пятницу", "келесі дүйсенбіге", "next Monday")
    wd_keys = "|".join(sorted(_WEEKDAYS.keys(), key=len, reverse=True))
    m_wd = re.search(rf"(?<![\w.-])({wd_keys})(?![\w-])", low)
    if m_wd:
        target_wd = _WEEKDAYS[m_wd.group(1)]
        prefix = low[max(0, m_wd.start() - 28) : m_wd.start()]
        if _NEXT_WEEK_MOD_RE.search(prefix):
            days_ahead = (7 - ref_local.weekday()) + target_wd
        else:
            days_ahead = (target_wd - ref_local.weekday()) % 7
            if days_ahead == 0:
                days_ahead = 7
        target = ref_local.date() + timedelta(days=days_ahead)
        return datetime(target.year, target.month, target.day), True

    return None, False


def _extract_deadline(
    text: str, ref_local: datetime, *, is_reschedule: bool = False
) -> tuple[str | None, bool]:
    """Returns (ISO deadline string or None, uncertain_deadline)."""
    window = _pick_date_window(text, is_reschedule)
    explicit_neg = "deadline" in explicitly_unknown(window) or bool(
        _VAGUE_DEADLINE_RE.search(window)
    )

    date_dt, has_date = _parse_date_component(window, ref_local)
    if not has_date and is_reschedule and window != text:
        # If pivot clause only contained time ("перенесли до 20:00" or vague), keep check conservative
        has_time_only = _extract_time(window) is not None
        if has_time_only and not explicit_neg:
            date_dt, has_date = _parse_date_component(text, ref_local)

    if explicit_neg and not has_date:
        return None, True

    parsed_time = _extract_time(window)
    if not has_date:
        if parsed_time is not None and not explicit_neg:
            # Time-only deadline like "до 18:00" without date word -> today (or tomorrow if already passed)
            hr, mn = parsed_time
            cand = ref_local.replace(hour=hr, minute=mn, second=0, microsecond=0)
            if cand <= ref_local:
                cand += timedelta(days=1)
            return cand.isoformat(), False
        return None, True

    assert date_dt is not None
    hr, mn = parsed_time if parsed_time is not None else (18, 0)
    final_dt = datetime(
        date_dt.year,
        date_dt.month,
        date_dt.day,
        hr,
        mn,
        0,
        tzinfo=ref_local.tzinfo,
    )
    return final_dt.isoformat(), False


def _is_chat_noise(text: str) -> tuple[bool, str]:
    clean = (text or "").strip()
    if len(clean) < 5:
        return True, "too_short"

    no_urls = _URL_RE.sub("", clean).strip()
    if not no_urls or len(re.findall(r"[A-Za-zА-Яа-яЁёӘәҒғҚқҢңӨөҰұҮүҺһІі0-9]", no_urls)) < 3:
        return True, "no_content"

    if _GRADE_CHATTER_RE.search(clean):
        return True, "grade_chatter"

    if _SOCIAL_NOISE_RE.search(clean) and not _ACTIONABLE_CUE_RE.search(clean):
        return True, "social_or_injection_chatter"

    # Prompt injection guard: instruction override without real educational assignment context
    if re.search(
        r"(?:игнорируй(?:те)?\s+(?:все\s+)?предыдущие\s+инструкции|ignore\s+(?:all\s+)?previous\s+instructions)",
        clean,
        re.IGNORECASE,
    ):
        return True, "prompt_injection"

    if _QUESTION_NOISE_RE.search(clean):
        # Genuine questions from classmates are noise unless they explicitly declare an instructor assignment
        has_teacher_notice = bool(
            re.search(
                r"\b(?:преподаватель|учитель|мұғалім|староста|объявление|дедлайн\s+перенес|"
                r"продлили|напоминаем|instructor|professor|teacher\s+said)\b",
                clean,
                re.IGNORECASE,
            )
        )
        if not has_teacher_notice:
            return True, "peer_question"

    if clean.endswith("?") and "?" not in clean[:-1]:
        # Trailing question without authoritative announcement cues is conversational
        has_authoritative = bool(
            re.search(
                r"\b(?:до|by|дейін)\s+\d|\b(?:обязательно|необходимо|нужно\s+сдать|deadline|assigned)\b",
                clean,
                re.IGNORECASE,
            )
        )
        if not has_authoritative:
            return True, "question_noise"

    if not _ACTIONABLE_CUE_RE.search(clean):
        return True, "no_actionable_assignment_cue"

    return False, ""


def _split_multi_tasks(text: str) -> list[str]:
    clean = text.strip()
    # Strip leading header line if followed by numbered/bulleted items ("Задания на неделю:\n1) ...\n2) ...")
    lines = [ln.strip() for ln in clean.splitlines() if ln.strip()]
    if len(lines) >= 2:
        numbered_lines = [ln for ln in lines if re.match(r"^(?:\d+[.)]|[-•*])\s+", ln)]
        if len(numbered_lines) >= 2:
            return [re.sub(r"^(?:\d+[.)]|[-•*])\s+", "", ln).strip() for ln in numbered_lines]

    # Inline numbered list ("1) ... 2) ..." or "1. ... 2. ...")
    inline_num = re.split(r"(?:^|\s)(?=\d+[.)]\s+)", clean)
    inline_num = [
        re.sub(r"^\d+[.)]\s+", "", part).strip(" ;")
        for part in inline_num
        if re.match(r"^\d+[.)]\s+", part.strip())
    ]
    if len(inline_num) >= 2:
        return inline_num

    # Semicolon split when multiple segments each carry their own deliverable cue
    semi_parts = [p.strip() for p in clean.split(";") if p.strip()]
    if len(semi_parts) >= 2 and sum(1 for p in semi_parts if _DELIVERABLE_CUE_RE.search(p)) >= 2:
        return semi_parts

    return [clean]


def _clean_title(segment: str) -> str:
    txt = _URL_RE.sub("", segment).strip()
    txt = re.sub(
        r"^(?:ребят[а,]?|коллеги|группа|внимание[!:]?|напоминание[!:]?|срочно[!:]?|объявление[!:]?|"
        r"балалар[а,]?|достар[а,]?|ескерту[!:]?|назар\s+аударыңыздар[!:]?|"
        r"guys[!,:]?|everyone[!,:]?|reminder[!,:]?|attention[!,:]?|fyi[!,:]?)\s*",
        "",
        txt,
        flags=re.IGNORECASE,
    ).strip()
    txt = re.sub(r"\s+", " ", txt).strip(" .,:;")
    if not txt:
        return "Учебное задание"
    return (txt[0].upper() + txt[1:])[:140]


def extract_candidates(
    text: str,
    *,
    reference_datetime: datetime,
    tz_name: str = "Asia/Almaty",
) -> ExtractionResult:
    """Deterministically extracts assignment candidates and deadlines from a chat message."""
    tz = _resolve_tz(tz_name)
    ref_local = (
        reference_datetime.replace(tzinfo=tz)
        if reference_datetime.tzinfo is None
        else reference_datetime.astimezone(tz)
    )

    is_noise, reason = _is_chat_noise(text)
    if is_noise:
        return ExtractionResult(candidates=[], is_noise=True, noise_reason=reason)

    from app.chat_actions import detect_subject

    segments = _split_multi_tasks(text)
    candidates: list[ExtractedCandidate] = []
    for seg in segments:
        seg_noise, _ = _is_chat_noise(seg)
        if seg_noise and len(segments) > 1:
            continue
        is_resched = has_correction_cues(seg) or bool(_RESCHEDULE_SPLIT_RE.search(seg))
        deadline_iso, uncertain_dl = _extract_deadline(seg, ref_local, is_reschedule=is_resched)
        uncertain_fields = ["deadline"] if uncertain_dl else []
        candidates.append(
            ExtractedCandidate(
                title=_clean_title(seg),
                deadline=deadline_iso,
                uncertain_deadline=uncertain_dl,
                uncertain_fields=uncertain_fields,
                is_reschedule=is_resched,
                subject=detect_subject(seg),
                evidence=seg[:300],
            )
        )

    if not candidates:
        return ExtractionResult(candidates=[], is_noise=True, noise_reason="no_valid_segments")
    return ExtractionResult(candidates=candidates, is_noise=False)
