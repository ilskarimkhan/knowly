"""Private subject/topic taxonomy and explicit self-rated recall reviews."""

from datetime import time
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import Field, field_validator, model_validator

from app import learning
from app.blocking import run
from app.models import Model
from app.security import owner

router = APIRouter(prefix="/api/learning", tags=["learning-review"])


@router.get("/export")
async def export_learning(user=Depends(owner)):
    from app.learning_export import export

    data = await run(export, user)
    return Response(
        content=data,
        media_type="application/json",
        headers={
            "Content-Disposition": 'attachment; filename="knowly-learning.json"',
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/export/anki")
async def export_cards_anki(
    subject_id: str | None = Query(default=None, description="Optional subject ID filter"),
    topic_id: str | None = Query(default=None, description="Optional topic ID filter"),
    user=Depends(owner),
):
    from app.learning_export import export_anki

    data = await run(export_anki, user, subject_id, topic_id)
    return Response(
        content=data,
        media_type="text/tab-separated-values; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="knowly-cards.tsv"',
            "Cache-Control": "private, no-store",
        },
    )


async def _import_file(file):
    from app.learning_export import MAX_BYTES

    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Learning import exceeds the size limit")
    return data


@router.post("/import/preview")
async def preview_learning_import(
    response: Response,
    file: UploadFile = File(...),
    include_linked: bool = Form(False),
    include_history: bool = Form(False),
    include_task_links: bool = Form(False),
    user=Depends(owner),
):
    from app.learning_import import preview

    response.headers["Cache-Control"] = "private, no-store"
    return await run(
        preview, user, await _import_file(file), include_linked, include_history, include_task_links
    )


@router.post("/import")
async def import_learning(
    response: Response,
    file: UploadFile = File(...),
    expected_hash: str = Form(..., min_length=64, max_length=64, pattern="^[0-9a-f]{64}$"),
    expected_revision: int = Form(..., ge=0),
    request_id: UUID = Form(...),
    confirm_import: bool = Form(...),
    include_linked: bool = Form(False),
    include_history: bool = Form(False),
    include_task_links: bool = Form(False),
    expected_plan_hash: str | None = Form(
        None, min_length=64, max_length=64, pattern="^[0-9a-f]{64}$"
    ),
    user=Depends(owner),
):
    from app.learning_import import apply

    if not confirm_import:
        raise HTTPException(422, "Explicit import confirmation required")
    response.headers["Cache-Control"] = "private, no-store"
    return await run(
        apply,
        user,
        await _import_file(file),
        expected_hash,
        expected_revision,
        request_id,
        include_linked,
        include_history,
        expected_plan_hash,
        include_task_links,
    )


class Name(Model):
    name: str = Field(min_length=1, max_length=120)


class Rename(Name):
    expected_version: int = Field(strict=True, ge=1)


class TaskTopic(Model):
    topic_id: str | None = Field(max_length=100)


class Card(Model):
    topic_id: str = Field(min_length=1, max_length=100)
    kind: Literal["mistake", "flashcard"]
    prompt: str = Field(min_length=1, max_length=2000)
    answer: str = Field(min_length=1, max_length=4000)
    note: str = Field(default="", max_length=4000)

    @field_validator("prompt", "answer")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("Text cannot be blank")
        return value


class LinkedCard(Model):
    task_id: str = Field(min_length=1, max_length=100)
    expected_resource: str = Field(min_length=1, max_length=100)
    question_id: str = Field(min_length=1, max_length=200)
    subject: str = Field(min_length=1, max_length=120)
    topic: str = Field(min_length=1, max_length=120)
    request_id: str = Field(min_length=1, max_length=180)
    confirm_creation: Literal[True]


class EditCard(Card):
    expected_version: int = Field(strict=True, ge=1)


class Review(Model):
    rating: Literal["again", "hard", "good", "easy"]
    expected_version: int = Field(strict=True, ge=1)
    request_id: str = Field(min_length=1, max_length=200)


class Archive(Model):
    archived: bool = Field(strict=True)
    expected_version: int = Field(strict=True, ge=1)


class ReminderConfig(Model):
    source_id: str = Field(min_length=1, max_length=128)
    channel_id: str = Field(min_length=1, max_length=200)
    timezone: str = Field(min_length=1, max_length=100)
    reminder_time: time
    quiet_start: time | None = None
    quiet_end: time | None = None
    expected_version: int = Field(strict=True, ge=0)
    acknowledges_notifications: Literal[True]

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, value):
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("Unknown timezone") from None
        return value

    @model_validator(mode="after")
    def valid_times(self):
        if (self.quiet_start is None) != (self.quiet_end is None):
            raise ValueError("Both quiet times are required")
        for item in (self.reminder_time, self.quiet_start, self.quiet_end):
            if item is not None and (item.tzinfo is not None or item.second or item.microsecond):
                raise ValueError("Use local hour and minute")
        if self.quiet_start is not None and self.quiet_start == self.quiet_end:
            raise ValueError("Quiet times must differ")
        return self


class ReminderDisable(Model):
    expected_version: int = Field(strict=True, ge=0)


@router.get("/reminders")
async def reminder_settings(response: Response, user=Depends(owner)):
    from app.learning_reminders import settings

    response.headers["Cache-Control"] = "private, no-store"
    return await run(settings, user)


@router.put("/reminders")
async def reminder_configure(body: ReminderConfig, user=Depends(owner)):
    from app.learning_reminders import configure

    return await run(
        configure,
        user,
        body.source_id,
        body.channel_id,
        body.timezone,
        body.reminder_time.strftime("%H:%M"),
        body.quiet_start.strftime("%H:%M") if body.quiet_start else None,
        body.quiet_end.strftime("%H:%M") if body.quiet_end else None,
        body.expected_version,
    )


@router.post("/reminders/disable")
async def reminder_disable(body: ReminderDisable, user=Depends(owner)):
    from app.learning_reminders import disable

    return await run(disable, user, body.expected_version)


@router.get("/subjects")
async def subjects(response: Response, user=Depends(owner)):
    response.headers["Cache-Control"] = "private, no-store"
    return await run(learning.list_subjects, user)


@router.post("/subjects", status_code=201)
async def create_subject(body: Name, user=Depends(owner)):
    return await run(learning.create_subject, user, body.name)


@router.put("/subjects/{ident}")
async def rename_subject(ident: str, body: Rename, user=Depends(owner)):
    return await run(
        learning.rename, user, "learning_subjects", ident, body.name, body.expected_version
    )


@router.delete("/subjects/{ident}")
async def delete_subject(ident: str, version: int = Query(ge=1), user=Depends(owner)):
    return await run(learning.delete_taxonomy, user, "learning_subjects", ident, version)


@router.get("/subjects/{subject}/topics")
async def topics(subject: str, response: Response, user=Depends(owner)):
    response.headers["Cache-Control"] = "private, no-store"
    return await run(learning.list_topics, user, subject)


@router.post("/subjects/{subject}/topics", status_code=201)
async def create_topic(subject: str, body: Name, user=Depends(owner)):
    return await run(learning.create_topic, user, subject, body.name)


@router.put("/topics/{ident}")
async def rename_topic(ident: str, body: Rename, user=Depends(owner)):
    return await run(
        learning.rename, user, "learning_topics", ident, body.name, body.expected_version
    )


@router.delete("/topics/{ident}")
async def delete_topic(ident: str, version: int = Query(ge=1), user=Depends(owner)):
    return await run(learning.delete_taxonomy, user, "learning_topics", ident, version)


@router.get("/activity")
async def activity(
    response: Response, days: int = Query(default=30, ge=1, le=365), user=Depends(owner)
):
    response.headers["Cache-Control"] = "private, no-store"
    return await run(learning.activity_report, user, days)


@router.get("/overview")
async def overview(response: Response, user=Depends(owner)):
    response.headers["Cache-Control"] = "private, no-store"
    return await run(learning.overview, user)


@router.get("/tasks/{task}/mistakes")
async def task_mistakes(task: str, response: Response, user=Depends(owner)):
    response.headers["Cache-Control"] = "private, no-store"
    return await run(learning.drill_mistakes, user, task)


@router.get("/tasks/{task}/topic")
async def task_topic(task: str, response: Response, user=Depends(owner)):
    response.headers["Cache-Control"] = "private, no-store"
    return await run(learning.get_task_topic, user, task)


@router.put("/tasks/{task}/topic")
async def set_task_topic(task: str, body: TaskTopic, user=Depends(owner)):
    return await run(learning.link_task, user, task, body.topic_id)


@router.post("/cards", status_code=201)
async def create_card(body: Card, user=Depends(owner)):
    return await run(learning.create_card, user, body)


@router.post("/linked-cards", status_code=201)
async def create_linked_card(body: LinkedCard, user=Depends(owner)):
    def work():
        from app.db import db
        from app.learning_linked import create

        with db(write=True) as c:
            return create(
                c,
                user,
                body.task_id,
                body.expected_resource,
                body.question_id,
                body.subject,
                body.topic,
                body.request_id,
            )

    return await run(work)


@router.get("/cards")
async def list_cards(
    response: Response,
    topic_id: str | None = Query(default=None, max_length=100),
    due: bool = False,
    archived: bool = False,
    limit: int = Query(default=50, ge=1, le=100),
    after_due: float | None = Query(default=None, ge=0, allow_inf_nan=False),
    after_id: str | None = Query(default=None, min_length=1, max_length=100),
    user=Depends(owner),
):
    response.headers["Cache-Control"] = "private, no-store"
    return await run(learning.cards, user, topic_id, due, limit, archived, after_due, after_id)


@router.get("/cards/{ident}")
async def card(ident: str, response: Response, user=Depends(owner)):
    response.headers["Cache-Control"] = "private, no-store"
    return await run(learning.reveal, user, ident)


@router.put("/cards/{ident}")
async def edit_card(ident: str, body: EditCard, user=Depends(owner)):
    return await run(learning.update_card, user, ident, body)


@router.post("/cards/{ident}/review")
async def review_card(ident: str, body: Review, user=Depends(owner)):
    return await run(learning.review, user, ident, body)


@router.put("/cards/{ident}/archive")
async def archive_card(ident: str, body: Archive, user=Depends(owner)):
    return await run(learning.archive, user, ident, body.expected_version, body.archived)


@router.delete("/cards/{ident}")
async def delete_card(ident: str, version: int = Query(ge=1), user=Depends(owner)):
    return await run(learning.delete_card, user, ident, version)


@router.get("/cards/{ident}/history")
async def card_history(
    ident: str,
    response: Response,
    limit: int = Query(default=50, ge=1, le=100),
    user=Depends(owner),
):
    response.headers["Cache-Control"] = "private, no-store"
    return await run(learning.history, user, ident, limit)


@router.get("/cards/{ident}/fsrs")
async def card_fsrs_state(ident: str, response: Response, user=Depends(owner)):
    response.headers["Cache-Control"] = "private, no-store"
    return await run(learning.fsrs_card_state, user, ident)


@router.get("/fsrs/analytics")
async def deck_fsrs_analytics(
    response: Response,
    topic_id: str | None = Query(default=None, max_length=100),
    user=Depends(owner),
):
    response.headers["Cache-Control"] = "private, no-store"
    return await run(learning.fsrs_deck_analytics, user, topic_id)


@router.get("/session/adaptive")
async def adaptive_study_session(
    response: Response,
    topic_id: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=20, ge=1, le=100),
    max_new: int = Query(default=5, ge=0, le=50),
    target_retention: float = Query(default=0.90, ge=0.70, le=0.98),
    user=Depends(owner),
):
    response.headers["Cache-Control"] = "private, no-store"
    return await run(
        learning.adaptive_study_session,
        user,
        topic_id,
        limit,
        max_new,
        target_retention,
    )


@router.get("/mastery")
async def mastery(
    response: Response,
    subject_id: str | None = Query(default=None, max_length=100),
    user=Depends(owner),
):
    from app.mastery import topic_mastery

    response.headers["Cache-Control"] = "private, no-store"
    return await run(topic_mastery, user, subject_id)
