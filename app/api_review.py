"""Private subject/topic taxonomy and explicit self-rated recall reviews."""

from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import Field, field_validator

from app import learning
from app.blocking import run
from app.models import Model
from app.security import owner

router = APIRouter(prefix="/api/learning", tags=["learning-review"])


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


class EditCard(Card):
    expected_version: int = Field(strict=True, ge=1)


class Review(Model):
    rating: Literal["again", "hard", "good", "easy"]
    expected_version: int = Field(strict=True, ge=1)
    request_id: str = Field(min_length=1, max_length=200)


class Archive(Model):
    archived: bool = Field(strict=True)
    expected_version: int = Field(strict=True, ge=1)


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
