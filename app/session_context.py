"""app/session_context.py - High-fidelity multimodal and artifact context window.

Tracks active session artifacts (visuals, study notes, audio) and resolves
conversational coreferences across multi-turn interactions (e.g. 'на этом фото',
'этого поезда', 'его', 'сделай красным').
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

_log = logging.getLogger("knowly.session_context")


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
class UserSessionContext:
    user_id: str
    active_visual: VisualArtifact | None = None
    active_document: DocumentArtifact | None = None
    active_audio: AudioArtifact | None = None
    recent_turns: list[dict[str, str]] = field(default_factory=list)


# In-memory session registry (fast per-process cache)
_SESSION_REGISTRY: dict[str, UserSessionContext] = {}


def get_user_session(user_id: str) -> UserSessionContext:
    """Retrieves or creates session context for the given user."""
    if not user_id:
        user_id = "default_user"
    if user_id not in _SESSION_REGISTRY:
        _SESSION_REGISTRY[user_id] = UserSessionContext(user_id=user_id)
    return _SESSION_REGISTRY[user_id]


def detect_visual_entity(text: str, title: str = "") -> str:
    """Detects focal physical/educational entity from text or title."""
    combined = f"{text} {title}".lower()
    entities = [
        ("поезд", ("поезд", "поезда", "поездом", "вагон", "локомотив", "сапсан", "tgv", "train")),
        ("автомобиль", ("автомобил", "машин", "автобус", "грузовик", "car")),
        ("маятник", ("маятник", "осциллятор", "pendulum")),
        ("наклонная плоскость", ("наклонн", "брусок", "горка")),
        ("ракета", ("ракет", "космос", "спутник", "rocket")),
        ("пружина", ("пружин", "колебани")),
        ("клетка", ("клетк", "митохондри", "ядро", "хлоропласт", "cell")),
        ("двс", ("двигател", "цилиндр", "поршен", "двс", "engine")),
        ("линза", ("линз", "преломлен", "оптик", "фокус")),
        ("атом", ("атом", "электрон", "орбиталь", "протон", "ядро")),
        ("график", ("график", "парабол", "прямая", "гипербол")),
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


def get_active_visual(user_id: str) -> VisualArtifact | None:
    """Returns the most recent active visual artifact for this user."""
    return get_user_session(user_id).active_visual


def get_active_document(user_id: str) -> DocumentArtifact | None:
    """Returns the most recent active study note document for this user."""
    return get_user_session(user_id).active_document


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

    if not parts:
        return ""

    return (
        "АКТИВНЫЕ МАТЕРИАЛЫ В ТЕКУЩЕМ ЧАТЕ (ПОЛЬЗОВАТЕЛЬ ИХ ВИДИТ СЕЙЧАС):\n"
        + "\n".join(parts)
        + "\nВАЖНО: Если пользователь ссылается на «это фото», «эту картинку», «этот конспект», «перекрась», «добавь», «сделай красным» — он имеет в виду именно эти материалы!\n"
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
        resolved_topic = active_v.topic

        # If user explicitly asks about entity from previous visual
        if is_modification or (base_entity and base_entity == active_v.entity):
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
