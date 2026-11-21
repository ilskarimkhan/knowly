"""app/session_context.py - High-fidelity multimodal and artifact context window.

Tracks active session artifacts (visuals, study notes, audio) and resolves
conversational coreferences across multi-turn interactions (e.g. 'на этом фото',
'этого поезда', 'его', 'сделай красным').
"""

from __future__ import annotations

import contextvars
import json
import logging
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from typing import Any

_log = logging.getLogger("knowly.session_context")
_active_session_db: contextvars.ContextVar[Any] = contextvars.ContextVar(
    "_active_session_db", default=None
)


@contextmanager
def use_session_db(connection):
    """Binds an active writable DB connection to avoid nested SQLite write locks."""
    if connection is None or getattr(connection, "read_only", False):
        yield
        return
    token = _active_session_db.set(connection)
    try:
        yield
    finally:
        _active_session_db.reset(token)


@dataclass
class VisualArtifact:
    visual_type: str = "code"  # "web_image", "code", "flux", "screenshot"
    entity: str = ""  # e.g. "поезд", "маятник", "автомобиль", "клетка"
    title: str = ""
    topic: str = ""
    subject: str = "Физика"
    description: str = ""
    code: str = ""  # Matplotlib code if available
    url: str = ""  # Wikimedia or web URL
    caption: str = ""
    timestamp: float = field(default_factory=time.time)


@dataclass
class DocumentArtifact:
    doc_id: str = ""
    title: str = ""
    topic: str = ""
    subject: str = "Общее"
    summary: str = ""
    format: str = "pdf"
    timestamp: float = field(default_factory=time.time)


@dataclass
class AudioArtifact:
    doc_id: str = ""
    title: str = ""
    topic: str = ""
    timestamp: float = field(default_factory=time.time)


@dataclass
class SocraticState:
    is_active: bool = False
    step: int = 0  # 0: Inactive, 1: Given & Laws, 2: Reasoning & Math, 3: Final Answer & Summary, 4: Completed
    problem_text: str = ""
    subject: str = "Физика"
    topic: str = ""
    known_data: dict[str, str] = field(default_factory=dict)
    target_variable: str = ""
    key_formula: str = ""
    target_formula: str = ""
    expected_law: str = ""
    problem_type: str = ""
    last_question: str = ""
    step_history: list[dict[str, Any]] = field(default_factory=list)
    hints_given: int = 0
    full_solution: str = ""
    timestamp: float = field(default_factory=time.time)


@dataclass
class UserSessionContext:
    user_id: str
    active_visual: VisualArtifact | None = None
    active_document: DocumentArtifact | None = None
    active_audio: AudioArtifact | None = None
    socratic_state: SocraticState = field(default_factory=SocraticState)
    recent_turns: list[dict[str, str]] = field(default_factory=list)


# In-memory session registry (fast per-process cache)
_SESSION_REGISTRY: dict[str, UserSessionContext] = {}


def clear_session_cache() -> None:
    """Clears in-memory session cache so subsequent reads recover from SQL."""
    _SESSION_REGISTRY.clear()


def _serialize_session(session: UserSessionContext) -> str:
    session.recent_turns = list(session.recent_turns)[-6:]
    payload = {
        "active_visual": asdict(session.active_visual) if session.active_visual else None,
        "active_document": asdict(session.active_document) if session.active_document else None,
        "active_audio": asdict(session.active_audio) if session.active_audio else None,
        "socratic_state": asdict(session.socratic_state)
        if session.socratic_state
        else asdict(SocraticState()),
        "recent_turns": session.recent_turns,
    }
    return json.dumps(payload, ensure_ascii=False)


def _deserialize_session(user_id: str, raw_json: str) -> UserSessionContext:
    data = json.loads(raw_json)
    vis = data.get("active_visual")
    doc = data.get("active_document")
    aud = data.get("active_audio")
    soc = data.get("socratic_state")
    turns = list(data.get("recent_turns") or [])[-6:]
    return UserSessionContext(
        user_id=user_id,
        active_visual=VisualArtifact(**vis) if isinstance(vis, dict) else None,
        active_document=DocumentArtifact(**doc) if isinstance(doc, dict) else None,
        active_audio=AudioArtifact(**aud) if isinstance(aud, dict) else None,
        socratic_state=SocraticState(**soc) if isinstance(soc, dict) else SocraticState(),
        recent_turns=turns,
    )


def _load_user_session(user_id: str) -> UserSessionContext | None:
    try:
        bound_conn = _active_session_db.get()
        if bound_conn is not None:
            row = bound_conn.execute(
                "SELECT payload_json FROM user_session_contexts WHERE user_id=?",
                (user_id,),
            ).fetchone()
        else:
            from app.db import db

            with db(read_only=True) as c:
                row = c.execute(
                    "SELECT payload_json FROM user_session_contexts WHERE user_id=?",
                    (user_id,),
                ).fetchone()
        if row and row["payload_json"]:
            return _deserialize_session(user_id, row["payload_json"])
    except Exception as exc:
        _log.debug("Session context DB load skipped for %s: %s", user_id, exc)
    return None


def _save_user_session(session: UserSessionContext) -> None:
    try:
        payload_json = _serialize_session(session)
        now = time.time()
        bound_conn = _active_session_db.get()
        if bound_conn is not None:
            bound_conn.execute(
                "INSERT INTO user_session_contexts (user_id, payload_json, updated_at) "
                "VALUES (?, ?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET payload_json=excluded.payload_json, updated_at=excluded.updated_at",
                (session.user_id, payload_json, now),
            )
            return
        from app.db import db

        with db(write=True) as c:
            c.execute(
                "INSERT INTO user_session_contexts (user_id, payload_json, updated_at) "
                "VALUES (?, ?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET payload_json=excluded.payload_json, updated_at=excluded.updated_at",
                (session.user_id, payload_json, now),
            )
    except Exception as exc:
        _log.debug("Session context DB save skipped for %s: %s", session.user_id, exc)


def get_user_session(user_id: str) -> UserSessionContext:
    """Retrieves or creates session context for the given user."""
    if not user_id:
        user_id = "default_user"
    if user_id not in _SESSION_REGISTRY:
        loaded = _load_user_session(user_id)
        _SESSION_REGISTRY[user_id] = loaded or UserSessionContext(user_id=user_id)
    return _SESSION_REGISTRY[user_id]


def detect_visual_entity(text: str, title: str = "") -> str:
    """Detects focal physical/educational entity from text or title."""
    combined = f"{text} {title}".lower()
    entities = [
        ("график", ("график", "парабол", "прямая", "гипербол", "синусоид", "кривая", "зависимост")),
        ("поезд", ("поезд", "поезда", "поездом", "вагон", "локомотив", "сапсан", "tgv", "train")),
        ("автомобиль", ("автомобил", "машин", "автобус", "грузовик", "car")),
        ("маятник", ("маятник", "осциллятор", "pendulum")),
        ("наклонная плоскость", ("наклонн", "брусок", "горка")),
        ("ракета", ("ракет", "космос", "спутник", "rocket")),
        ("пружина", ("пружин",)),
        ("клетка", ("клетк", "митохондри", "ядро", "хлоропласт", "cell")),
        ("двс", ("двигател", "цилиндр", "поршен", "двс", "engine")),
        ("линза", ("линз", "преломлен", "оптик", "фокусное", "фокус линзы", "фокальн")),
        ("атом", ("атом", "электрон", "орбиталь", "протон", "ядро")),
    ]
    for name, keywords in entities:
        if any(kw in combined for kw in keywords):
            return name
    return ""


def record_visual_artifact(
    user_id: str,
    visual_type: str,
    title: str,
    topic: str,
    subject: str = "Физика",
    description: str = "",
    code: str = "",
    url: str = "",
    caption: str = "",
):
    """Records the latest visual artifact sent to the user."""
    session = get_user_session(user_id)
    entity = detect_visual_entity(f"{title} {topic} {description}")

    if not description:
        if entity == "поезд":
            description = (
                "Вагон поезда на железнодорожных путях с векторами кинематики (скорость, ускорение)"
            )
        elif entity:
            description = f"2D-иллюстрация объекта «{entity}» по теме «{topic}»"
        else:
            description = f"Научная иллюстрация по теме «{topic}»"

    artifact = VisualArtifact(
        visual_type=visual_type,
        entity=entity,
        title=title,
        topic=topic,
        subject=subject,
        description=description,
        code=code,
        url=url,
        caption=caption,
        timestamp=time.time(),
    )
    session.active_visual = artifact
    _save_user_session(session)
    _log.info(
        "Recorded visual artifact for user %s: entity=%s, type=%s, topic=%s",
        user_id,
        entity,
        visual_type,
        topic,
    )


def record_document_artifact(
    user_id: str,
    doc_id: str,
    title: str,
    topic: str,
    subject: str = "Общее",
    summary: str = "",
    format: str = "pdf",
):
    """Records the latest study note document created for the user."""
    session = get_user_session(user_id)
    artifact = DocumentArtifact(
        doc_id=doc_id,
        title=title,
        topic=topic,
        subject=subject,
        summary=summary,
        format=format,
        timestamp=time.time(),
    )
    session.active_document = artifact
    _save_user_session(session)
    _log.info("Recorded document artifact for user %s: doc_id=%s, title=%s", user_id, doc_id, title)


def record_audio_artifact(user_id: str, doc_id: str, title: str, topic: str):
    """Records the latest audio lesson created for the user."""
    session = get_user_session(user_id)
    artifact = AudioArtifact(
        doc_id=doc_id,
        title=title,
        topic=topic,
        timestamp=time.time(),
    )
    session.active_audio = artifact
    _save_user_session(session)


def record_conversation_turn(user_id: str, role: str, text: str) -> None:
    """Appends a turn to recent_turns (capped to last 6) and persists to SQL."""
    session = get_user_session(user_id)
    session.recent_turns.append(
        {"role": str(role), "text": str(text)[:1000], "timestamp": str(time.time())}
    )
    session.recent_turns = session.recent_turns[-6:]
    _save_user_session(session)


def get_active_visual(user_id: str) -> VisualArtifact | None:
    """Returns the most recent active visual artifact for this user."""
    return get_user_session(user_id).active_visual


def get_active_document(user_id: str) -> DocumentArtifact | None:
    """Returns the most recent active study note document for this user."""
    return get_user_session(user_id).active_document


def get_socratic_state(user_id: str) -> SocraticState:
    """Returns the current socratic tutoring state for user."""
    return get_user_session(user_id).socratic_state


def set_socratic_state(user_id: str, state: SocraticState) -> None:
    """Updates the socratic tutoring state for user and persists to SQL."""
    session = get_user_session(user_id)
    session.socratic_state = state
    _save_user_session(session)


def reset_socratic_state(user_id: str) -> None:
    """Resets the socratic tutoring state to inactive and persists to SQL."""
    session = get_user_session(user_id)
    session.socratic_state = SocraticState()
    _save_user_session(session)


def get_session_summary_for_llm(user_id: str) -> str:
    """Builds a comprehensive markdown summary of active artifacts for LLM prompt context."""
    session = get_user_session(user_id)
    parts = []

    if session.active_visual:
        v = session.active_visual
        desc = v.description or v.title
        parts.append(
            f"- Активное изображение/схема: «{v.title}» ({desc}), сущность: «{v.entity or 'схема'}», тема: «{v.topic}»."
        )

    if session.active_document:
        d = session.active_document
        parts.append(f"- Активный конспект ({d.format.upper()}): «{d.title}», тема: «{d.topic}».")

    if session.active_audio:
        a = session.active_audio
        parts.append(f"- Активный аудио-урок: «{a.title}», тема: «{a.topic}».")

    if session.socratic_state and session.socratic_state.is_active:
        soc = session.socratic_state
        step_names = {
            1: "Шаг 1: Дано и базовые законы",
            2: "Шаг 2: Проверка рассуждения и формулы",
            3: "Шаг 3: Закрепление и итоговый расчёт",
            4: "Завершено",
        }
        step_title = step_names.get(soc.step, f"Шаг {soc.step}")
        parts.append(
            f"- Активный сократический диалог [{step_title}]: Задача: «{soc.problem_text}», "
            f"тема: «{soc.topic or soc.subject}». Последний вопрос: «{soc.last_question}»."
        )

    if not parts:
        return ""

    socratic_guidance = ""
    if session.socratic_state and session.socratic_state.is_active:
        socratic_guidance = (
            "\nРЕЖИМ СОКРАТИЧЕСКОГО ТЬЮТОРА (Socratic Tutoring):\n"
            "Сейчас ведётся пошаговое обучение по задаче. "
            "НЕ вываливай готовый ответ целиком! Проверяй рассуждения ученика на текущем шаге. "
            "Если ученик ошибся — дай мягкую подсказку с физическим смыслом (знак проекции ускорения a < 0 при торможении, перевод единиц в СИ). "
            "Исключение: если ученик прямо просит «дай готовый ответ» / «реши сам», уважай его выбор и дай полное оформленное решение.\n"
        )

    return (
        "АКТИВНЫЕ МАТЕРИАЛЫ В ТЕКУЩЕМ ЧАТЕ (ПОЛЬЗОВАТЕЛЬ ИХ ВИДИТ СЕЙЧАС):\n"
        + "\n".join(parts)
        + "\nВАЖНО: Если пользователь ссылается на «это фото», «эту картинку», «этот конспект», «перекрась», «добавь», «сделай красным» — он имеет в виду именно эти материалы!\n"
        + socratic_guidance
    )


def resolve_contextual_query(user_query: str, user_id: str) -> dict[str, Any]:
    """Resolves conversational references and demonstrative pronouns using active artifacts.

    Returns dict with:
      - is_modification: bool
      - resolved_topic: str
      - base_entity: str
      - visual_description: str
      - previous_code: str
      - active_visual: VisualArtifact | None
    """
    session = get_user_session(user_id)
    low_q = user_query.lower()

    # Demonstratives and relative modification triggers
    relative_triggers = (
        "на этом фото",
        "на этой картинке",
        "на схеме",
        "на рисунке",
        "на чертеже",
        "этот поезд",
        "этого поезда",
        "этой машины",
        "этого",
        "этому",
        "этом",
        "его",
        "ее",
        "её",
        "к нему",
        "к ней",
        "сделай красным",
        "сделай синим",
        "сделай зеленым",
        "перекрась",
        "добавь",
        "убери",
        "дорисуй",
        "поменяй",
        "измени",
        "а если поезд",
        "а если он",
        "тормозит",
    )

    is_modification = any(trigger in low_q for trigger in relative_triggers)
    active_v = session.active_visual

    base_entity = detect_visual_entity(user_query)
    if not base_entity and active_v:
        base_entity = active_v.entity

    previous_code = ""
    visual_description = ""
    resolved_topic = ""

    if active_v:
        previous_code = active_v.code
        visual_description = active_v.description or active_v.title

        # Only inherit active visual topic if user is modifying or explicitly referencing previous entity
        if is_modification or (base_entity and base_entity == active_v.entity):
            resolved_topic = active_v.topic
            if base_entity and base_entity not in resolved_topic.lower():
                resolved_topic = f"{resolved_topic} ({base_entity})"

    if not resolved_topic:
        resolved_topic = user_query

    return {
        "is_modification": is_modification,
        "resolved_topic": resolved_topic,
        "base_entity": base_entity,
        "visual_description": visual_description,
        "previous_code": previous_code,
        "active_visual": active_v,
    }
