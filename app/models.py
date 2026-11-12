from datetime import date, datetime, time, timezone
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Source(Model):
    platform: Literal["telegram", "ms_teams", "whatsapp"]
    allowed_channels: list[str] = Field(default_factory=list, max_length=100)
    agent_channels: list[str] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def channels(self):
        if any(not s or len(s) > 200 for s in self.allowed_channels + self.agent_channels):
            raise ValueError("Invalid channel id")
        if not set(self.agent_channels) <= set(self.allowed_channels):
            raise ValueError("Agent channels must be explicitly allowed")
        return self


class Attachment(Model):
    file_id: str = Field(min_length=1, max_length=500)
    filename: str = Field(min_length=1, max_length=200)


class Message(Model):
    event_id: str = Field(min_length=1, max_length=200)
    channel_id: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=20000)
    external_id: str | None = Field(default=None, max_length=200)
    attachments: list[Attachment] = Field(default_factory=list, max_length=1)
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("occurred_at")
    @classmethod
    def aware(cls, v):
        if v.tzinfo is None:
            raise ValueError("Timezone required")
        return v.astimezone(timezone.utc)


class TaskDraft(Model):
    title: str = Field(min_length=1, max_length=300)
    duration_minutes: int | None = Field(default=None, ge=5, le=480)
    deadline: datetime | None = None
    message_id: str | None = None
    subject: str = Field(default="General", max_length=100)
    exam_weight: float = Field(default=0, ge=0, le=1)

    @field_validator("deadline")
    @classmethod
    def aware(cls, v):
        if v is None:
            return None
        if v.tzinfo is None:
            raise ValueError("Timezone required")
        return v.astimezone(timezone.utc)


class Task(TaskDraft):
    duration_minutes: int = Field(ge=5, le=480)
    deadline: datetime


class ExtractedTask(TaskDraft):
    confidence: float = Field(ge=0, le=1)
    evidence: str = Field(min_length=1, max_length=1000)
    deadline_spans: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(
        default_factory=list, max_length=8
    )
    uncertain_fields: list[Literal["deadline", "duration_minutes", "title", "subject"]] = Field(
        default_factory=list, max_length=4
    )

    @field_validator("deadline_spans")
    @classmethod
    def nonblank_spans(cls, spans):
        if any(not span.strip() for span in spans):
            raise ValueError("Date spans cannot be blank")
        return spans


class ExtractedEdit(Model):
    action: Literal["update_task", "cancel_task"]
    task_id: str
    deadline: datetime | None = None
    duration_minutes: int | None = Field(default=None, ge=5, le=480)
    title: str | None = Field(default=None, min_length=1, max_length=300)
    evidence: str = Field(min_length=1, max_length=1000)
    confidence: float = Field(default=0.9, ge=0, le=1)
    uncertain_fields: list[Literal["deadline", "duration_minutes", "title", "subject"]] = Field(
        default_factory=list, max_length=4
    )

    @field_validator("title")
    @classmethod
    def nonblank_title(cls, value):
        if value is not None and not value.strip():
            raise ValueError("Title cannot be blank")
        return value

    @field_validator("deadline")
    @classmethod
    def aware(cls, v):
        if v is None:
            return None
        if v.tzinfo is None:
            raise ValueError("Timezone required")
        return v.astimezone(timezone.utc)


class Extraction(Model):
    tasks: list[ExtractedTask] = Field(default_factory=list, max_length=8)
    edits: list[ExtractedEdit] = Field(default_factory=list, max_length=8)
    needs_clarification: bool = False

    @model_validator(mode="after")
    def bounded_total(self):
        if len(self.tasks) + len(self.edits) > 8:
            raise ValueError("At most eight task candidates and edits in total")
        return self


class Slot(Model):
    weekday: int = Field(ge=0, le=6, description="Monday=0")
    start: time
    end: time

    @model_validator(mode="after")
    def valid(self):
        if self.start.tzinfo or self.end.tzinfo or self.end <= self.start:
            raise ValueError("Use ordered local wall times; split overnight windows")
        return self


class ExceptionWindow(Model):
    date: date
    start: time
    end: time

    @model_validator(mode="after")
    def valid(self):
        if self.start.tzinfo or self.end.tzinfo or self.end <= self.start:
            raise ValueError("Invalid interval")
        return self


class Schedule(Model):
    timezone: str = "Asia/Qyzylorda"
    available_windows: list[Slot] = Field(max_length=100)
    blocked_windows: list[Slot] = Field(default_factory=list, max_length=100)
    exceptions: list[ExceptionWindow] = Field(default_factory=list, max_length=100)

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, v):
        try:
            ZoneInfo(v)
        except ZoneInfoNotFoundError:
            raise ValueError("Unknown IANA timezone") from None
        return v

    @model_validator(mode="after")
    def no_overlap(self):
        for day in range(7):
            slots = sorted(
                (s for s in self.available_windows if s.weekday == day), key=lambda s: s.start
            )
            if any(a.end > b.start for a, b in zip(slots, slots[1:], strict=False)):
                raise ValueError("Available windows overlap")
        return self


class Action(Model):
    tool: Literal[
        "create_task", "resize_task", "move_task", "complete_task", "cancel_task", "update_task"
    ]
    task_id: str | None = None
    task: TaskDraft | None = None
    evidence: str | None = Field(default=None, min_length=1, max_length=1000)
    uncertain_fields: list[Literal["deadline", "duration_minutes", "title", "subject"]] = Field(
        default_factory=list, max_length=4
    )
    duration_minutes: int | None = Field(default=None, ge=5, le=480)
    deadline: datetime | None = None
    not_before: datetime | None = None

    @field_validator("deadline", "not_before")
    @classmethod
    def aware(cls, v):
        if v is None:
            return None
        if v.tzinfo is None:
            raise ValueError("Timezone required")
        return v.astimezone(timezone.utc)

    @model_validator(mode="after")
    def valid(self):
        if self.tool == "create_task" and not self.task:
            raise ValueError("task required")
        if self.tool != "create_task" and not self.task_id:
            raise ValueError("task_id required")
        if self.tool == "resize_task" and self.duration_minutes is None:
            raise ValueError("duration required")
        if self.tool == "move_task" and (not self.not_before or not self.not_before.tzinfo):
            raise ValueError("aware not_before required")
        if (
            self.tool == "update_task"
            and not any(getattr(self, f) is not None for f in ("duration_minutes", "deadline"))
            and not self.task
            and not self.uncertain_fields
        ):
            raise ValueError("updated field or task draft required")
        return self


class AgentReply(Model):
    reply: str = Field(min_length=1, max_length=6000)
    actions: list[Action] = Field(default_factory=list, max_length=8)


Provider = Literal["auto", "ollama", "llamacpp", "groq", "gemini"]


class Chat(Model):
    text: str = Field(min_length=1, max_length=8000)
    request_id: str = Field(min_length=1, max_length=200)
    provider: Provider = "auto"
    search_documents: bool = False


class Slide(Model):
    title: str = Field(min_length=1, max_length=200)
    bullets: list[str] = Field(min_length=1, max_length=8)


class Drill(Model):
    id: str
    question: str
    options: list[str] = Field(min_length=2, max_length=6)
    answer_index: int = Field(ge=0)
    explanation: str

    @model_validator(mode="after")
    def valid(self):
        if self.answer_index >= len(self.options):
            raise ValueError("answer outside options")
        return self


class StudyPack(Model):
    title: str = Field(max_length=200)
    summary: str = Field(max_length=15000)
    slides: list[Slide] = Field(min_length=1, max_length=15)
    drills: list[Drill] = Field(min_length=1, max_length=15)

    @model_validator(mode="after")
    def unique(self):
        if len({d.id for d in self.drills}) != len(self.drills):
            raise ValueError("Duplicate question ids")
        return self


class TimetableExtraction(Model):
    schedule: Schedule
    confidence: float = Field(ge=0, le=1)
    uncertain_fields: list[str] = Field(default_factory=list, max_length=50)
