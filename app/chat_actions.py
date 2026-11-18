"""Natural language task creation and completion inside Telegram chat."""

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.db import changed, revision
from app.models import Task
from app.service import add_task
from app.telegram_ui import button, inline

SUBJECT_KEYWORDS = [
    ("физик", "Физика"),
    ("кулон", "Физика"),
    ("кинематик", "Физика"),
    ("ньютон", "Физика"),
    ("динамик", "Физика"),
    ("термодинамик", "Физика"),
    ("электрич", "Физика"),
    ("матем", "Математика"),
    ("алгебр", "Математика"),
    ("геометр", "Математика"),
    ("тригонометр", "Математика"),
    ("дискриминант", "Математика"),
    ("биолог", "Биология"),
    ("хим", "Химия"),
    ("информ", "Информатика"),
    ("программ", "Информатика"),
    ("англ", "Иностранный язык"),
    ("литератур", "Литература"),
    ("русск", "Русский язык"),
    ("истор", "История"),
    ("географ", "География"),
]


def detect_subject(text):
    low = text.lower()
    for kw, subj in SUBJECT_KEYWORDS:
        if kw in low:
            return subj
    return "Общее"


def stems(text):
    words = re.findall(r"[a-zA-Zа-яА-ЯёЁ]{3,}", text.lower())
    res = set()
    for w in words:
        res.add(w)
        if len(w) >= 4:
            res.add(re.sub(r"[аяоеуюыиье]+$", "", w))
        if len(w) >= 5:
            res.add(w[:4])
            res.add(w[:5])
    return res


def task_matches(title, subject, query):
    q_low = query.lower()
    t_low = title.lower()
    s_low = subject.lower()
    if q_low in t_low or q_low in s_low or t_low in q_low:
        return True
    q_stems = stems(query)
    target_stems = stems(title) | stems(subject)
    return bool(q_stems & target_stems)


def parse_task_intent(text, tz=None, now=None, user_id=""):
    clean = text.strip()

    if tz is None:
        tz = ZoneInfo("Asia/Qyzylorda")
    if now is None:
        now = datetime.now(tz)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=tz)
    else:
        now = now.astimezone(tz)

    # 0. Socratic Tutor ongoing session check:
    if user_id:
        from app.brain_orchestrator import _is_explicit_escape_from_socratic
        from app.session_context import get_socratic_state

        soc = get_socratic_state(user_id)
        if soc and soc.is_active:
            is_task_mgmt = bool(
                re.match(
                    r"^(?:запланируй|напомни|поставь\s+задачу|добавь\s+задачу)\b",
                    clean,
                    re.IGNORECASE,
                )
            )
            if not is_task_mgmt and not _is_explicit_escape_from_socratic(clean):
                return {
                    "action": "socratic",
                    "text": clean,
                    "user_id": user_id,
                    "is_ongoing": True,
                    "subject": soc.subject,
                }

    # 1. Complete task intent:
    # "я сделал физику", "выполнил домашку по геометрии", "завершил подготовку"
    complete_pattern = r"^(?:я\s+)?(?:сделал[а-я]?|выполнил[а-я]?|завершил[а-я]?|решил[а-я]?|закончил[а-я]?)\s+(.+)$"
    m_comp = re.match(complete_pattern, clean, re.IGNORECASE)
    if m_comp:
        from app.reflex_gate import _is_non_task_completion_phrase

        query = m_comp.group(1).strip()
        # Ensure it's not a question or a physics/math calculation step
        if not query.endswith("?") and not _is_non_task_completion_phrase(query):
            return {"action": "complete", "query": query}

    # 2. Create task intent:
    # "запланируй...", "напомни...", "добавь задачу..."
    create_pattern = r"^(?:запланируй|напомни|поставь|добавь(?:\s+задачу)?)\s*(?::\s*)?(.+)$"
    m_create = re.match(create_pattern, clean, re.IGNORECASE)
    if m_create:
        body = m_create.group(1).strip()
        if body.endswith("?"):
            return None

        # Extract duration
        duration = 45
        m_dur = re.search(r"на\s+(\d+)\s*(?:мин|минут|ч|час)", body, re.IGNORECASE)
        if m_dur:
            val = int(m_dur.group(1))
            if "ч" in m_dur.group(0).lower():
                duration = val * 60
            else:
                duration = val
            body = body[: m_dur.start()] + body[m_dur.end() :]

        # Extract deadline
        target_date = now.date()
        target_time = (18, 0)

        if "послезавтра" in body.lower():
            target_date = now.date() + timedelta(days=2)
            body = re.sub(r"на\s+послезавтра|послезавтра", "", body, flags=re.IGNORECASE)
        elif "завтра" in body.lower():
            target_date = now.date() + timedelta(days=1)
            body = re.sub(r"на\s+завтра|завтра", "", body, flags=re.IGNORECASE)
        elif "сегодня" in body.lower():
            target_date = now.date()
            body = re.sub(r"на\s+сегодня|сегодня", "", body, flags=re.IGNORECASE)

        has_explicit_hour = False
        m_time = re.search(r"(?:в|к|до)\s+(\d{1,2}):(\d{2})", body, re.IGNORECASE)
        if m_time:
            hour = int(m_time.group(1))
            minute = int(m_time.group(2))
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                target_time = (hour, minute)
            body = body[: m_time.start()] + body[m_time.end() :]
        else:
            m_hour = re.search(
                r"(?:в|к|до)\s+(\d{1,2})\s*(?:ч|час|часов|:00)?", body, re.IGNORECASE
            )
            if m_hour:
                hour = int(m_hour.group(1))
                if 0 <= hour <= 23:
                    target_time = (hour, 0)
                    has_explicit_hour = True
                body = body[: m_hour.start()] + body[m_hour.end() :]

        has_schedule_info = bool(
            m_dur
            or m_time
            or has_explicit_hour
            or any(
                w in clean.lower()
                for w in ("завтра", "послезавтра", "сегодня", "минут", "мин", "час")
            )
            or ":" in clean
        )
        if not has_schedule_info:
            return None

        deadline_dt = datetime(
            target_date.year,
            target_date.month,
            target_date.day,
            target_time[0],
            target_time[1],
            tzinfo=tz,
        )
        if deadline_dt < now and target_date == now.date():
            deadline_dt = deadline_dt + timedelta(days=1)

        subject = detect_subject(clean)

        # Clean title
        title = re.sub(r"\s+", " ", body).strip(" :.,;")
        if not title:
            title = f"Занятие по предмету {subject}"
        else:
            title = title[0].upper() + title[1:]

        return {
            "action": "create",
            "title": title[:100],
            "subject": subject,
            "duration_minutes": duration,
            "deadline": deadline_dt,
        }

    # 2.5. Socratic Tutor problem intent:
    from app.socratic_tutor import is_socratic_trigger

    if is_socratic_trigger(clean):
        subject = detect_subject(clean)
        return {
            "action": "socratic",
            "text": clean,
            "problem_text": clean,
            "user_id": user_id,
            "is_ongoing": False,
            "subject": subject,
        }

    # 2.6. Spaced repetition / Review summary intent:
    review_trigger_pattern = (
        r"^(?:(?:а|и|пожалуйста)\s+)*(?:что|какие\s+карточки)\s+(?:мне\s+)?(?:нужно\s+)?повторить|"
        r"^(?:сессия\s+повторения|интервальное\s+повторение|повторение\s+карточек|карточки\s+на\s+повторение|"
        r"сколько\s+карточек\s+(?:к\s+повторению|осталось\s+повторить))\b"
    )
    if re.search(review_trigger_pattern, clean, re.IGNORECASE):
        return {
            "action": "review_summary",
            "text": clean,
            "user_id": user_id,
        }

    # 2.7. Deep Research intent (Phase 2.4):
    research_pattern = (
        r"^(?:(?:а|и|пожалуйста)\s+)*(?:можешь\s+(?:ли\s+)?)?"
        r"(?:исследуй(?:те)?|проведи(?:те)?\s+(?:глубокое\s+)?исследование|глубокое\s+исследование|deep\s+research|"
        r"аналитический\s+отчет|аналитический\s+отчёт|собери\s+источники(?:\s+по)?)\s*(?::\s*)?(.+)$"
    )
    m_research = re.match(research_pattern, clean, re.IGNORECASE)
    if m_research:
        raw_topic = m_research.group(1).strip(" :.,;?")
        cleaned_topic = re.sub(
            r"^(?:по\s+теме|тему|о|об|про|по)\s+", "", raw_topic, flags=re.IGNORECASE
        ).strip(" :.,;?")
        topic = cleaned_topic or raw_topic
        subject = detect_subject(clean)
        return {
            "action": "research",
            "topic": topic,
            "subject": subject,
            "user_query": clean,
        }

    # 2.8. Smart Choice / Travel Comparison intent (Phase 3.3):
    choice_pattern = (
        r"^(?:(?:а|и|пожалуйста)\s+)*(?:можешь\s+(?:ли\s+)?)?"
        r"(?:сравни(?:те)?|подбери(?:те)?|помоги\s+выбрать|что\s+лучше\s+выбрать|матрица\s+сравнения)\s*(?::\s*)?(.+)$"
    )
    m_choice = re.match(choice_pattern, clean, re.IGNORECASE)
    if m_choice:
        raw_query = m_choice.group(1).strip(" :.,;?")
        low_q = raw_query.lower()
        cat = "auto"
        if any(
            w in low_q for w in ("отел", "гостиниц", "жиль", "хостел", "апарт", "где остановить")
        ):
            cat = "hotel"
        elif any(
            w in low_q
            for w in (
                "билет",
                "поезд",
                "самолет",
                "самолёт",
                "рейс",
                "доехать",
                "добраться",
                "транспорт",
            )
        ):
            cat = "transport"
        elif any(
            w in low_q
            for w in (
                "коворкинг",
                "кафе для",
                "библиотек",
                "позаниматься где",
                "место для учебы",
            )
        ):
            cat = "coworking"
        elif any(
            w in low_q for w in ("ноутбук", "лэптоп", "планшет", "макбук", "техник", "компьютер")
        ):
            cat = "device"

        return {
            "action": "smart_choice",
            "query": raw_query,
            "category": cat,
            "user_query": clean,
        }

    # 2.9. Account Ecosystem & Integrations Hub intent (Phase 4):
    integration_pattern = (
        r"^(?:(?:а|и|пожалуйста)\s+)*(?:можешь\s+(?:ли\s+)?)?"
        r"(?:(?:покажи(?:те)?\s+)?интеграци[ия]|(?:покажи(?:те)?\s+)?подключенные\s+сервисы|"
        r"подключи(?:ть)?|настрой(?:ть)?|экспортируй(?:те)?|синхронизируй(?:те)?|выгрузи(?:те)?|"
        r"покажи\s+(?:мои\s+)?репозитори[ия])\s*(?::\s*)?(.+)?$"
    )
    m_int = re.match(integration_pattern, clean, re.IGNORECASE)
    if m_int:
        rest = (m_int.group(1) or "").strip().lower()
        target = "hub"
        if any(
            w in rest
            for w in (
                "google",
                "гугл",
                "calendar",
                "календар",
                "drive",
                "диск",
                "docs",
                "докс",
                "gmail",
            )
        ):
            target = "google"
        elif any(w in rest for w in ("notion", "ноушен", "ноушн")):
            target = "notion"
        elif any(w in rest for w in ("github", "гитхаб", "репозитор")):
            target = "github"

        is_export = any(w in clean.lower() for w in ("экспорт", "синхрониз", "сохрани в"))
        is_list_repos = any(w in clean.lower() for w in ("репозитор", "репо"))

        return {
            "action": "integration",
            "target": target,
            "is_export": is_export,
            "is_list_repos": is_list_repos,
            "user_query": clean,
        }

    # 2.10. Autonomous Web Watcher intent (Phase 5):
    watch_pattern = (
        r"^(?:(?:а|и|пожалуйста)\s+)*(?:можешь\s+(?:ли\s+)?)?"
        r"(?:следи\s+за|отслеживай(?:\s+изменения\s+(?:на|в))?|мониторь|проверь\s+обновления\s+(?:на|в)|"
        r"покажи\s+отслеживаемые\s+страницы|мои\s+подписки\s+на\s+страницы|веб[- ]слежени[ея])\s*(?::\s*)?(.+)?$"
    )
    m_watch = re.match(watch_pattern, clean, re.IGNORECASE)
    if m_watch:
        rest = (m_watch.group(1) or "").strip()
        m_url = re.search(r"(https?://\S+)", clean)
        url = m_url.group(1).rstrip(".,;)>") if m_url else None

        selector = ""
        m_sel = re.search(
            r"(?:селектор[а-я]*|блок[а-я]*)\s*(?::\s*)?([#\.][\w-]+)", clean, re.IGNORECASE
        )
        if m_sel:
            selector = m_sel.group(1)

        return {
            "action": "web_watcher",
            "url": url,
            "selector": selector,
            "query": rest,
            "user_query": clean,
        }

    # 3. Media & Study note intent (conspectus, audio, infographic, illustration, or specific topic explanation):
    # Personal document/material search is handled by document search / RAG, not notes/media creation:
    if re.search(
        r"\b(?:в|по)\s+мо(?:их|им)\s+(?:материал[а-я]*|документ[а-я]*|файл[а-я]*|запис[а-я]*)",
        clean,
        re.IGNORECASE,
    ):
        return None

    draw_pattern = (
        r"^(?:(?:а|и|теперь|еще|ещё|также|пожалуйста)\s+)*(?:можешь\s+(?:ли\s+)?)?"
        r"(?:нарисуй(?:те)?|изобрази(?:те)?|сгенерируй(?:те)?\s+(?:изображени[ея]|картинк[уа]|фото(?:графи[юя])?))\s*(?::\s*)?(.+)$"
    )

    media_verbs = (
        r"(?:можешь\s+(?:ли\s+)?(?:скинуть|отправить|показать|сделать|нарисовать|создать|сгенерировать|найти|поискать|скачать)|"
        r"скинь(?:те)?|отправь(?:те)?|покажи(?:те)?|нарисуй(?:те)?|найди(?:те)?|поищи(?:те)?|скачай(?:те)?|подготовь(?:те)?|"
        r"сделай(?:те)?|составь(?:те)?|создай(?:те)?|сгенерируй(?:те)?|напиши(?:те)?|озвучь(?:те)?)"
    )
    media_fillers = r"(?:(?:мне|нам|в\s+интернете|в\s+сети|пожалуйста|плиз)\s+)*"
    media_adj = r"(?:(?:реальн[а-я]*|настоящ[а-я]*|красив[а-я]*|наглядн[а-я]*|подробн[а-я]*|точн[а-я]*|кратк[а-я]*|быстр[а-я]*|2[dд]-?|научн[а-я]*|схематичн[а-я]*)\s+)*"
    media_nouns = (
        r"(?:конспект[а-я]*|шпаргалк[уа]|памятк[уа]|материал[ы]?|инфографик[уа]|плакат[а-я]*|постер[а-я]*|презентаци[юя]|слайд[а-я]*|таблиц[а-я]*|расчет[а-я]*|расчёт[а-я]*|excel|эксель|xlsx|файл[а-я]*|схем[уа]|диаграмм[уа]|"
        r"график[а-я]*|чертеж[а-я]*|чертёж[а-я]*|скриншот[а-я]*|аудио(?:-конспект|урок)?|голосовое|"
        r"фото(?:графи[юя])?|картинк[уа]|иллюстраци[юя]|рисунок|изображени[ея]|выжимк[уа])\b"
    )

    media_pattern = (
        r"^(?:(?:а|и|теперь|еще|ещё|также|пожалуйста)\s+)*"
        rf"(?:{media_verbs}\s+)*"
        rf"{media_fillers}"
        rf"{media_adj}"
        rf"{media_nouns}"
        r"(?:\s+\b(?:по|к|для|на\s+тему|с|со|про|о|об)\b)?\s*(?::\s*)?(.+)$"
    )
    voice_pattern = (
        r"^(?:(?:а|и|теперь|еще|ещё|также|пожалуйста)\s+)*(?:можешь\s+(?:ли\s+)?)?"
        r"(?:озвучь(?:те)?)\s*(?:голосом\s+|кратко\s+)?(?:\s+\b(?:про|о|по|к)\b)?\s*(?::\s*)?(.+)$"
    )
    modify_pattern = (
        r"^(?:(?:а|и|теперь|еще|ещё|также|пожалуйста)\s+)*(?:можешь\s+(?:ли\s+)?)?"
        r"(?:добавь(?:те)?|добавить|дорисуй(?:те)?|дорисовать|поменяй(?:те)?|поменять|измени(?:те)?|изменить|"
        r"перекрась(?:те)?|перекрасить|убери(?:те)?|убрать|"
        r"(?:сделай(?:те)?|сделать)\s+(?:поезд|график|схему|рисунок|картинку|фото|стрелку|вектор|цвет|фон)|"
        r"покажи(?:те)?\s+(?:как|где)|"
        r"а\s+если\s+(?:поезд|тело|он|скорость|ускорение))\s*(?::\s*)?(.+)$"
    )

    m_mod = re.match(modify_pattern, clean, re.IGNORECASE)
    if m_mod:
        raw_topic = m_mod.group(1).strip(" :.,;?")
        subject = detect_subject(clean)
        topic = raw_topic or clean

        if user_id:
            from app.session_context import resolve_contextual_query

            ctx = resolve_contextual_query(clean, user_id)
            if ctx.get("active_visual"):
                topic = ctx["resolved_topic"]

        return {
            "action": "notes",
            "topic": topic,
            "subject": subject,
            "format": "img",
            "user_query": clean,
            "is_modification": True,
        }

    m_notes = (
        re.match(draw_pattern, clean, re.IGNORECASE)
        or re.match(media_pattern, clean, re.IGNORECASE)
        or re.match(voice_pattern, clean, re.IGNORECASE)
    )
    if m_notes:
        raw_topic = m_notes.group(1).strip(" :.,;?")
        raw_topic = re.sub(r"^(?:мне|нам|пожалуйста)\s+", "", raw_topic, flags=re.IGNORECASE).strip(
            " :.,;?"
        )
        if raw_topic:
            fmt = "pdf"
            low_full = clean.lower()
            if any(
                w in low_full
                for w in (
                    "инфографик",
                    "плакат",
                    "постер",
                    "300 dpi",
                    "300dpi",
                    "выноск",
                    "схем",
                    "диаграмм",
                    "фото",
                    "картинк",
                    "иллюстраци",
                    "рисунок",
                    "изображени",
                    "нарисуй",
                    "изобрази",
                    "2d",
                    "2д",
                    "график",
                    "чертеж",
                    "чертёж",
                )
            ):
                fmt = "img"
            elif (
                "аудио" in low_full
                or "озвуч" in low_full
                or "голос" in low_full
                or "мп3" in low_full
                or "mp3" in low_full
                or "подкаст" in low_full
            ):
                fmt = "audio"
            elif "docx" in low_full or "ворд" in low_full or "word" in low_full:
                fmt = "docx"
            elif (
                "pptx" in low_full
                or "презентаци" in low_full
                or "слайд" in low_full
                or "powerpoint" in low_full
            ):
                fmt = "pptx"
            elif (
                "xlsx" in low_full
                or "excel" in low_full
                or "эксель" in low_full
                or "таблиц" in low_full
                or "расчетн" in low_full
                or "расчётн" in low_full
            ):
                fmt = "xlsx"
            elif "html" in low_full or "веб" in low_full:
                fmt = "html"
            elif "pdf" in low_full or "пдф" in low_full:
                fmt = "pdf"

            topic = re.sub(
                r"\b(?:в|в\s+формате|голосом|кратко)?\s*(?:pdf|пдф|docx|word|ворд|pptx|презентаци[юя]|слайд[ы]?|powerpoint|xlsx|excel|эксель|таблиц[а-я]*|расчет[а-я]*|расчёт[а-я]*|html|хтмл|аудио|голос[ом]*|мп3|mp3|фото(?:графи[юя])?|картинк[уа]|схем[уа]|инфографик[уа])\b",
                "",
                raw_topic,
                flags=re.IGNORECASE,
            ).strip(" :.,;?")
            if not topic:
                topic = raw_topic

            subject = detect_subject(clean)
            return {
                "action": "notes",
                "topic": topic,
                "subject": subject,
                "format": fmt,
                "user_query": clean,
            }

    # 4. Resilient visual intent fallback (catches any missed photo/image/diagram queries)
    visual_action_words = (
        "скинь",
        "найди",
        "покажи",
        "отправь",
        "сделай",
        "нарисуй",
        "создай",
        "сгенерируй",
        "поищи",
        "скачай",
    )
    visual_target_words = (
        "фото",
        "картинк",
        "схем",
        "рисунок",
        "изображени",
        "график",
        "чертеж",
        "чертёж",
        "инфографик",
        "скриншот",
    )
    low_clean = clean.lower()
    if (
        not re.search(r"\b(?:в|по)\s+мо(?:их|им)\b", clean, re.IGNORECASE)
        and any(w in low_clean for w in visual_action_words)
        and any(w in low_clean for w in visual_target_words)
    ):
        m_vis = re.search(
            r"(?:фото(?:графи[юя])?|картинк[уа]|схем[уа]|рисунок|изображени[ея]|график[а-я]*|чертеж[а-я]*|чертёж[а-я]*|инфографик[уа]|скриншот[а-я]*)\s*(?:\b(?:по|к|для|на\s+тему|с|со|про|о|об)\b)?\s*(.+)$",
            clean,
            re.IGNORECASE,
        )
        raw_topic = m_vis.group(1).strip(" :.,;?") if m_vis else clean
        subject = detect_subject(clean)
        return {
            "action": "notes",
            "topic": raw_topic or clean,
            "subject": subject,
            "format": "img",
            "user_query": clean,
        }

    return None


def execute_chat_action(
    c,
    user,
    text,
    timezone_name="Asia/Qyzylorda",
    now=None,
    message_id=None,
    structured_data: dict | None = None,
):
    try:
        tz = ZoneInfo(timezone_name) if isinstance(timezone_name, str) else timezone_name
    except ZoneInfoNotFoundError:
        tz = ZoneInfo("UTC")

    intent = parse_task_intent(text, tz=tz, now=now, user_id=user)
    if not intent:
        return None

    from app.session_context import use_session_db

    with use_session_db(c):
        return _execute_chat_action_inner(
            c,
            user,
            text,
            intent,
            tz,
            now=now,
            message_id=message_id,
            structured_data=structured_data,
        )


def _execute_chat_action_inner(
    c,
    user,
    text,
    intent,
    tz,
    now=None,
    message_id=None,
    structured_data: dict | None = None,
):

    stamp = datetime.now(tz) if now is None else now
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=tz)

    if intent["action"] == "create":
        task_obj = Task(
            title=intent["title"],
            duration_minutes=intent["duration_minutes"],
            deadline=intent["deadline"].isoformat(),
            subject=intent["subject"],
            exam_weight=0.0,
            message_id=message_id,
        )
        task_id = add_task(c, user, task_obj)

        dl_dt = intent["deadline"]
        date_str = (
            "сегодня"
            if dl_dt.date() == stamp.date()
            else "завтра"
            if dl_dt.date() == stamp.date() + timedelta(days=1)
            else dl_dt.strftime("%d.%m")
        )
        time_str = dl_dt.strftime("%H:%M")

        reply_text = (
            f"⚡ **Задача запланирована:** «{intent['title']}»\n"
            f"📚 Предмет: {intent['subject']}\n"
            f"⏱ Длительность: {intent['duration_minutes']} мин\n"
            f"📅 Срок сдачи: {date_str} в {time_str}\n\n"
            "Я напомню тебе заранее, чтобы спокойно всё успеть 🚀 Если закончишь раньше — жми кнопку или напиши «Сделал»!"
        )

        markup = inline(
            [
                button("✅ Завершить", f"tc:{task_id}"),
                button("⏰ +1 час", f"tp:{task_id}"),
                button("📝 Конспект", f"sn:{task_id}"),
            ],
            [
                button("❌ Отменить", f"tx:{task_id}"),
            ],
        )

        return {
            "task_id": task_id,
            "text": reply_text,
            "reply_markup": markup,
        }

    if intent["action"] == "socratic":
        from app.socratic_tutor import handle_socratic_turn

        socr_result = handle_socratic_turn(
            user_id=user,
            user_text=text,
            subject=intent.get("subject", "Физика"),
            problem_text=intent.get("problem_text", ""),
        )
        return {
            "text": socr_result["text"],
            "reply_markup": socr_result.get("reply_markup"),
            "socratic_step": socr_result.get("step"),
            "socratic_status": socr_result.get("status"),
        }

    if intent["action"] == "review_summary":
        from app.learning import due_fsrs_review_summary

        summary = due_fsrs_review_summary(c, user)
        if summary and summary["due_count"] > 0:
            msg = (
                f"🧠 **Интервальное повторение FSRS:**\n\n"
                f"К повторению готово: **{summary['due_count']} карточек**.\n"
                f"• Основной фокус: **{summary['subject']}** ({summary['topic']})\n"
                f"• Рекомендуемое время: ~{summary['recommended_minutes']} минут\n\n"
                f"Алгоритм FSRS уже рассчитал забываемость и выстроил карточки по приоритету удержания памяти 🚀"
            )
            markup = inline(
                [button("📖 Начать повторение", "review")],
                [button("📊 Статистика", "rs")],
            )
        else:
            msg = (
                "🎉 **Все карточки повторены!**\n\n"
                "На данный момент нет карточек, требующих срочного повторения. Твоё удержание памяти находится на целевом уровне (90%+).\n"
                "Новые интервалы откроются по расписанию FSRS!"
            )
            markup = inline(
                [button("➕ Добавить карточку", "reviewhelp")],
                [button("📊 Статистика", "rs")],
            )
        return {
            "text": msg,
            "reply_markup": markup,
        }

    if intent["action"] == "research":
        from app.research_engine import deep_research_sync, format_research_telegram_response

        report = deep_research_sync(
            topic=intent["topic"],
            subject=intent.get("subject", "Общее"),
            max_sources=5,
        )
        reply_text = format_research_telegram_response(report)

        topic_tag = intent["topic"][:16].replace(" ", "_")
        markup = inline(
            [
                button("📝 Конспект", f"rn:notes:{topic_tag}"),
                button("📊 Презентация", f"rn:pptx:{topic_tag}"),
            ],
            [
                button("📈 Таблица", f"rn:xlsx:{topic_tag}"),
            ],
        )

        return {
            "action": "research",
            "topic": intent["topic"],
            "subject": intent.get("subject", "Общее"),
            "report": report.to_dict(),
            "text": reply_text,
            "reply_markup": markup,
        }

    if intent["action"] == "smart_choice":
        from app.travel_module import (
            format_comparison_telegram_response,
            generate_smart_choice_matrix,
        )

        matrix = generate_smart_choice_matrix(
            query=intent["query"],
            category=intent.get("category", "auto"),
            user_id=user,
            connection=c,
        )
        reply_text, markup = format_comparison_telegram_response(matrix)

        return {
            "action": "smart_choice",
            "query": intent["query"],
            "category": matrix.category,
            "matrix_id": matrix.matrix_id,
            "winner_id": matrix.winner_id,
            "matrix": matrix.to_dict(),
            "text": reply_text,
            "reply_markup": markup,
        }

    if intent["action"] == "integration":
        from app.auth_hub import list_user_integrations
        from app.google_connector import create_google_doc, is_google_connected
        from app.notion_github_connector import (
            export_notes_to_notion,
            is_github_connected,
            is_notion_connected,
            list_github_repositories,
        )

        target = intent.get("target", "hub")

        if intent.get("is_export"):
            if target == "google":
                if not is_google_connected(c, user):
                    reply_text = (
                        "🔒 **Аккаунт Google Workspace не подключен.**\n\n"
                        "Для безопасного экспорта конспектов в Google Docs и синхронизации с Google Calendar "
                        "авторизуйтесь через наш защищенный OAuth 2.0 PKCE Hub.\n\n"
                        "⚠️ *В целях безопасности пароли и токены никогда не запрашиваются и не пересылаются в чат.*"
                    )
                    markup = inline(
                        [button("🔗 Подключить Google", "app:integrations:google")],
                        [button("⚙️ Все интеграции", "app:integrations")],
                    )
                    return {"action": "integration", "text": reply_text, "reply_markup": markup}
                last_doc = c.execute(
                    "SELECT name, text FROM documents WHERE user_id=? ORDER BY id DESC LIMIT 1",
                    (user,),
                ).fetchone()
                doc_title = last_doc["name"] if last_doc else "Конспект Knowly"
                doc_text = last_doc["text"] if last_doc else "Учебный конспект Knowly"
                res = create_google_doc(c, user, doc_title, doc_text)
                reply_text = (
                    f"📄 **Конспект успешно экспортирован в Google Docs!**\n\n"
                    f"Документ: «{res['title']}»\n"
                    f"🔗 Ссылка: {res['url']}"
                )
                markup = inline([button("🌐 Открыть документ", "documents")])
                return {"action": "integration", "text": reply_text, "reply_markup": markup}

            if target == "notion":
                if not is_notion_connected(c, user):
                    reply_text = (
                        "🔒 **Аккаунт Notion не подключен.**\n\n"
                        "Для экспорта конспектов и карточек FSRS в Notion подключите рабочее пространство через безопасный OAuth 2.0 PKCE Hub.\n\n"
                        "⚠️ *Токены защищены шифрованием AES-GCM и никогда не передаются в чат.*"
                    )
                    markup = inline(
                        [button("🔗 Подключить Notion", "app:integrations:notion")],
                        [button("⚙️ Все интеграции", "app:integrations")],
                    )
                    return {"action": "integration", "text": reply_text, "reply_markup": markup}
                last_doc = c.execute(
                    "SELECT name, text FROM documents WHERE user_id=? ORDER BY id DESC LIMIT 1",
                    (user,),
                ).fetchone()
                doc_title = last_doc["name"] if last_doc else "Конспект Knowly"
                doc_text = last_doc["text"] if last_doc else "Учебный конспект Knowly"
                res = export_notes_to_notion(c, user, doc_title, doc_text)
                reply_text = (
                    f"📑 **Материал успешно экспортирован в Notion!**\n\n"
                    f"Страница: «{res['title']}»\n"
                    f"🔗 Ссылка: {res['url']}"
                )
                markup = inline([button("📎 Документы", "documents")])
                return {"action": "integration", "text": reply_text, "reply_markup": markup}

        if intent.get("is_list_repos") or target == "github":
            if not is_github_connected(c, user):
                reply_text = (
                    "🔒 **GitHub не подключен.**\n\n"
                    "Для просмотра учебных репозиториев и помощи в разборе кода подключите GitHub в безопасном Hub интеграций.\n\n"
                    "⚠️ *Токены не попадают в чат и шифруются в Supabase Vault.*"
                )
                markup = inline(
                    [button("🔗 Подключить GitHub", "app:integrations:github")],
                    [button("⚙️ Все интеграции", "app:integrations")],
                )
                return {"action": "integration", "text": reply_text, "reply_markup": markup}
            repos = list_github_repositories(c, user)
            repo_lines = [
                f"• **{r['name']}** ({r['language']}) — {r['description'] or 'Без описания'}"
                for r in repos[:5]
            ]
            reply_text = (
                "🐙 **Ваши репозитории на GitHub:**\n\n"
                + "\n".join(repo_lines)
                + "\n\nВы можете попросить меня разобрать код любого файла из этих репозиториев!"
            )
            markup = inline([button("⚙️ Интеграции", "app:integrations")])
            return {"action": "integration", "text": reply_text, "reply_markup": markup}

        # Default integrations status overview:
        items = list_user_integrations(c, user)
        status_lines = []
        for it in items:
            st = (
                "✅ Подключено (" + it["account_label"] + ")"
                if it["status"] == "connected"
                else "⚪ Не подключено"
            )
            status_lines.append(f"{it['icon']} **{it['name']}**: {st}")

        reply_text = (
            "🔐 **Центр интеграций Knowly (Auth Hub):**\n\n"
            + "\n".join(status_lines)
            + "\n\nВсе интеграции работают по безопасному протоколу OAuth 2.0 PKCE. Токены шифруются AES-GCM и никогда не передаются в открытый чат."
        )
        markup = inline(
            [button("📅 Google Workspace", "app:integrations:google")],
            [
                button("📑 Notion", "app:integrations:notion"),
                button("🐙 GitHub", "app:integrations:github"),
            ],
        )
        return {"action": "integration", "text": reply_text, "reply_markup": markup}

    if intent["action"] == "web_watcher":
        from app.web_watcher import (
            check_target_for_changes,
            create_watch_target,
            list_watch_targets,
        )

        url = intent.get("url")
        if url:
            target = create_watch_target(
                c,
                user_id=user,
                url=url,
                selector=intent.get("selector", ""),
                interval_hours=24,
            )
            # Establish baseline snapshot
            check_target_for_changes(c, user_id=user, target_id=target["id"])
            reply_text = (
                f"🌐 **Автономное слежение включено:**\n\n"
                f"📌 Страница: {url}\n"
                + (f"🎯 Селектор: `{intent['selector']}`\n" if intent.get("selector") else "")
                + "⏱ Интервал проверки: каждые 24 часа (фоновый Playwright)\n\n"
                "✅ **Базовый снимок сохранён.** При малейшем изменении расписания или текста Knowly сделает скриншот и моментально пришлёт уведомление с выжимкой правок 🚀"
            )
            markup = inline(
                [button("🔍 Проверить сейчас", f"ww:check:{target['id']}")],
                [button("🔕 Отключить слежение", f"ww:mute:{target['id']}")],
            )
            return {
                "action": "web_watcher",
                "target_id": target["id"],
                "url": url,
                "text": reply_text,
                "reply_markup": markup,
            }

        # Otherwise list existing watched targets
        targets = list_watch_targets(c, user)
        if not targets:
            reply_text = (
                "🌐 **Центр автономного веб-слежения (Web Watcher):**\n\n"
                "Вы пока не добавили страницы для мониторинга.\n\n"
                "Чтобы поставить задачу агенту, отправьте ссылку, например:\n"
                "• *«Следи за страницей https://university.edu/schedule»*\n"
                "• *«Отслеживай изменения на https://vuz.kz/exams селектор #exam-table»*"
            )
            markup = inline([button("📋 Задачи", "tasks")])
        else:
            lines = ["🌐 **Ваши отслеживаемые страницы:**\n"]
            for idx, t in enumerate(targets[:5], 1):
                st_icon = "🟢" if t["status"] == "active" else "⏸"
                lines.append(
                    f"{idx}. {st_icon} **{t['title']}**\n   🔗 {t['url']}\n   ⏱ Каждые {t['interval_hours']} ч."
                )
            lines.append("\nПри изменениях бот пришлёт пуш со скриншотом диффа!")
            reply_text = "\n".join(lines)
            markup = inline([button("📋 Мои задачи", "tasks")])

        return {"action": "web_watcher", "text": reply_text, "reply_markup": markup}

    if intent["action"] == "notes":
        from app.session_context import (
            record_audio_artifact,
            record_document_artifact,
            record_visual_artifact,
        )
        from app.study_notes import generate_study_notes

        notes = generate_study_notes(
            c,
            user,
            intent["topic"],
            subject=intent["subject"],
            structured_data=structured_data,
        )
        fmt = intent.get("format", "pdf")
        if fmt == "audio":
            record_audio_artifact(user, notes["document_id"], notes["title"], intent["topic"])
            reply_text = f"🎧 **Аудио-урок: {notes['title']}**\n\nСлушай прямо в плеере Telegram 🎙"
            markup = None
            res = {
                "action": "notes",
                "document_id": notes["document_id"],
                "text": reply_text,
                "reply_markup": None,
                "filename": notes["filename"],
                "file_bytes": notes["file_bytes"],
                "format": fmt,
                "audio_export": {"doc_id": notes["document_id"]},
            }
            return res
        elif fmt == "img":
            record_visual_artifact(
                user_id=user,
                visual_type="code",
                title=notes["title"],
                topic=intent["topic"],
                subject=intent["subject"],
            )
            is_mod = intent.get("is_modification", False)
            is_photo = any(
                w in text.lower()
                for w in (
                    "фото",
                    "снимок",
                    "реальн",
                    "настоящ",
                    "в жизни",
                    "в реальности",
                )
            )
            if is_mod:
                reply_text = (
                    f"🎨 **Обновляю схему: {notes['title']}**\n\nИзменения вносятся ниже 👇"
                )
            elif is_photo:
                reply_text = f"📸 **{notes['title']}**\n\nФотография отправляется ниже 👇"
            else:
                reply_text = (
                    f"🎨 **Наглядный пример: {notes['title']}**\n\nИллюстрация отправляется ниже 👇"
                )
            markup = None
            res = {
                "action": "notes",
                "document_id": notes["document_id"],
                "text": reply_text,
                "reply_markup": None,
                "filename": notes["filename"],
                "file_bytes": notes["file_bytes"],
                "format": fmt,
                "photo_export": {
                    "doc_id": notes["document_id"],
                    "user_query": intent.get("user_query") or text,
                    "is_modification": is_mod,
                },
            }
            return res
        elif fmt == "docx":
            record_document_artifact(
                user_id=user,
                doc_id=notes["document_id"],
                title=notes["title"],
                topic=intent["topic"],
                subject=intent["subject"],
                summary=notes.get("summary_text", ""),
                format="docx",
            )
            reply_text = (
                f"📝 **Конспект Word: {notes['title']}**\n\n"
                f"{notes['summary_text']}\n\n"
                "Файл .docx прикреплен ниже 👇"
            )
            markup = (
                inline([button("🗂 Карточки (тест)", f"fc:q:{notes['document_id']}:0")])
                if notes.get("flashcards")
                else None
            )
        elif fmt == "pptx":
            record_document_artifact(
                user_id=user,
                doc_id=notes["document_id"],
                title=notes["title"],
                topic=intent["topic"],
                subject=intent["subject"],
                summary=notes.get("summary_text", ""),
                format="pptx",
            )
            reply_text = (
                f"📊 **Презентация PowerPoint: {notes['title']}**\n\n"
                f"{notes['summary_text']}\n\n"
                "Файл .pptx прикреплен ниже 👇"
            )
            markup = (
                inline([button("🗂 Карточки (тест)", f"fc:q:{notes['document_id']}:0")])
                if notes.get("flashcards")
                else None
            )
        elif fmt == "xlsx":
            record_document_artifact(
                user_id=user,
                doc_id=notes["document_id"],
                title=notes["title"],
                topic=intent["topic"],
                subject=intent["subject"],
                summary=notes.get("summary_text", ""),
                format="xlsx",
            )
            reply_text = (
                f"📈 **Расчётная таблица Excel: {notes['title']}**\n\n"
                f"{notes['summary_text']}\n\n"
                "Файл .xlsx с формулами и графиками прикреплен ниже 👇"
            )
            markup = (
                inline([button("🗂 Карточки (тест)", f"fc:q:{notes['document_id']}:0")])
                if notes.get("flashcards")
                else None
            )
        elif fmt == "html":
            record_document_artifact(
                user_id=user,
                doc_id=notes["document_id"],
                title=notes["title"],
                topic=intent["topic"],
                subject=intent["subject"],
                summary=notes.get("summary_text", ""),
                format="html",
            )
            reply_text = (
                f"🌐 **Интерактивный конспект: {notes['title']}**\n\n"
                f"{notes['summary_text']}\n\n"
                "Интерактивный HTML-файл прикреплен ниже 👇"
            )
            markup = (
                inline([button("🗂 Карточки (тест)", f"fc:q:{notes['document_id']}:0")])
                if notes.get("flashcards")
                else None
            )
        else:
            record_document_artifact(
                user_id=user,
                doc_id=notes["document_id"],
                title=notes["title"],
                topic=intent["topic"],
                subject=intent["subject"],
                summary=notes.get("summary_text", ""),
                format="pdf",
            )
            reply_text = (
                f"📚 **{notes['title']}**\n\n"
                f"{notes['summary_text']}\n\n"
                "📄 Готовый PDF-конспект уже прикреплен к этому сообщению! Ниже можно также проверить себя по карточкам 👇"
            )
            markup = (
                inline([button("🗂 Карточки (тест)", f"fc:q:{notes['document_id']}:0")])
                if notes.get("flashcards")
                else None
            )

        res = {
            "action": "notes",
            "document_id": notes["document_id"],
            "text": reply_text,
            "reply_markup": markup,
            "filename": notes["filename"],
            "file_bytes": notes["file_bytes"],
            "format": fmt,
            "document_export": {"doc_id": notes["document_id"], "format": fmt},
        }
        return res

    if intent["action"] == "complete":
        rows = c.execute(
            "SELECT t.id, t.title, d.subject FROM tasks t "
            "JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id "
            "WHERE t.user_id=? AND d.status='scheduled'",
            (user,),
        ).fetchall()

        matched = None
        for r in rows:
            if task_matches(r["title"], r["subject"], intent["query"]):
                matched = r
                break

        if matched:
            c.execute(
                "UPDATE task_details SET status='completed' WHERE user_id=? AND task_id=?",
                (user, matched["id"]),
            )
            revision(c, user)
            changed(c, user, "task.completed", matched["id"])

            return {
                "task_id": matched["id"],
                "text": f"🔥 **Красавчик, отличная работа!**\n\nЗадача «{matched['title']}» успешно выполнена 🎉 Вычеркнул из твоего расписания. Так держать!",
                "reply_markup": inline([button("↩️ Отменить (Undo)", f"tu:{matched['id']}")]),
            }
        else:
            return {
                "task_id": None,
                "text": f"Не удалось найти активную задачу по запросу «{intent['query']}». Проверьте список через /tasks.",
                "reply_markup": inline([button("📋 Список задач", "tasks")]),
            }

    return None
