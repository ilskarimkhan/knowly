"""HTTP API routes for the Realtime Voice Tutor Session Engine."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response

from app.blocking import run
from app.db import db
from app.security import owner
from app.voice_tutor import (
    CreateVoiceSessionRequest,
    VoiceSessionDetail,
    VoiceTurnRequest,
    execute_voice_turn,
    get_voice_session,
    list_voice_sessions,
    signal_barge_in,
    start_voice_session,
    terminate_voice_session,
)

router = APIRouter(prefix="/api/voice", tags=["voice tutor"])


@router.post("/sessions", response_model=VoiceSessionDetail, status_code=201)
async def create_session(body: CreateVoiceSessionRequest, response: Response, user=Depends(owner)):
    """Creates an authenticated Socratic voice tutor session with consent and safety quotas."""
    response.headers["Cache-Control"] = "private, no-store"

    def work():
        with db(write=True) as c:
            return start_voice_session(c, user, body)

    return await run(work)


@router.get("/sessions", response_model=list[dict])
async def list_sessions(
    response: Response,
    task_id: str | None = Query(default=None, description="Optional task ID filter"),
    user=Depends(owner),
):
    """Lists student voice sessions."""
    response.headers["Cache-Control"] = "private, no-store"

    def work():
        with db() as c:
            return list_voice_sessions(c, user, task_id)

    return await run(work)


@router.get("/sessions/{session_id}", response_model=VoiceSessionDetail)
async def get_session(session_id: str, response: Response, user=Depends(owner)):
    """Retrieves current session state, turns, and remaining time limit."""
    response.headers["Cache-Control"] = "private, no-store"

    def work():
        with db(write=True) as c:
            return get_voice_session(c, user, session_id)

    return await run(work)


@router.post("/sessions/{session_id}/turn", response_model=VoiceSessionDetail)
async def submit_turn(
    session_id: str, body: VoiceTurnRequest, response: Response, user=Depends(owner)
):
    """Submits a student voice input turn, returning Socratic response and speech synthesis chunks."""
    response.headers["Cache-Control"] = "private, no-store"

    def work():
        with db(write=True) as c:
            return execute_voice_turn(c, user, session_id, body)

    return await run(work)


@router.post("/sessions/{session_id}/barge-in")
async def barge_in(session_id: str, response: Response, user=Depends(owner)):
    """Signals student barge-in interruption, immediately aborting in-flight tutor audio synthesis."""
    response.headers["Cache-Control"] = "private, no-store"

    def work():
        with db(write=True) as c:
            return signal_barge_in(c, user, session_id)

    return await run(work)


@router.post("/sessions/{session_id}/terminate")
async def terminate(session_id: str, response: Response, user=Depends(owner)):
    """Cleanly terminates a voice tutor session and drops ephemeral audio buffers."""
    response.headers["Cache-Control"] = "private, no-store"

    def work():
        with db(write=True) as c:
            return terminate_voice_session(c, user, session_id)

    return await run(work)
