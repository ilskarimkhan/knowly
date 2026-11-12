"""Socratic dialogue engine and pedagogical scaffolding.

Provides turn-by-turn interactive inquiry grounded in verified study materials,
guiding students toward understanding without direct answer spoon-feeding.

NOTE: Automated scaffolding heuristic, not a certified human tutor or proof of mastery.
"""

import json
import time
from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException

from app.db import revision
from app.privacy import active
from app.study_station import load as load_study_station

SocraticStage = Literal["probe", "scaffold", "synthesis", "completed"]
SocraticIntent = Literal["probe", "hint", "clarify", "validate", "summarize"]
SessionStatus = Literal["active", "completed", "exhausted"]

INTERPRETATION = "socratic_pedagogical_scaffold_heuristic"
MAX_TURNS_DEFAULT = 8

DIRECT_ANSWER_PATTERNS = (
    "дай ответ",
    "скажи ответ",
    "какой ответ",
    "назови ответ",
    "правильный ответ",
    "реши за меня",
    "просто скажи",
    "не знаю, скажи",
    "дай решение",
    "напиши ответ",
    "what is the answer",
    "give me the answer",
    "tell me the answer",
    "just give me the answer",
    "just solve it",
)


@dataclass(frozen=True)
class SocraticTurn:
    turn_index: int
    user_message: str
    tutor_response: str
    intent: SocraticIntent
    timestamp: float
    direct_answer_revealed: bool

    def to_dict(self):
        return {
            "turn_index": self.turn_index,
            "user_message": self.user_message,
            "tutor_response": self.tutor_response,
            "intent": self.intent,
            "timestamp": self.timestamp,
            "direct_answer_revealed": self.direct_answer_revealed,
        }


def _opening_prompt(task_title: str, drill=None) -> tuple[str, SocraticIntent, SocraticStage]:
    if drill:
        q_text = drill.question.strip()
        response = (
            f"Давай разберём этот вопрос вместе: «{q_text}»\n"
            "Не спеши угадывать ответ. Как ты своими словами понимаешь, о чём здесь спрашивается?"
        )
        return response, "probe", "probe"
    response = (
        f"Я готов помочь тебе разобраться с материалом по задаче «{task_title}».\n"
        "С какого понятия, термина или вопроса начнём обсуждение?"
    )
    return response, "probe", "probe"


def _evaluate_scaffold(
    student_message: str,
    turn_index: int,
    drill=None,
    slides=None,
    max_turns: int = MAX_TURNS_DEFAULT,
) -> tuple[str, SocraticIntent, SocraticStage, bool]:
    text_clean = student_message.lower().strip()

    # Rule 1: Anti-spoonfeeding guard
    is_direct_demand = any(pattern in text_clean for pattern in DIRECT_ANSWER_PATTERNS)
    if is_direct_demand and turn_index < max_turns:
        hint_source = ""
        if drill and drill.explanation:
            # Extract first sentence or clue without giving away the final punchline
            clue = drill.explanation.split(".")[0].strip()
            hint_source = f" Вспомни основное правило: {clue}."
        elif slides and len(slides) > 0:
            hint_source = f" Обрати внимание на ключевую мысль слайда: «{slides[0].title}»."

        response = (
            "Если я сразу назову готовый ответ, пользы для долговременной памяти не будет. "
            f"Давай сделаем первый шаг сами.{hint_source} "
            "Как думаешь, какой первый логический шаг нужно сделать?"
        )
        return response, "hint", "scaffold", False

    # Rule 2: Student expresses uncertainty / need for hint
    if any(
        kw in text_clean
        for kw in ("не знаю", "не понимаю", "почему", "объясни", "подскажи", "сложно")
    ):
        if drill:
            # Offer targeted question isolating the concept
            response = (
                "Ничего страшного, давай упростим задачу. "
                "Посмотри на условие: в чём здесь ключевая взаимосвязь? "
                "Какое физическое или логическое правило связывает эти величины?"
            )
            return response, "clarify", "scaffold", False
        response = (
            "Давай разобьём тему на простые части. "
            "Что из прочитанного в материалах задачи тебе уже знакомо, а что вызывает сомнение?"
        )
        return response, "clarify", "scaffold", False

    # Rule 3: Student attempts reasoning or gives partial answer
    if turn_index >= max_turns:
        # Wrap up session upon reaching max turns
        summary_text = (
            drill.explanation
            if drill and drill.explanation
            else "Всегда опирайся на проверенные определения и шаг за шагом проверяй каждое утверждение."
        )
        response = (
            f"Мы провели отличную аналитическую работу! Итоговое обобщение: {summary_text} "
            "Сформулируй главное правило своими словами, чтобы закрепить понимание."
        )
        return response, "summarize", "completed", False

    if turn_index >= 3 or any(
        kw in text_clean
        for kw in ("получается", "значит", "следует", "потому что", "равно", "верно")
    ):
        # Transition to synthesis
        response = (
            "Именно так! Твоя логика абсолютно верна. "
            "Теперь сделай итоговый вывод: к какому заключению мы приходим на основе этого рассуждения?"
        )
        return response, "validate", "synthesis", False

    # Default: Socratic probing question
    response = (
        "Хорошая мысль. А как этот вывод согласуется с условием задачи? "
        "Попробуй объяснить, почему именно этот фактор играет главную роль."
    )
    return response, "probe", "scaffold", False


def start_session(c, user: str, task_id: str, question_id: str | None = None) -> dict:
    active(c, user)
    station = load_study_station(c, user, task_id)
    task = station["task"]
    pack = station["pack"]

    drill = None
    if question_id:
        matching = [d for d in pack.drills if d.id == question_id]
        if not matching:
            raise HTTPException(404, "Target question not found in study pack")
        drill = matching[0]

    session_id = str(uuid4())
    now = time.time()
    greeting, intent, stage = _opening_prompt(task.get("title", ""), drill)

    initial_turn = SocraticTurn(
        turn_index=1,
        user_message="",
        tutor_response=greeting,
        intent=intent,
        timestamp=now,
        direct_answer_revealed=False,
    )

    session_data = {
        "session_id": session_id,
        "user_id": user,
        "task_id": task_id,
        "task_title": task.get("title", ""),
        "question_id": question_id,
        "stage": stage,
        "status": "active",
        "turns": [initial_turn.to_dict()],
        "max_turns": MAX_TURNS_DEFAULT,
        "created_at": now,
        "updated_at": now,
        "interpretation": INTERPRETATION,
    }

    req_key = f"socratic:{session_id}"
    c.execute(
        "INSERT INTO conversations VALUES(?,?,?,?)",
        (str(uuid4()), user, req_key, json.dumps(session_data, separators=(",", ":"))),
    )
    revision(c, user)
    return session_data


def reply_session(c, user: str, task_id: str, session_id: str, student_message: str) -> dict:
    active(c, user)
    msg_clean = student_message.strip()
    if not msg_clean:
        raise HTTPException(422, "Student message cannot be blank")

    # Provenance guard: ensure task materials are currently valid and not revoked
    station = load_study_station(c, user, task_id)
    pack = station["pack"]

    req_key = f"socratic:{session_id}"
    row = c.execute(
        "SELECT response FROM conversations WHERE user_id=? AND request_id=?",
        (user, req_key),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Socratic session not found")

    session = json.loads(row["response"])
    if session.get("task_id") != task_id:
        raise HTTPException(404, "Socratic session does not match task")
    if session.get("status") != "active":
        raise HTTPException(409, f"Socratic session is {session.get('status')}")

    drill = None
    if session.get("question_id"):
        matching = [d for d in pack.drills if d.id == session["question_id"]]
        if matching:
            drill = matching[0]

    turns = session["turns"]
    next_turn_idx = len(turns) + 1
    max_turns = session.get("max_turns", MAX_TURNS_DEFAULT)

    now = time.time()
    tutor_reply, intent, next_stage, direct_revealed = _evaluate_scaffold(
        msg_clean,
        turn_index=next_turn_idx,
        drill=drill,
        slides=pack.slides,
        max_turns=max_turns,
    )

    new_turn = SocraticTurn(
        turn_index=next_turn_idx,
        user_message=msg_clean,
        tutor_response=tutor_reply,
        intent=intent,
        timestamp=now,
        direct_answer_revealed=direct_revealed,
    )

    turns.append(new_turn.to_dict())
    session["turns"] = turns
    session["stage"] = next_stage
    session["updated_at"] = now

    if next_stage == "completed":
        session["status"] = "completed"
    elif len(turns) >= max_turns:
        session["status"] = "exhausted"

    c.execute(
        "UPDATE conversations SET response=? WHERE user_id=? AND request_id=?",
        (json.dumps(session, separators=(",", ":")), user, req_key),
    )
    revision(c, user)
    return session


def get_session(c, user: str, task_id: str, session_id: str) -> dict:
    active(c, user)
    # Check current provenance
    load_study_station(c, user, task_id)

    req_key = f"socratic:{session_id}"
    row = c.execute(
        "SELECT response FROM conversations WHERE user_id=? AND request_id=?",
        (user, req_key),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Socratic session not found")

    session = json.loads(row["response"])
    if session.get("task_id") != task_id:
        raise HTTPException(404, "Socratic session does not match task")
    return session


def list_sessions(c, user: str, task_id: str) -> list[dict]:
    active(c, user)
    load_study_station(c, user, task_id)

    rows = c.execute(
        "SELECT response FROM conversations WHERE user_id=? AND request_id LIKE 'socratic:%' ORDER BY id DESC LIMIT 50",
        (user,),
    ).fetchall()

    results = []
    for r in rows:
        try:
            sess = json.loads(r["response"])
            if sess.get("task_id") == task_id:
                results.append(
                    {
                        "session_id": sess["session_id"],
                        "task_id": sess["task_id"],
                        "question_id": sess.get("question_id"),
                        "stage": sess["stage"],
                        "status": sess["status"],
                        "turn_count": len(sess.get("turns", [])),
                        "created_at": sess["created_at"],
                        "updated_at": sess["updated_at"],
                    }
                )
        except Exception:
            continue
    return results
