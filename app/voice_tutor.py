"""Realtime Voice Tutor Session Engine.

Authenticated realtime Socratic pedagogical session with:
- Strict user consent and ephemeral audio retention guard (no raw voice storage by default)
- Task and source grounding with provenance checks
- Multilingual support: ru, kk, en
- Socratic scaffolding pipeline (inquiry without spoon-feeding)
- Realtime barge-in and cancellation protocol
- Duration limits (max_duration_seconds) and turn quotas
"""

from __future__ import annotations

import json
import re
import time
from enum import Enum
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field

from app.db import revision
from app.models import Model
from app.privacy import active
from app.socratic import DIRECT_ANSWER_PATTERNS
from app.study_station import load as load_study_station

AUDIO_RETENTION_POLICY = "ephemeral_memory_only_zero_persistence_by_default"
VOICE_INTERPRETATION = "realtime_voice_session_with_socratic_scaffolding"
DEFAULT_MAX_DURATION_SECONDS = 600  # 10 minutes default
MAX_SESSION_DURATION_SECONDS = 1800  # 30 minutes hard maximum
DEFAULT_MAX_TURNS = 20


class VoiceLanguage(str, Enum):
    RU = "ru"
    KK = "kk"
    EN = "en"


class VoiceSessionStatus(str, Enum):
    ACTIVE = "active"
    LISTENING = "listening"
    TUTOR_SPEAKING = "tutor_speaking"
    INTERRUPTED = "interrupted"
    COMPLETED = "completed"
    EXPIRED = "expired"


class VoiceConsent(Model):
    acknowledged_audio_processing: Literal[True]
    recording_storage_policy: Literal["do_not_store", "ephemeral_only"] = "do_not_store"


class VoiceAudioChunk(Model):
    chunk_index: int
    text_segment: str
    estimated_duration_seconds: float
    format: str = "audio/wav"


class VoiceTurn(Model):
    turn_index: int
    speaker: Literal["student", "tutor"]
    message_text: str
    socratic_stage: str
    socratic_intent: str
    timestamp: float
    barge_in_occurred: bool = False
    audio_duration_seconds: float = 0.0
    audio_chunks: list[VoiceAudioChunk] = Field(default_factory=list)


class CreateVoiceSessionRequest(Model):
    task_id: str
    question_id: str | None = None
    language: Literal["ru", "kk", "en"] = "ru"
    max_duration_seconds: int = Field(default=600, ge=60, le=1800)
    max_turns: int = Field(default=20, ge=1, le=50)
    consent: VoiceConsent
    voice_name: str | None = None


class VoiceTurnRequest(Model):
    student_transcript: str = Field(min_length=1, max_length=2000)
    audio_duration_seconds: float | None = Field(default=None, ge=0.0, le=120.0)
    barge_in: bool = False


class VoiceSessionDetail(Model):
    session_id: str
    user_id: str
    task_id: str
    task_title: str
    question_id: str | None = None
    language: Literal["ru", "kk", "en"]
    status: VoiceSessionStatus
    started_at: float
    expires_at: float
    remaining_seconds: float
    current_turn_index: int
    max_turns: int
    turns: list[VoiceTurn]
    audio_storage_policy: str = AUDIO_RETENTION_POLICY
    interpretation: str = VOICE_INTERPRETATION


def _build_greeting(language: str, task_title: str) -> str:
    if language == "kk":
        return (
            f"Сәлеметсіз бе! Мен сіздің «{task_title}» тақырыбы бойынша дауыстық тәлімгеріңізбін."
            " Тұжырымдамаларды бірге талдауға дайынмын. Қай сұрақтан бастаймыз?"
        )
    if language == "en":
        return (
            f"Hello! I am your voice tutor for '{task_title}'. I am ready to explore the core"
            " concepts with you step by step. Where would you like to start?"
        )
    return (
        f"Здравствуйте! Я ваш голосовой тьютор по теме «{task_title}». Готов разобрать концепции шаг"
        " за шагом. С чего вы хотели бы начать?"
    )


def _chunk_speech(text: str) -> list[VoiceAudioChunk]:
    """Splits tutor response into sentence-level chunks for streaming TTS synthesis."""
    sentences = re.split(r"(?<=[.!?…])\s+", text.strip())
    chunks: list[VoiceAudioChunk] = []
    idx = 1
    for sent in sentences:
        clean = sent.strip()
        if not clean:
            continue
        est_sec = max(0.4, round(len(clean) * 0.055, 2))
        chunks.append(
            VoiceAudioChunk(
                chunk_index=idx,
                text_segment=clean,
                estimated_duration_seconds=est_sec,
                format="audio/wav",
            )
        )
        idx += 1
    if not chunks:
        chunks.append(
            VoiceAudioChunk(
                chunk_index=1,
                text_segment=text.strip(),
                estimated_duration_seconds=1.0,
                format="audio/wav",
            )
        )
    return chunks


def _evaluate_voice_socratic_step(
    student_text: str, language: str, drill=None, previous_turns_count: int = 1
) -> tuple[str, str, str]:
    """Evaluates student input and returns (tutor_response, socratic_stage, socratic_intent)."""
    text_lower = student_text.lower().strip()

    # Check direct answer solicitation
    direct_patterns = DIRECT_ANSWER_PATTERNS + (
        "готовый ответ",
        "скажи ответ",
        "дай решение",
        "просто ответ",
    )
    is_direct_solicitation = (
        any(p in text_lower for p in direct_patterns)
        or (
            language == "en"
            and (
                "give me the answer" in text_lower
                or "tell me the answer" in text_lower
                or "direct answer" in text_lower
            )
        )
        or (
            language == "kk"
            and (
                "жауабын айт" in text_lower
                or "дайын жауап" in text_lower
                or "жауап бер" in text_lower
            )
        )
    )

    if is_direct_solicitation:
        if language == "kk":
            resp = (
                "Мен дайын жауапты бірден айта алмаймын, бірақ сізге оны табуға көмектесемін."
                " Есептің шартында бізге қандай бастапқы деректер берілген?"
            )
        elif language == "en":
            resp = (
                "I cannot simply give you the direct answer, but I will guide you to find it."
                " Let us look at what information we are given first."
            )
        else:
            resp = (
                "Я не могу назвать готовый ответ, но помогу прийти к нему самостоятельно. Давайте"
                " сначала выделим: что именно нам известно из условия?"
            )
        return resp, "scaffold", "clarify"

    # Stage progression based on turns
    if previous_turns_count <= 2:
        if language == "kk":
            resp = (
                f"Жақсы ой: «{student_text[:50]}». Осы тұжырымды қандай негізгі заңдылықпен"
                " байланыстыруға болады?"
            )
        elif language == "en":
            resp = (
                f"Good point: '{student_text[:50]}'. Which fundamental principle or formula"
                " relates to this?"
            )
        else:
            resp = (
                f"Интересная мысль: «{student_text[:50]}». Каким фундаментальным физическим или"
                " теоретическим законом это объясняется?"
            )
        return resp, "probe", "probe"

    if previous_turns_count <= 4:
        if language == "kk":
            resp = (
                "Дұрыс бағыттасыз. Енді екінші қадамды қарастырайық: параметрлер өзгергенде нәтиже"
                " қалай өзгереді?"
            )
        elif language == "en":
            resp = (
                "You are on the right track. Now consider the second step: how does the outcome"
                " change if the key variables shift?"
            )
        else:
            resp = (
                "Верное направление рассуждений. Теперь сделаем следующий шаг: как изменится"
                " результат, если ключевой параметр увеличится вдвое?"
            )
        return resp, "scaffold", "hint"

    # Synthesis / validation
    if language == "kk":
        resp = (
            "Өте жақсы! Сіз негізгі байланысты таптыңыз. Осы түсінікті қысқаша қорытындылап"
            " беріңізші."
        )
    elif language == "en":
        resp = (
            "Excellent reasoning! You have connected the core concepts. Could you summarize"
            " your final conclusion in one sentence?"
        )
    else:
        resp = (
            "Отличное рассуждение! Вы связали ключевые концепции воедино. Сформулируйте теперь"
            " итоговый вывод своими словами."
        )
    return resp, "synthesis", "validate"


def start_voice_session(
    c, user: str, req: CreateVoiceSessionRequest, now: float | None = None
) -> VoiceSessionDetail:
    """Creates a new authenticated voice tutor session."""
    active(c, user)

    # Validate task and study pack provenance
    station = load_study_station(c, user, req.task_id)
    task = station["task"]
    pack = station["pack"]

    if req.question_id:
        matching = [d for d in pack.drills if d.id == req.question_id]
        if not matching:
            raise HTTPException(404, "Target question not found in study pack")

    ts = now if now is not None else time.time()
    session_id = str(uuid4())
    expires_at = ts + req.max_duration_seconds
    greeting_text = _build_greeting(req.language, task.get("title", ""))
    greeting_chunks = _chunk_speech(greeting_text)

    initial_turn = VoiceTurn(
        turn_index=1,
        speaker="tutor",
        message_text=greeting_text,
        socratic_stage="probe",
        socratic_intent="probe",
        timestamp=ts,
        barge_in_occurred=False,
        audio_duration_seconds=sum(c.estimated_duration_seconds for c in greeting_chunks),
        audio_chunks=greeting_chunks,
    )

    session_data = {
        "session_id": session_id,
        "user_id": user,
        "task_id": req.task_id,
        "task_title": task.get("title", ""),
        "question_id": req.question_id,
        "language": req.language,
        "status": VoiceSessionStatus.LISTENING.value,
        "started_at": ts,
        "expires_at": expires_at,
        "max_turns": req.max_turns,
        "voice_name": req.voice_name,
        "turns": [initial_turn.model_dump()],
        "audio_storage_policy": AUDIO_RETENTION_POLICY,
        "interpretation": VOICE_INTERPRETATION,
    }

    req_key = f"voice_session:{session_id}"
    c.execute(
        "INSERT INTO conversations VALUES(?,?,?,?)",
        (str(uuid4()), user, req_key, json.dumps(session_data, separators=(",", ":"))),
    )
    revision(c, user)

    return VoiceSessionDetail(
        session_id=session_id,
        user_id=user,
        task_id=req.task_id,
        task_title=task.get("title", ""),
        question_id=req.question_id,
        language=req.language,
        status=VoiceSessionStatus.LISTENING,
        started_at=ts,
        expires_at=expires_at,
        remaining_seconds=max(0.0, expires_at - ts),
        current_turn_index=1,
        max_turns=req.max_turns,
        turns=[initial_turn],
        audio_storage_policy=AUDIO_RETENTION_POLICY,
        interpretation=VOICE_INTERPRETATION,
    )


def get_voice_session(
    c, user: str, session_id: str, now: float | None = None
) -> VoiceSessionDetail:
    """Retrieves session details and updates elapsed expiration state."""
    active(c, user)
    req_key = f"voice_session:{session_id}"
    row = c.execute(
        "SELECT response FROM conversations WHERE user_id=? AND request_id=?",
        (user, req_key),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Voice tutor session not found")

    session = json.loads(row["response"])
    ts = now if now is not None else time.time()
    rem_seconds = max(0.0, session["expires_at"] - ts)

    status_str = session["status"]
    if rem_seconds <= 0.0 and status_str in (
        VoiceSessionStatus.ACTIVE.value,
        VoiceSessionStatus.LISTENING.value,
        VoiceSessionStatus.TUTOR_SPEAKING.value,
    ):
        status_str = VoiceSessionStatus.EXPIRED.value
        session["status"] = status_str
        c.execute(
            "UPDATE conversations SET response=? WHERE user_id=? AND request_id=?",
            (json.dumps(session, separators=(",", ":")), user, req_key),
        )

    turns = [VoiceTurn.model_validate(t) for t in session["turns"]]

    return VoiceSessionDetail(
        session_id=session["session_id"],
        user_id=session["user_id"],
        task_id=session["task_id"],
        task_title=session["task_title"],
        question_id=session.get("question_id"),
        language=session["language"],
        status=VoiceSessionStatus(status_str),
        started_at=session["started_at"],
        expires_at=session["expires_at"],
        remaining_seconds=rem_seconds,
        current_turn_index=len(turns),
        max_turns=session["max_turns"],
        turns=turns,
        audio_storage_policy=session.get("audio_storage_policy", AUDIO_RETENTION_POLICY),
        interpretation=session.get("interpretation", VOICE_INTERPRETATION),
    )


def execute_voice_turn(
    c, user: str, session_id: str, turn_req: VoiceTurnRequest, now: float | None = None
) -> VoiceSessionDetail:
    """Executes a voice interaction turn with Socratic guidance and barge-in handling."""
    active(c, user)
    req_key = f"voice_session:{session_id}"
    row = c.execute(
        "SELECT response FROM conversations WHERE user_id=? AND request_id=?",
        (user, req_key),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Voice tutor session not found")

    session = json.loads(row["response"])
    ts = now if now is not None else time.time()

    # Expiration check
    if ts >= session["expires_at"] or session["status"] == VoiceSessionStatus.EXPIRED.value:
        session["status"] = VoiceSessionStatus.EXPIRED.value
        c.execute(
            "UPDATE conversations SET response=? WHERE user_id=? AND request_id=?",
            (json.dumps(session, separators=(",", ":")), user, req_key),
        )
        raise HTTPException(409, "Voice session duration limit exceeded")

    if session["status"] == VoiceSessionStatus.COMPLETED.value:
        raise HTTPException(409, "Voice session has already been completed")

    # Turn quota check
    existing_turns = [VoiceTurn.model_validate(t) for t in session["turns"]]
    if len(existing_turns) >= session["max_turns"]:
        session["status"] = VoiceSessionStatus.COMPLETED.value
        c.execute(
            "UPDATE conversations SET response=? WHERE user_id=? AND request_id=?",
            (json.dumps(session, separators=(",", ":")), user, req_key),
        )
        raise HTTPException(409, "Voice session turn quota reached")

    # Re-verify task provenance
    station = load_study_station(c, user, session["task_id"])
    pack = station["pack"]
    drill = None
    if session.get("question_id"):
        matching = [d for d in pack.drills if d.id == session["question_id"]]
        if matching:
            drill = matching[0]

    # Student turn
    next_idx = len(existing_turns) + 1
    student_turn = VoiceTurn(
        turn_index=next_idx,
        speaker="student",
        message_text=turn_req.student_transcript.strip(),
        socratic_stage="student_input",
        socratic_intent="reply",
        timestamp=ts,
        barge_in_occurred=turn_req.barge_in,
        audio_duration_seconds=turn_req.audio_duration_seconds or 0.0,
        audio_chunks=[],
    )
    existing_turns.append(student_turn)

    # Tutor response step
    tutor_reply, stage, intent = _evaluate_voice_socratic_step(
        turn_req.student_transcript,
        session["language"],
        drill,
        previous_turns_count=len(existing_turns),
    )

    tutor_chunks = _chunk_speech(tutor_reply)
    tutor_turn = VoiceTurn(
        turn_index=next_idx + 1,
        speaker="tutor",
        message_text=tutor_reply,
        socratic_stage=stage,
        socratic_intent=intent,
        timestamp=ts + 0.1,
        barge_in_occurred=False,
        audio_duration_seconds=sum(ch.estimated_duration_seconds for ch in tutor_chunks),
        audio_chunks=tutor_chunks,
    )
    existing_turns.append(tutor_turn)

    new_status = (
        VoiceSessionStatus.COMPLETED.value
        if stage == "synthesis" or len(existing_turns) >= session["max_turns"]
        else VoiceSessionStatus.LISTENING.value
    )

    session["status"] = new_status
    session["turns"] = [t.model_dump() for t in existing_turns]

    c.execute(
        "UPDATE conversations SET response=? WHERE user_id=? AND request_id=?",
        (json.dumps(session, separators=(",", ":")), user, req_key),
    )
    revision(c, user)

    rem_seconds = max(0.0, session["expires_at"] - ts)
    return VoiceSessionDetail(
        session_id=session_id,
        user_id=user,
        task_id=session["task_id"],
        task_title=session["task_title"],
        question_id=session.get("question_id"),
        language=session["language"],
        status=VoiceSessionStatus(new_status),
        started_at=session["started_at"],
        expires_at=session["expires_at"],
        remaining_seconds=rem_seconds,
        current_turn_index=len(existing_turns),
        max_turns=session["max_turns"],
        turns=existing_turns,
        audio_storage_policy=AUDIO_RETENTION_POLICY,
        interpretation=VOICE_INTERPRETATION,
    )


def signal_barge_in(c, user: str, session_id: str) -> dict:
    """Signals student barge-in interruption, aborting in-flight tutor speech synthesis."""
    active(c, user)
    req_key = f"voice_session:{session_id}"
    row = c.execute(
        "SELECT response FROM conversations WHERE user_id=? AND request_id=?",
        (user, req_key),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Voice tutor session not found")

    session = json.loads(row["response"])
    if session["status"] in (VoiceSessionStatus.COMPLETED.value, VoiceSessionStatus.EXPIRED.value):
        raise HTTPException(409, "Cannot barge in on a finished session")

    session["status"] = VoiceSessionStatus.INTERRUPTED.value
    if session["turns"]:
        session["turns"][-1]["barge_in_occurred"] = True

    c.execute(
        "UPDATE conversations SET response=? WHERE user_id=? AND request_id=?",
        (json.dumps(session, separators=(",", ":")), user, req_key),
    )
    revision(c, user)

    return {
        "status": "interrupted",
        "session_id": session_id,
        "message": "Tutor speech cancelled; ready for student input",
    }


def terminate_voice_session(c, user: str, session_id: str) -> dict:
    """Terminates an active voice session cleanly."""
    active(c, user)
    req_key = f"voice_session:{session_id}"
    row = c.execute(
        "SELECT response FROM conversations WHERE user_id=? AND request_id=?",
        (user, req_key),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Voice tutor session not found")

    session = json.loads(row["response"])
    session["status"] = VoiceSessionStatus.COMPLETED.value

    c.execute(
        "UPDATE conversations SET response=? WHERE user_id=? AND request_id=?",
        (json.dumps(session, separators=(",", ":")), user, req_key),
    )
    revision(c, user)

    return {"status": "completed", "session_id": session_id}


def list_voice_sessions(c, user: str, task_id: str | None = None) -> list[dict]:
    """Lists voice tutor sessions for user, optionally filtered by task."""
    active(c, user)
    rows = c.execute(
        "SELECT response FROM conversations WHERE user_id=? AND request_id LIKE 'voice_session:%'",
        (user,),
    ).fetchall()
    results = []
    now = time.time()
    for row in rows:
        data = json.loads(row["response"])
        if task_id and data.get("task_id") != task_id:
            continue
        rem = max(0.0, data["expires_at"] - now)
        results.append(
            {
                "session_id": data["session_id"],
                "task_id": data["task_id"],
                "task_title": data["task_title"],
                "language": data["language"],
                "status": data["status"],
                "turns_count": len(data.get("turns", [])),
                "remaining_seconds": rem,
                "started_at": data["started_at"],
            }
        )
    return results
