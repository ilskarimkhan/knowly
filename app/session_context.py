"""app/session_context.py - High-fidelity multimodal and artifact context window.

Tracks active session artifacts (visuals, study notes, audio) and resolves
conversational coreferences across multi-turn interactions (e.g. 'на этом фото',
'этого поезда', 'его', 'сделай красным').
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import os
import re
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, fields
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
class UploadedFileRef:
    filename: str
    path: str = ""
    doc_id: str = ""
    ext: str = ""
    preview_text: str = ""
    uploaded_at: float = field(default_factory=time.time)


@dataclass
class UserMemoryProfile:
    grade: int | None = None
    preferred_language: str = ""
    exam_track: str = ""
    current_focus_topic: str = ""
    weak_topics: list[str] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)
    updated_at: float = field(default_factory=time.time)


def _safe_dc_kwargs(cls: type, raw: dict[str, Any]) -> dict[str, Any]:
    allowed = {f.name for f in fields(cls)}
    return {k: v for k, v in raw.items() if k in allowed}


_UNSET = object()


@dataclass
class WorkingMemory:
    """Compact structured state tracking active conversational objects across turns."""

    active_task_id: str | None = None
    active_task_title: str | None = None
    active_proposal_id: str | None = None
    active_chat_id: str | None = None
    active_chat_title: str | None = None
    active_draft_id: str | None = None
    active_subject: str | None = None
    current_goal: str | None = None
    recent_entities: list[dict[str, str]] = field(default_factory=list)
    pending_clarification: dict[str, Any] | None = None
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "active_task_id": self.active_task_id,
            "active_task_title": self.active_task_title,
            "active_proposal_id": self.active_proposal_id,
            "active_chat_id": self.active_chat_id,
            "active_chat_title": self.active_chat_title,
            "active_draft_id": self.active_draft_id,
            "active_subject": self.active_subject,
            "current_goal": self.current_goal,
            "recent_entities": list(self.recent_entities)[-5:],
            "pending_clarification": dict(self.pending_clarification)
            if isinstance(self.pending_clarification, dict)
            else None,
            "updated_at": float(self.updated_at or 0.0),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> WorkingMemory:
        if not isinstance(raw, dict):
            return cls()
        entities: list[dict[str, str]] = []
        for item in (raw.get("recent_entities") or [])[-5:]:
            if isinstance(item, dict) and item.get("kind"):
                entities.append(
                    {
                        "kind": str(item.get("kind") or "")[:32],
                        "id": str(item.get("id") or "")[:120],
                        "title": str(item.get("title") or "")[:160],
                    }
                )
        pending = raw.get("pending_clarification")
        try:
            updated_at = float(raw.get("updated_at") or 0.0)
        except Exception:
            updated_at = 0.0
        return cls(
            active_task_id=str(raw["active_task_id"]) if raw.get("active_task_id") else None,
            active_task_title=str(raw["active_task_title"])
            if raw.get("active_task_title")
            else None,
            active_proposal_id=str(raw["active_proposal_id"])
            if raw.get("active_proposal_id")
            else None,
            active_chat_id=str(raw["active_chat_id"]) if raw.get("active_chat_id") else None,
            active_chat_title=str(raw["active_chat_title"])
            if raw.get("active_chat_title")
            else None,
            active_draft_id=str(raw["active_draft_id"]) if raw.get("active_draft_id") else None,
            active_subject=str(raw["active_subject"]) if raw.get("active_subject") else None,
            current_goal=str(raw["current_goal"]) if raw.get("current_goal") else None,
            recent_entities=entities[-5:],
            pending_clarification=dict(pending) if isinstance(pending, dict) else None,
            updated_at=updated_at,
        )


@dataclass
class UserSessionContext:
    user_id: str
    active_visual: VisualArtifact | None = None
    active_document: DocumentArtifact | None = None
    active_audio: AudioArtifact | None = None
    socratic_state: SocraticState = field(default_factory=SocraticState)
    recent_turns: list[dict[str, str]] = field(default_factory=list)
    uploaded_files: list[UploadedFileRef] = field(default_factory=list)
    recent_documents: list[dict[str, Any]] = field(default_factory=list)
    user_profile: UserMemoryProfile = field(default_factory=UserMemoryProfile)
    pending_clarification: dict[str, Any] | None = None
    last_artifact_id: str = ""
    last_artifact_ids_by_type: dict[str, str] = field(default_factory=dict)
    working_memory: WorkingMemory = field(default_factory=WorkingMemory)


# In-memory session registry (fast per-process cache)
_SESSION_REGISTRY: dict[str, UserSessionContext] = {}


def clear_session_cache() -> None:
    """Clears in-memory session cache so subsequent reads recover from SQL."""
    _SESSION_REGISTRY.clear()


def _serialize_session(session: UserSessionContext) -> str:
    session.recent_turns = list(session.recent_turns)[-16:]
    session.uploaded_files = list(session.uploaded_files)[-10:]
    if session.active_document:
        doc_dict = asdict(session.active_document)
        if not session.recent_documents or (
            session.recent_documents[-1].get("doc_id") != doc_dict.get("doc_id")
            and session.recent_documents[-1].get("title") != doc_dict.get("title")
        ):
            session.recent_documents.append(doc_dict)
    session.recent_documents = list(session.recent_documents)[-8:]
    payload = {
        "active_visual": asdict(session.active_visual) if session.active_visual else None,
        "active_document": asdict(session.active_document) if session.active_document else None,
        "active_audio": asdict(session.active_audio) if session.active_audio else None,
        "socratic_state": asdict(session.socratic_state)
        if session.socratic_state
        else asdict(SocraticState()),
        "recent_turns": session.recent_turns,
        "uploaded_files": [asdict(f) for f in session.uploaded_files],
        "recent_documents": session.recent_documents,
        "user_profile": asdict(session.user_profile)
        if session.user_profile
        else asdict(UserMemoryProfile()),
        "pending_clarification": session.pending_clarification,
        "last_artifact_id": str(session.last_artifact_id or ""),
        "last_artifact_ids_by_type": {
            str(k): str(v) for k, v in (session.last_artifact_ids_by_type or {}).items()
        },
        "working_memory": session.working_memory.to_dict()
        if session.working_memory
        else WorkingMemory().to_dict(),
    }
    return json.dumps(payload, ensure_ascii=False)


def _deserialize_session(user_id: str, raw_json: str) -> UserSessionContext:
    data = json.loads(raw_json)
    vis = data.get("active_visual")
    doc = data.get("active_document")
    aud = data.get("active_audio")
    soc = data.get("socratic_state")
    prof = data.get("user_profile")
    turns = [t for t in (data.get("recent_turns") or []) if isinstance(t, dict)][-16:]
    raw_uploads = data.get("uploaded_files") or []
    uploads = [
        UploadedFileRef(**_safe_dc_kwargs(UploadedFileRef, item))
        for item in raw_uploads
        if isinstance(item, dict) and item.get("filename")
    ][-10:]
    raw_recent_docs = data.get("recent_documents") or []
    recent_docs = [d for d in raw_recent_docs if isinstance(d, dict)][-8:]
    pending = data.get("pending_clarification")
    raw_by_type = data.get("last_artifact_ids_by_type")
    by_type = (
        {str(k): str(v) for k, v in raw_by_type.items() if k and v}
        if isinstance(raw_by_type, dict)
        else {}
    )
    wm = WorkingMemory.from_dict(data.get("working_memory"))
    if wm.pending_clarification is None and isinstance(pending, dict):
        wm.pending_clarification = dict(pending)
    return UserSessionContext(
        user_id=user_id,
        active_visual=VisualArtifact(**_safe_dc_kwargs(VisualArtifact, vis))
        if isinstance(vis, dict)
        else None,
        active_document=DocumentArtifact(**_safe_dc_kwargs(DocumentArtifact, doc))
        if isinstance(doc, dict)
        else None,
        active_audio=AudioArtifact(**_safe_dc_kwargs(AudioArtifact, aud))
        if isinstance(aud, dict)
        else None,
        socratic_state=SocraticState(**_safe_dc_kwargs(SocraticState, soc))
        if isinstance(soc, dict)
        else SocraticState(),
        recent_turns=turns,
        uploaded_files=uploads,
        recent_documents=recent_docs,
        user_profile=UserMemoryProfile(**_safe_dc_kwargs(UserMemoryProfile, prof))
        if isinstance(prof, dict)
        else UserMemoryProfile(),
        pending_clarification=pending if isinstance(pending, dict) else None,
        last_artifact_id=str(data.get("last_artifact_id") or ""),
        last_artifact_ids_by_type=by_type,
        working_memory=wm,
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


def _ensure_memory_table(conn: Any) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_memory_facts(
          id TEXT PRIMARY KEY,
          user_id TEXT NOT NULL,
          fact_key TEXT NOT NULL,
          fact_value TEXT NOT NULL,
          category TEXT NOT NULL DEFAULT 'profile',
          updated_at DOUBLE PRECISION NOT NULL,
          UNIQUE(user_id, fact_key)
        )
        """
    )


def save_user_memory_fact(
    user_id: str,
    fact_key: str,
    fact_value: str,
    category: str = "profile",
) -> None:
    """Persists a durable user memory fact to SQL and syncs in-memory session profile."""
    eff_user = user_id or "default_user"
    key = str(fact_key).strip()[:80]
    val = str(fact_value).strip()[:400]
    cat = str(category or "profile").strip()[:40]
    if not key or not val:
        return

    now = time.time()
    try:
        bound_conn = _active_session_db.get()
        if bound_conn is not None:
            _ensure_memory_table(bound_conn)
            bound_conn.execute(
                "INSERT INTO user_memory_facts (id, user_id, fact_key, fact_value, category, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(user_id, fact_key) DO UPDATE SET fact_value=excluded.fact_value, category=excluded.category, updated_at=excluded.updated_at",
                (uuid.uuid4().hex, eff_user, key, val, cat, now),
            )
        else:
            from app.db import db

            with db(write=True) as c:
                _ensure_memory_table(c)
                c.execute(
                    "INSERT INTO user_memory_facts (id, user_id, fact_key, fact_value, category, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(user_id, fact_key) DO UPDATE SET fact_value=excluded.fact_value, category=excluded.category, updated_at=excluded.updated_at",
                    (uuid.uuid4().hex, eff_user, key, val, cat, now),
                )
    except Exception as exc:
        _log.debug("Memory fact DB save skipped for %s (%s): %s", eff_user, key, exc)

    session = get_user_session(eff_user)
    prof = session.user_profile
    if key == "grade":
        try:
            prof.grade = int(re.sub(r"\D+", "", val))
        except Exception:
            pass
    elif key == "preferred_language":
        prof.preferred_language = val
    elif key == "exam_track":
        prof.exam_track = val
    elif key.startswith("weak_topic"):
        if val not in prof.weak_topics:
            prof.weak_topics.append(val)
            prof.weak_topics = prof.weak_topics[-10:]
    else:
        entry = f"{val}"
        if key == "user_name":
            entry = f"Имя пользователя: {val}"
        prof.facts = [f for f in prof.facts if f != entry]
        prof.facts.append(entry)
        prof.facts = prof.facts[-15:]
    prof.updated_at = now
    _save_user_session(session)


def list_user_memory_facts(user_id: str) -> list[dict[str, Any]]:
    """Lists durable user memory facts ordered from newest to oldest."""
    eff_user = user_id or "default_user"
    try:
        bound_conn = _active_session_db.get()
        if bound_conn is not None:
            rows = bound_conn.execute(
                "SELECT fact_key, fact_value, category, updated_at FROM user_memory_facts "
                "WHERE user_id=? ORDER BY updated_at DESC",
                (eff_user,),
            ).fetchall()
        else:
            from app.db import db

            with db(read_only=True) as c:
                rows = c.execute(
                    "SELECT fact_key, fact_value, category, updated_at FROM user_memory_facts "
                    "WHERE user_id=? ORDER BY updated_at DESC",
                    (eff_user,),
                ).fetchall()
        return [
            {
                "fact_key": str(r["fact_key"]),
                "fact_value": str(r["fact_value"]),
                "category": str(r["category"]),
                "updated_at": float(r["updated_at"]),
            }
            for r in rows
        ]
    except Exception as exc:
        _log.debug("Memory fact DB list skipped for %s: %s", eff_user, exc)
        session = get_user_session(eff_user)
        prof = session.user_profile
        fallback: list[dict[str, Any]] = []
        if prof.grade:
            fallback.append(
                {"fact_key": "grade", "fact_value": f"{prof.grade} класс", "category": "profile"}
            )
        if prof.exam_track:
            fallback.append(
                {"fact_key": "exam_track", "fact_value": prof.exam_track, "category": "profile"}
            )
        if prof.preferred_language:
            fallback.append(
                {
                    "fact_key": "preferred_language",
                    "fact_value": prof.preferred_language,
                    "category": "profile",
                }
            )
        for wt in prof.weak_topics:
            fallback.append({"fact_key": "weak_topic", "fact_value": wt, "category": "weak_topic"})
        for fct in prof.facts:
            fallback.append({"fact_key": "fact", "fact_value": fct, "category": "explicit"})
        return fallback


def clear_user_memory_facts(user_id: str) -> int:
    """Deletes all persisted memory facts for a user and resets UserMemoryProfile."""
    eff_user = user_id or "default_user"
    deleted = 0
    try:
        bound_conn = _active_session_db.get()
        if bound_conn is not None:
            _ensure_memory_table(bound_conn)
            cur = bound_conn.execute("DELETE FROM user_memory_facts WHERE user_id=?", (eff_user,))
            deleted = int(getattr(cur, "rowcount", 0) or 0)
        else:
            from app.db import db

            with db(write=True) as c:
                _ensure_memory_table(c)
                cur = c.execute("DELETE FROM user_memory_facts WHERE user_id=?", (eff_user,))
                deleted = int(getattr(cur, "rowcount", 0) or 0)
    except Exception as exc:
        _log.debug("Memory fact DB clear skipped for %s: %s", eff_user, exc)

    session = get_user_session(eff_user)
    session.user_profile = UserMemoryProfile()
    _save_user_session(session)
    return deleted


def clear_conversation_context(user_id: str, *, clear_facts: bool = False) -> None:
    """Resets volatile dialog context (turns, pending clarifications, active session artifacts)."""
    eff_user = user_id or "default_user"
    session = get_user_session(eff_user)
    session.recent_turns = []
    session.active_visual = None
    session.active_document = None
    session.active_audio = None
    session.socratic_state = SocraticState()
    session.uploaded_files = []
    session.recent_documents = []
    session.pending_clarification = None
    session.working_memory = WorkingMemory()
    session.user_profile.current_focus_topic = ""
    session.user_profile.updated_at = time.time()
    _save_user_session(session)
    if clear_facts:
        clear_user_memory_facts(eff_user)


def record_uploaded_file(
    user_id: str,
    *,
    filename: str,
    path: str = "",
    doc_id: str = "",
    ext: str = "",
    preview_text: str = "",
) -> UploadedFileRef:
    """Records a user-uploaded document or image into session memory and persists to SQL."""
    eff_user = user_id or "default_user"
    session = get_user_session(eff_user)
    clean_name = str(filename or "uploaded_file").strip()[:160]
    clean_ext = str(ext or os.path.splitext(clean_name)[1].lstrip(".")).lower()[:16]
    clean_preview = re.sub(r"\s+", " ", str(preview_text or "")).strip()[:1600]
    ref = UploadedFileRef(
        filename=clean_name,
        path=str(path or "").strip()[:500],
        doc_id=str(doc_id or "").strip()[:120],
        ext=clean_ext,
        preview_text=clean_preview,
        uploaded_at=time.time(),
    )
    session.uploaded_files = [
        item
        for item in session.uploaded_files
        if not (
            (ref.doc_id and item.doc_id == ref.doc_id)
            or (item.filename == ref.filename and item.path == ref.path)
        )
    ]
    session.uploaded_files.append(ref)
    session.uploaded_files = session.uploaded_files[-10:]
    _save_user_session(session)
    return ref


def get_recent_uploaded_files(user_id: str, max_age_sec: float = 7200.0) -> list[UploadedFileRef]:
    """Returns recently uploaded files for user within max_age_sec (newest last)."""
    session = get_user_session(user_id or "default_user")
    now = time.time()
    return [
        f
        for f in session.uploaded_files
        if max_age_sec <= 0 or (now - float(f.uploaded_at or 0.0)) <= max_age_sec
    ]


def set_pending_clarification(user_id: str, payload: dict[str, Any] | None) -> None:
    """Stores or clears a pending single-turn clarification request."""
    session = get_user_session(user_id or "default_user")
    if session.working_memory is None:
        session.working_memory = WorkingMemory()
    if payload is None:
        session.pending_clarification = None
        session.working_memory.pending_clarification = None
    else:
        stamped = dict(payload)
        stamped.setdefault("created_at", time.time())
        session.pending_clarification = stamped
        session.working_memory.pending_clarification = dict(stamped)
    session.working_memory.updated_at = time.time()
    _save_user_session(session)


def get_pending_clarification(user_id: str, max_age_sec: float = 900.0) -> dict[str, Any] | None:
    """Returns active pending clarification if not expired."""
    session = get_user_session(user_id or "default_user")
    if session.working_memory is None:
        session.working_memory = WorkingMemory()
    pending = session.pending_clarification or session.working_memory.pending_clarification
    if not isinstance(pending, dict):
        return None
    created = float(pending.get("created_at") or 0.0)
    if max_age_sec > 0 and created and (time.time() - created) > max_age_sec:
        session.pending_clarification = None
        session.working_memory.pending_clarification = None
        _save_user_session(session)
        return None
    return pending


def consume_pending_clarification(
    user_id: str, max_age_sec: float = 900.0
) -> dict[str, Any] | None:
    """Reads and clears any active pending clarification."""
    pending = get_pending_clarification(user_id, max_age_sec=max_age_sec)
    if pending is not None:
        set_pending_clarification(user_id, None)
    return pending


def get_working_memory(user_id: str) -> WorkingMemory:
    """Returns the user's structured WorkingMemory, initializing if needed."""
    session = get_user_session(user_id or "default_user")
    if session.working_memory is None:
        session.working_memory = WorkingMemory()
    if session.working_memory.pending_clarification is None and isinstance(
        session.pending_clarification, dict
    ):
        session.working_memory.pending_clarification = dict(session.pending_clarification)
    return session.working_memory


def _push_recent_entity(wm: WorkingMemory, kind: str, entity_id: str, title: str = "") -> None:
    clean_id = str(entity_id or "").strip()[:120]
    clean_title = str(title or "").strip()[:160]
    if not clean_id and not clean_title:
        return
    entry = {"kind": str(kind)[:32], "id": clean_id, "title": clean_title}
    wm.recent_entities = [
        e
        for e in wm.recent_entities
        if not (e.get("kind") == entry["kind"] and e.get("id") == entry["id"])
    ]
    wm.recent_entities.append(entry)
    wm.recent_entities = wm.recent_entities[-5:]


def update_working_memory(
    user_id: str,
    *,
    active_task_id: Any = _UNSET,
    active_task_title: Any = _UNSET,
    active_proposal_id: Any = _UNSET,
    active_chat_id: Any = _UNSET,
    active_chat_title: Any = _UNSET,
    active_draft_id: Any = _UNSET,
    active_subject: Any = _UNSET,
    current_goal: Any = _UNSET,
    pending_clarification: Any = _UNSET,
    record_entity: tuple[str, str, str] | None = None,
) -> WorkingMemory:
    """Updates fields in WorkingMemory, maintains the 5-item ring buffer, and persists."""
    eff_user = user_id or "default_user"
    session = get_user_session(eff_user)
    if session.working_memory is None:
        session.working_memory = WorkingMemory()
    wm = session.working_memory

    scalar_updates: list[tuple[str, Any]] = [
        ("active_task_id", active_task_id),
        ("active_task_title", active_task_title),
        ("active_proposal_id", active_proposal_id),
        ("active_chat_id", active_chat_id),
        ("active_chat_title", active_chat_title),
        ("active_draft_id", active_draft_id),
        ("active_subject", active_subject),
        ("current_goal", current_goal),
    ]
    for field_name, value in scalar_updates:
        if value is not _UNSET:
            setattr(wm, field_name, str(value).strip()[:160] if value else None)

    if pending_clarification is not _UNSET:
        if pending_clarification is None:
            wm.pending_clarification = None
            session.pending_clarification = None
        else:
            stamped = dict(pending_clarification)
            stamped.setdefault("created_at", time.time())
            wm.pending_clarification = stamped
            session.pending_clarification = dict(stamped)

    if record_entity is not None:
        kind, ent_id, ent_title = record_entity
        _push_recent_entity(wm, kind, ent_id, ent_title)
    else:
        if active_task_id is not _UNSET and wm.active_task_id:
            _push_recent_entity(wm, "task", wm.active_task_id, wm.active_task_title or "")
        if active_proposal_id is not _UNSET and wm.active_proposal_id:
            _push_recent_entity(wm, "proposal", wm.active_proposal_id, wm.active_task_title or "")
        if active_chat_id is not _UNSET and wm.active_chat_id:
            _push_recent_entity(wm, "chat", wm.active_chat_id, wm.active_chat_title or "")
        if active_draft_id is not _UNSET and wm.active_draft_id:
            _push_recent_entity(wm, "draft", wm.active_draft_id, wm.active_chat_title or "")
        if active_subject is not _UNSET and wm.active_subject:
            _push_recent_entity(wm, "subject", wm.active_subject, wm.active_subject)

    wm.updated_at = time.time()
    _save_user_session(session)
    return wm


def clear_working_memory(user_id: str) -> None:
    """Clears WorkingMemory for the user while keeping user profile facts intact."""
    session = get_user_session(user_id or "default_user")
    session.working_memory = WorkingMemory()
    session.pending_clarification = None
    _save_user_session(session)


def _xml_escape(val: str) -> str:
    return (
        str(val or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def format_working_memory_block(wm: WorkingMemory | None) -> str:
    """Formats WorkingMemory into a compact XML block for LLM prompts."""
    if wm is None:
        return ""
    lines: list[str] = []
    if wm.active_task_id or wm.active_task_title:
        title_part = f" ({_xml_escape(wm.active_task_title or '')})" if wm.active_task_title else ""
        lines.append(
            f'  <active_task id="{_xml_escape(wm.active_task_id or "")}">{title_part.strip()}</active_task>'
        )
    if wm.active_proposal_id:
        lines.append(f'  <active_proposal id="{_xml_escape(wm.active_proposal_id)}"/>')
    if wm.active_chat_id or wm.active_chat_title:
        title_part = _xml_escape(wm.active_chat_title or "")
        lines.append(
            f'  <active_chat id="{_xml_escape(wm.active_chat_id or "")}">{title_part}</active_chat>'
        )
    if wm.active_draft_id:
        lines.append(f'  <active_draft id="{_xml_escape(wm.active_draft_id)}"/>')
    if wm.active_subject:
        lines.append(f"  <active_subject>{_xml_escape(wm.active_subject)}</active_subject>")
    if wm.current_goal:
        lines.append(f"  <current_goal>{_xml_escape(wm.current_goal)}</current_goal>")
    if wm.pending_clarification and isinstance(wm.pending_clarification, dict):
        slot = _xml_escape(
            str(wm.pending_clarification.get("slot") or wm.pending_clarification.get("kind") or "")
        )
        if slot:
            lines.append(f'  <pending_clarification slot="{slot}"/>')
    if wm.recent_entities:
        ents = ", ".join(
            f"{_xml_escape(e.get('kind', ''))}:{_xml_escape(e.get('title') or e.get('id') or '')}"
            for e in wm.recent_entities[-5:]
        )
        if ents:
            lines.append(f"  <recent_entities>{ents}</recent_entities>")
    if not lines:
        return ""
    return "<working_memory>\n" + "\n".join(lines) + "\n</working_memory>"


_TASK_PRONOUN_RE = re.compile(
    r"(?<![a-zа-яёәіңғүұқөһ])("
    r"её|ее|его|их|ней|нему|него|"
    r"эту\s+(?:задачу|лабу|работу|домашку|тему)|"
    r"это\s+(?:задание|дз|предложение)|"
    r"ту\s+задачу|"
    r"оны|осы\s+тапсырманы|осыны|бұны|"
    r"it|that|this\s+task|that\s+task|that\s+assignment|that\s+proposal"
    r")(?![a-zа-яёәіңғүұқөһ])",
    re.IGNORECASE,
)

_CHAT_PRONOUN_RE = re.compile(
    r"(?<![a-zа-яёәіңғүұқөһ])("
    r"туда|там|в\s+этот\s+чат|в\s+тот\s+чат|"
    r"онда|сол\s+чатқа|осы\s+чатқа|чатқа|"
    r"there|that\s+chat|this\s+chat"
    r")(?![a-zа-яёәіңғүұқөһ])",
    re.IGNORECASE,
)

_DRAFT_PRONOUN_RE = re.compile(
    r"(?<![a-zа-яёәіңғүұқөһ])("
    r"черновик|этот\s+ответ|отправь|отправляй|исправь|поменяй|подправь|не\s+отправляй|"
    r"жібер|жібере\s+бер|жіберме|жауапты|түзет|"
    r"the\s+draft|draft|send\s+it|edit\s+it|change\s+it|don't\s+send"
    r")(?![a-zа-яёәіңғүұқөһ])",
    re.IGNORECASE,
)

_SUBJECT_PRONOUN_RE = re.compile(
    r"(?<![a-zа-яёәіңғүұқөһ])("
    r"по\s+этому\s+предмету|по\s+нему|по\s+ней|"
    r"осы\s+пән\s+бойынша|ол\s+пәннен|осы\s+пәннен|"
    r"for\s+this\s+subject|this\s+subject|that\s+subject|that\s+course"
    r")(?![a-zа-яёәіңғүұқөһ])",
    re.IGNORECASE,
)


def resolve_context_references(text: str, wm: WorkingMemory | None) -> dict[str, Any]:
    """Deterministically resolves RU/KK/EN pronouns and demonstratives against WorkingMemory."""
    res: dict[str, Any] = {
        "task_id": None,
        "task_title": None,
        "proposal_id": None,
        "chat_id": None,
        "chat_title": None,
        "draft_id": None,
        "subject": None,
        "resolved_from_memory": False,
        "matched_refs": [],
    }
    if wm is None or not str(text or "").strip():
        return res
    raw = str(text)

    if _TASK_PRONOUN_RE.search(raw):
        if wm.active_task_id:
            res["task_id"] = wm.active_task_id
            res["task_title"] = wm.active_task_title
            res["resolved_from_memory"] = True
            res["matched_refs"].append("task")
        if wm.active_proposal_id:
            res["proposal_id"] = wm.active_proposal_id
            res["resolved_from_memory"] = True
            res["matched_refs"].append("proposal")

    if _CHAT_PRONOUN_RE.search(raw) and wm.active_chat_id:
        res["chat_id"] = wm.active_chat_id
        res["chat_title"] = wm.active_chat_title
        res["resolved_from_memory"] = True
        res["matched_refs"].append("chat")

    if _DRAFT_PRONOUN_RE.search(raw):
        if wm.active_draft_id:
            res["draft_id"] = wm.active_draft_id
            res["resolved_from_memory"] = True
            res["matched_refs"].append("draft")
        if wm.active_chat_id and not res["chat_id"]:
            res["chat_id"] = wm.active_chat_id
            res["chat_title"] = wm.active_chat_title
            res["resolved_from_memory"] = True

    if _SUBJECT_PRONOUN_RE.search(raw) and wm.active_subject:
        res["subject"] = wm.active_subject
        res["resolved_from_memory"] = True
        res["matched_refs"].append("subject")

    return res


def extract_and_update_user_memory(user_id: str, text: str) -> list[str]:
    """Extracts explicit and personal learning facts from user message and persists them."""
    clean = str(text or "").strip()
    if not clean or len(clean) < 4:
        return []
    eff_user = user_id or "default_user"
    saved: list[str] = []

    # 1. Explicit self-reported grade ("я в 10 классе", "учусь в 9 классе", "мой класс 11")
    m_grade = re.search(
        r"(?:я\s+(?:ученик|ученица|учусь|в|из|переш[её]л\s+в|перешла\s+в)|мой\s+класс(?:\s*[-–—:])?)\s*(1[01]|[5-9])(?:\s*[-–—]?\s*(?:й|ом|м))?\s*класс[а-я]*\b",
        clean,
        re.IGNORECASE,
    )
    if m_grade:
        grade_num = m_grade.group(1)
        save_user_memory_fact(eff_user, "grade", grade_num, category="profile")
        saved.append(f"Класс: {grade_num}")

    # 2. Exam track ("готовлюсь к ЕНТ", "сдаю ЕГЭ", "подготовка к IELTS")
    m_exam = re.search(
        r"(?:готовлюсь|сдаю|подготовка)\s+к\s+(ент|егэ|огэ|соч|сор|ielts|sat|ни[ш]|ктл)\b",
        clean,
        re.IGNORECASE,
    )
    if m_exam:
        exam = m_exam.group(1).upper()
        save_user_memory_fact(eff_user, "exam_track", exam, category="profile")
        saved.append(f"Экзамен/формат: {exam}")

    # 3. Preferred language ("отвечай на казахском", "пиши на английском", "язык: русский")
    m_lang = re.search(
        r"(?:отвечай|пиши|объясняй|делай\s+(?:материалы|конспекты)|язык(?:\s+обучения)?)\s*(?::|на)?\s*(русск[а-я]*|казахск[а-я]*|қазақша|английск[а-я]*|english)\b",
        clean,
        re.IGNORECASE,
    )
    if m_lang:
        raw_lang = m_lang.group(1).lower()
        norm_lang = (
            "kz"
            if ("каз" in raw_lang or "қаз" in raw_lang)
            else "en"
            if ("англ" in raw_lang or "english" in raw_lang)
            else "ru"
        )
        save_user_memory_fact(eff_user, "preferred_language", norm_lang, category="profile")
        saved.append(f"Язык: {norm_lang}")

    # 4. Name ("меня зовут Ильяс")
    m_name = re.search(
        r"\bменя\s+зовут\s+([А-ЯЁA-Z][а-яёa-z-]{1,30})\b",
        clean,
    )
    if m_name:
        name = m_name.group(1).strip()
        save_user_memory_fact(eff_user, "user_name", name, category="profile")
        saved.append(f"Имя: {name}")

    # 5. Weak topics ("плохо понимаю интегралы", "слабо знаю органическую химию")
    m_weak = re.search(
        r"\b(?:плохо|слабо|не)\s+(?:знаю|понимаю|разбираюсь\s+в)\s+([^.!?\n]{3,80})",
        clean,
        re.IGNORECASE,
    )
    if m_weak and not clean.strip().endswith("?"):
        weak_topic = m_weak.group(1).strip(" :.,;!?")
        if len(weak_topic) >= 3:
            w_key = "weak_topic:" + hashlib.sha1(weak_topic.lower().encode("utf-8")).hexdigest()[:8]
            save_user_memory_fact(eff_user, w_key, weak_topic, category="weak_topic")
            saved.append(f"Сложная тема: {weak_topic}")

    # 6. Explicit directive ("запомни, что ...", "учти, что ...", "помни, что ...")
    m_explicit = re.match(
        r"^(?:пожалуйста\s+)?(?:запомни|учти|помни|сохрани(?:\s+в\s+памяти)?)\s*(?:,\s*)?(?:что\s+)?(.{4,300})$",
        clean,
        re.IGNORECASE,
    )
    if m_explicit:
        fact_body = m_explicit.group(1).strip(" .,:;")
        # Also parse grade/exam inside explicit directive if not yet captured
        if not m_grade:
            mg2 = re.search(
                r"\b(1[01]|[5-9])\s*(?:[-–—]?\s*(?:й|ом|м))?\s*класс[а-я]*\b",
                fact_body,
                re.IGNORECASE,
            )
            if mg2:
                save_user_memory_fact(eff_user, "grade", mg2.group(1), category="profile")
                saved.append(f"Класс: {mg2.group(1)}")
        if not m_exam:
            me2 = re.search(r"\b(ент|егэ|огэ|соч|сор|ielts|sat)\b", fact_body, re.IGNORECASE)
            if me2:
                ex = me2.group(1).upper()
                save_user_memory_fact(eff_user, "exam_track", ex, category="profile")
                saved.append(f"Экзамен/формат: {ex}")
        f_key = "explicit:" + hashlib.sha1(fact_body.lower().encode("utf-8")).hexdigest()[:10]
        save_user_memory_fact(eff_user, f_key, fact_body, category="explicit")
        if fact_body not in saved:
            saved.append(fact_body)

    return saved


def format_user_memory_summary(user_id: str) -> str:
    """Formats a clear user-facing summary of remembered profile & active session memory."""
    eff_user = user_id or "default_user"
    session = get_user_session(eff_user)
    facts = list_user_memory_facts(eff_user)
    lines: list[str] = ["🧠 **Что я помню о тебе и текущей сессии:**"]
    prof = session.user_profile
    if prof.grade:
        lines.append(f"• Класс/курс: `{prof.grade} класс`")
    if prof.exam_track:
        lines.append(f"• Цель / экзамен: `{prof.exam_track}`")
    if prof.preferred_language:
        lines.append(f"• Язык материалов: `{prof.preferred_language}`")
    if prof.current_focus_topic:
        lines.append(f"• Текущая фокус-тема: «{prof.current_focus_topic}»")
    if prof.weak_topics:
        lines.append(f"• Сложные темы: {', '.join(prof.weak_topics[-5:])}")

    explicit_items = [
        f["fact_value"]
        for f in facts
        if f.get("fact_key") not in ("grade", "exam_track", "preferred_language")
        and not str(f.get("fact_key", "")).startswith("weak_topic")
    ]
    for item in explicit_items[:8]:
        lines.append(f"• Запомнено: {item}")

    if session.uploaded_files:
        fnames = ", ".join(f"«{f.filename}»" for f in session.uploaded_files[-3:])
        lines.append(f"• Загруженные файлы: {fnames}")
    if session.active_document:
        lines.append(f"• Последний конспект: «{session.active_document.title}»")
    lines.append(f"• Ходов в памяти диалога: {len(session.recent_turns)} / 16")

    if len(lines) == 2 and not (
        prof.grade
        or prof.exam_track
        or prof.preferred_language
        or explicit_items
        or session.uploaded_files
    ):
        lines.append(
            "• Пока сохранённых фактов о профиле нет. Напиши, например: «Запомни, что я в 10 классе и готовлюсь к ЕНТ»."
        )
    lines.append(
        "\nЧтобы сбросить диалог, напиши «новая тема» или «очисти контекст» (добавь «полностью», чтобы удалить и сохранённые факты)."
    )
    return "\n".join(lines)


def record_conversation_turn(
    user_id: str,
    role: str,
    text: str,
    *,
    topic: str = "",
    action_type: str = "",
) -> None:
    """Appends a turn to recent_turns (capped to last 16) and persists to SQL."""
    text_clean = str(text or "").strip()[:1200]
    if not text_clean:
        return
    eff_user = user_id or "default_user"
    session = get_user_session(eff_user)
    now = time.time()
    role_clean = str(role or "user").strip().lower()
    if session.recent_turns:
        last = session.recent_turns[-1]
        try:
            last_ts = float(last.get("timestamp") or 0.0)
        except Exception:
            last_ts = 0.0
        if (
            last.get("role") == role_clean
            and str(last.get("text") or "") == text_clean
            and (now - last_ts) < 10.0
        ):
            return

    entry: dict[str, str] = {
        "role": role_clean,
        "text": text_clean,
        "timestamp": str(now),
    }
    if topic:
        entry["topic"] = str(topic).strip()[:120]
    if action_type:
        entry["action_type"] = str(action_type).strip()[:40]
    session.recent_turns.append(entry)
    session.recent_turns = session.recent_turns[-16:]

    clean_topic = str(topic or "").strip()
    if clean_topic and clean_topic.lower() not in ("чат", "chat", "общее", "учебная тема"):
        session.user_profile.current_focus_topic = clean_topic[:120]
        session.user_profile.updated_at = now
    _save_user_session(session)


def get_conversation_messages_for_llm(user_id: str, limit: int = 8) -> list[dict[str, str]]:
    """Returns recent dialog turns formatted as OpenAI-style user/assistant messages."""
    session = get_user_session(user_id or "default_user")
    out: list[dict[str, str]] = []
    for t in session.recent_turns[-max(1, limit) :]:
        txt = str(t.get("text") or "").strip()
        if not txt:
            continue
        raw_role = str(t.get("role") or "user").strip().lower()
        llm_role = "assistant" if raw_role in ("assistant", "bot", "model") else "user"
        out.append({"role": llm_role, "content": txt[:900]})
    return out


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


_ARTIFACT_STOP_TOKENS = {
    "сделай",
    "создай",
    "составь",
    "подготовь",
    "напиши",
    "сгенерируй",
    "оформи",
    "сформируй",
    "дай",
    "хочу",
    "нужен",
    "нужна",
    "нужно",
    "можно",
    "пожалуйста",
    "мне",
    "нам",
    "себе",
    "для",
    "меня",
    "быстрый",
    "быстро",
    "краткий",
    "кратко",
    "хороший",
    "подробный",
    "новый",
    "конспект",
    "конспекта",
    "конспекты",
    "суперконспект",
    "презентация",
    "презентацию",
    "презентации",
    "слайд",
    "слайды",
    "слайдов",
    "учебник",
    "пособие",
    "пособия",
    "материал",
    "материалы",
    "материалу",
    "шпаргалка",
    "шпаргалку",
    "памятка",
    "памятку",
    "таблица",
    "таблицу",
    "чеклист",
    "чек-лист",
    "документ",
    "документа",
    "документу",
    "файл",
    "файла",
    "файлу",
    "файлом",
    "текст",
    "тексту",
    "pdf",
    "пдф",
    "pptx",
    "docx",
    "xlsx",
    "html",
    "аудио",
    "mp3",
    "мп3",
    "по",
    "про",
    "о",
    "об",
    "из",
    "на",
    "к",
    "в",
    "от",
    "тема",
    "теме",
    "тему",
    "формат",
    "формате",
    "вид",
    "виде",
    "стиль",
    "стиле",
    "учебная",
    "это",
    "этой",
    "этот",
    "эта",
    "эту",
    "этому",
    "этом",
    "нем",
    "нём",
    "ней",
    "нему",
    "него",
    "нее",
    "неё",
    "ее",
    "её",
    "его",
    "данной",
    "данному",
    "данный",
    "прошлой",
    "прошлому",
    "прошлый",
    "предыдущей",
    "предыдущему",
    "последней",
    "последнему",
    "последний",
    "загруженной",
    "загруженному",
    "загруженный",
    "загруженного",
    "фото",
    "картинке",
    "картинка",
    "схеме",
    "уроку",
    "вопросу",
    "запросу",
}


def is_placeholder_topic(candidate: str) -> bool:
    """Returns True when a topic string contains no concrete subject matter."""
    raw = str(candidate or "").strip().lower()
    if not raw or raw in ("учебная тема", "общее", "general", "none", "null"):
        return True
    tokens = [
        t for t in re.findall(r"[a-zа-яёәіңғүұқөһ0-9-]+", raw) if t not in _ARTIFACT_STOP_TOKENS
    ]
    meaningful = " ".join(tokens).strip()
    return len(meaningful) < 2


def _extract_topic_candidate_from_turn(text: str) -> str:
    """Extracts a concise topic phrase from a prior conversational turn."""
    clean = re.sub(r"\s+", " ", str(text or "")).strip(" ?!.:;,\"'»«-")
    if not clean or len(clean) < 3:
        return ""
    low = clean.lower()
    if any(
        kw in low
        for kw in (
            "что ты помнишь",
            "запомни",
            "учти",
            "очисти контекст",
            "новая тема",
            "привет",
            "здравствуй",
            "спасибо",
            "ок",
            "ладно",
            "понятно",
            "давай",
            "продолжай",
        )
    ):
        return ""
    stripped = re.sub(
        r"^(?:расскажи(?:\s+подробн[ое]+)?|объясни(?:\s+простыми\s+словами)?|что\s+такое|что\s+означает|кто\s+такой|помоги\s+(?:понять|разобраться\s+с|решить)|разбери|раскрой|опиши|подскажи)\s+(?:мне\s+)?(?:про\s+|о\s+|об\s+)?",
        "",
        clean,
        flags=re.IGNORECASE,
    ).strip(" ?!.:;,\"'»«-")
    cand = stripped or clean
    if is_placeholder_topic(cand):
        return ""
    return cand[:120]


def _build_extra_context_blocks(user_id: str, include_turns: bool = True) -> list[str]:
    """Builds profile memory, uploaded files, and dialog turn summary lines."""
    eff_user = user_id or "default_user"
    session = get_user_session(eff_user)
    blocks: list[str] = []

    prof = session.user_profile
    facts = list_user_memory_facts(eff_user)
    profile_parts: list[str] = []
    if prof.grade:
        profile_parts.append(f"класс={prof.grade}")
    if prof.exam_track:
        profile_parts.append(f"цель={prof.exam_track}")
    if prof.preferred_language:
        profile_parts.append(f"язык={prof.preferred_language}")
    if prof.current_focus_topic:
        profile_parts.append(f"текущая_тема=«{prof.current_focus_topic}»")
    if prof.weak_topics:
        profile_parts.append("сложные_темы=" + ", ".join(prof.weak_topics[-4:]))

    seen_vals = {
        str(prof.grade or ""),
        prof.exam_track,
        prof.preferred_language,
    }
    extra_facts: list[str] = []
    for f in facts:
        val = str(f.get("fact_value") or "").strip()
        if not val or val in seen_vals or val in extra_facts:
            continue
        if f.get("fact_key") in ("grade", "exam_track", "preferred_language"):
            continue
        extra_facts.append(val)
    if extra_facts:
        profile_parts.append("факты: " + "; ".join(extra_facts[:6]))
    if profile_parts:
        blocks.append("- Профиль и память ученика: " + " | ".join(profile_parts))

    if session.uploaded_files:
        for uf in session.uploaded_files[-3:]:
            snippet = f" — фрагмент: «{uf.preview_text[:280]}»" if uf.preview_text else ""
            blocks.append(f"- Загруженный файл «{uf.filename}» ({uf.ext or 'file'}){snippet}")

    if include_turns and session.recent_turns:
        turn_lines = []
        for t in session.recent_turns[-8:]:
            role_label = "Ученик" if t.get("role") == "user" else "Knowly"
            turn_lines.append(f"  [{role_label}]: {str(t.get('text') or '')[:240]}")
        if turn_lines:
            blocks.append("- Недавний диалог:\n" + "\n".join(turn_lines))

    return blocks


def resolve_study_artifact_context(
    raw_query: str,
    extracted_topic: str,
    fmt: str,
    user_id: str,
    extracted_subject: str = "",
) -> dict[str, Any]:
    """Resolves topic, subject, uploaded user files, and clarification need from session memory."""
    eff_user = user_id or "default_user"
    session = get_user_session(eff_user)
    clean_raw = str(raw_query or "").strip()
    low_q = clean_raw.lower()

    subject = str(extracted_subject or "").strip()
    if subject in ("Общее", "General", "None", "null"):
        subject = ""

    topic = str(extracted_topic or "").strip()
    if is_placeholder_topic(topic):
        topic = ""

    is_anaphoric = bool(
        re.search(
            r"\b(?:по|из)\s+(?:этой|этому|нему|ней|прошл[а-я]+|предыдущ[а-я]+|последн[а-я]+|данн[а-я]+)\b"
            r"|\b(?:по|из)\s+(?:файл[а-я]*|документ[а-я]*|фото|картинк[а-я]*|учебник[а-я]*|загруженн[а-я]*|прикрепл[её]нн[а-я]*|вложен[а-я]*)\b"
            r"|\b(?:это|эту\s+тему|его|её|ее)\s+в\s+(?:конспект|pdf|пдф|pptx|презентац|docx|xlsx)\b",
            low_q,
        )
    )
    mentions_file = bool(
        re.search(
            r"\b(?:файл[а-я]*|документ[а-я]*|загруженн[а-я]*|прикрепл[её]нн[а-я]*|вложен[а-я]*|учебник[а-я]*|фото|картинк[а-я]*|(?:по|из)\s+(?:этого|моего|загруженного)\s+(?:pdf|пдф))\b",
            low_q,
        )
    )

    recent_uploads = get_recent_uploaded_files(eff_user, max_age_sec=7200.0)
    db_doc_fallback: dict[str, str] | None = None
    if not recent_uploads and (mentions_file or is_anaphoric or not topic):
        try:
            from app.db import db

            with db(read_only=True) as c:
                row = c.execute(
                    "SELECT id, name, kind, preview, text FROM documents WHERE user_id=? ORDER BY rowid DESC LIMIT 1",
                    (eff_user,),
                ).fetchone()
                if row:
                    db_doc_fallback = {
                        "id": str(row["id"]),
                        "name": str(row["name"]),
                        "preview": str(row["text"] or row["preview"] or "")[:1600],
                    }
        except Exception:
            db_doc_fallback = None

    used_files: list[str] = []
    file_notes: list[str] = []

    def _collect_uploads(max_age: float) -> None:
        now = time.time()
        for uf in reversed(recent_uploads):
            if max_age > 0 and (now - float(uf.uploaded_at or 0.0)) > max_age:
                continue
            if uf.path and os.path.exists(uf.path) and uf.path not in used_files:
                used_files.append(uf.path)
            if uf.preview_text:
                file_notes.append(f"Материал из файла «{uf.filename}»: {uf.preview_text[:1200]}")
            elif uf.filename:
                file_notes.append(f"Прикреплённый файл: «{uf.filename}»")
            if len(used_files) >= 3 or len(file_notes) >= 2:
                break
        if not file_notes and db_doc_fallback and db_doc_fallback.get("preview"):
            file_notes.append(
                f"Материал из документа «{db_doc_fallback['name']}»: {db_doc_fallback['preview'][:1200]}"
            )

    source = "explicit"
    if not topic or is_anaphoric:
        if mentions_file:
            _collect_uploads(max_age=7200.0)
            if not recent_uploads and not db_doc_fallback and not topic:
                return {
                    "needs_clarification": True,
                    "reason": "missing_file",
                    "topic": "",
                    "subject": subject,
                    "user_files": [],
                    "context_notes": "",
                    "source": "clarify_missing_file",
                }
            if recent_uploads:
                uf = recent_uploads[-1]
                stem = re.sub(r"[_-]+", " ", os.path.splitext(uf.filename)[0]).strip()
                if stem and not is_placeholder_topic(stem):
                    topic = stem[:120]
                    source = "uploaded_file"
            elif db_doc_fallback:
                stem = re.sub(r"[_-]+", " ", os.path.splitext(db_doc_fallback["name"])[0]).strip()
                if stem:
                    topic = stem[:120]
                    source = "db_document"

        if not topic:
            # 1) Try recent turns within window (1h for implicit, any of last 16 for explicit anaphor)
            now = time.time()
            for t in reversed(session.recent_turns):
                try:
                    ts = float(t.get("timestamp") or 0.0)
                except Exception:
                    ts = 0.0
                if not is_anaphoric and ts and (now - ts) > 3600.0:
                    continue
                t_top = str(t.get("topic") or "").strip()
                if t_top and not is_placeholder_topic(t_top):
                    topic = t_top[:120]
                    source = "recent_turn_topic"
                    break
                if t.get("role") == "user":
                    cand = _extract_topic_candidate_from_turn(str(t.get("text") or ""))
                    if cand:
                        topic = cand
                        source = "recent_turn_text"
                        break

        if not topic:
            focus = str(session.user_profile.current_focus_topic or "").strip()
            if focus and not is_placeholder_topic(focus):
                if (
                    is_anaphoric
                    or (time.time() - float(session.user_profile.updated_at or 0.0)) <= 3600.0
                ):
                    topic = focus[:120]
                    source = "focus_topic"

        if (
            not topic
            and session.active_document
            and not is_placeholder_topic(session.active_document.topic)
        ):
            topic = session.active_document.topic[:120]
            if not subject and getattr(session.active_document, "subject", ""):
                subject = session.active_document.subject
            source = "active_document"

        if (
            not topic
            and session.active_visual
            and not is_placeholder_topic(session.active_visual.topic)
        ):
            topic = session.active_visual.topic[:120]
            source = "active_visual"

        if not topic and recent_uploads:
            _collect_uploads(max_age=1800.0)
            if used_files or file_notes:
                uf = recent_uploads[-1]
                stem = re.sub(r"[_-]+", " ", os.path.splitext(uf.filename)[0]).strip()
                topic = (stem or uf.filename)[:120]
                source = "fresh_uploaded_file"

        if not topic:
            return {
                "needs_clarification": True,
                "reason": "missing_topic",
                "topic": "",
                "subject": subject,
                "user_files": [],
                "context_notes": "",
                "source": "clarify_missing_topic",
            }
    else:
        # Even for explicit topic, attach recent uploaded files (< 30 min) if mentioned or closely matching
        _collect_uploads(max_age=7200.0 if mentions_file else 1800.0)

    context_lines: list[str] = []
    prof = session.user_profile
    if prof.grade:
        context_lines.append(f"Класс/уровень ученика: {prof.grade} класс")
    if prof.exam_track:
        context_lines.append(f"Целевой экзамен/формат: {prof.exam_track}")
    if prof.preferred_language:
        context_lines.append(f"Предпочитаемый язык: {prof.preferred_language}")
    if prof.weak_topics:
        context_lines.append(
            "Особое внимание уделить сложным темам: " + ", ".join(prof.weak_topics[-4:])
        )
    if file_notes:
        context_lines.extend(file_notes)
    if source in ("recent_turn_topic", "recent_turn_text", "focus_topic") and session.recent_turns:
        snippets = [
            f"{t.get('role')}: {str(t.get('text') or '')[:200]}"
            for t in session.recent_turns[-4:]
            if t.get("text")
        ]
        if snippets:
            context_lines.append("Контекст недавнего обсуждения:\n" + "\n".join(snippets))

    return {
        "needs_clarification": False,
        "reason": "",
        "topic": topic[:120],
        "subject": subject,
        "user_files": used_files,
        "context_notes": "\n".join(context_lines)[:2600],
        "source": source,
    }


def get_session_summary_for_llm(user_id: str, include_turns: bool = True) -> str:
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

    extra_blocks = _build_extra_context_blocks(user_id, include_turns=include_turns)
    wm_block = format_working_memory_block(session.working_memory)
    if wm_block:
        extra_blocks = [wm_block, *extra_blocks]
    if not parts and not extra_blocks:
        return ""
    if extra_blocks:
        parts.extend(extra_blocks)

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


def record_versioned_artifact(
    user_id: str,
    artifact_id: str,
    artifact_type: str,
    title: str = "",
    version_num: int = 1,
) -> None:
    """Records the latest versioned artifact ID in session context (overall and by type)."""
    eff_user = str(user_id or "default_user").strip() or "default_user"
    eff_id = str(artifact_id or "").strip()
    eff_type = str(artifact_type or "").strip().lower()
    if not eff_id:
        return
    session = get_user_session(eff_user)
    session.last_artifact_id = eff_id
    if eff_type:
        session.last_artifact_ids_by_type[eff_type] = eff_id
    _save_user_session(session)


def resolve_target_artifact_id(
    user_id: str,
    artifact_type: str | None = None,
) -> str:
    """Resolves the target versioned artifact ID from session context or ArtifactStore SQL."""
    eff_user = str(user_id or "default_user").strip() or "default_user"
    eff_type = str(artifact_type or "").strip().lower() or None
    session = get_user_session(eff_user)
    if eff_type:
        candidate = str(session.last_artifact_ids_by_type.get(eff_type) or "").strip()
        if candidate:
            return candidate
    elif session.last_artifact_id:
        return str(session.last_artifact_id).strip()

    try:
        from app.artifact_store import get_latest_artifact_for_user

        latest = get_latest_artifact_for_user(eff_user, artifact_type=eff_type)
        if latest:
            return latest.artifact_id
    except Exception:
        pass
    return ""
