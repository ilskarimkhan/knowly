"""Authenticated, reviewed calendar imports and opt-in reminders."""

from datetime import date, time
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import Field, SecretStr, field_validator, model_validator

from app.blocking import run
from app.calendar_parse import MAX_INPUT
from app.models import Model
from app.security import owner

router = APIRouter(prefix="/api/calendar", tags=["calendar"])


class CalendarCreate(Model):
    name: str = Field(min_length=1, max_length=100)
    timezone: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("Name cannot be blank")
        return value.strip()

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, value):
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("Unknown timezone") from None
        return value


class Confirmation(Model):
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class GraphImport(Model):
    access_token: SecretStr
    start: date
    end_exclusive: date
    acknowledges_calendar_access: Literal[True]

    @field_validator("access_token")
    @classmethod
    def valid_token(cls, value):
        token = value.get_secret_value()
        if not 10 <= len(token) <= 8192 or any(char.isspace() for char in token):
            raise ValueError("Invalid Graph access token")
        return value


class GraphWatch(Model):
    client_id: UUID
    tenant: str = Field(
        default="common", pattern=r"^(common|organizations|consumers|[0-9a-fA-F-]{36})$"
    )
    refresh_token: SecretStr
    client_secret: SecretStr | None = None
    interval_minutes: int = Field(default=15, strict=True, ge=15, le=1440)
    acknowledges_background_access: Literal[True]

    @field_validator("tenant")
    @classmethod
    def tenant_valid(cls, value):
        if value not in ("common", "organizations", "consumers"):
            try:
                if str(UUID(value)) != value.lower():
                    raise ValueError()
            except ValueError:
                raise ValueError("Invalid tenant") from None
        return value.lower()

    @field_validator("refresh_token", "client_secret")
    @classmethod
    def secret_valid(cls, value):
        if value is None:
            return value
        secret = value.get_secret_value()
        if not 10 <= len(secret) <= 16384 or any(char.isspace() for char in secret):
            raise ValueError("Invalid credential")
        return value


class Enabled(Model):
    enabled: bool = Field(strict=True)


class ReminderSettings(CalendarCreate):
    # Explicit confirmation avoids silently enabling message delivery.
    name: str = Field(default="reminders", min_length=1, max_length=100, exclude=True)
    enabled: bool = Field(strict=True)
    source_id: str = Field(min_length=1, max_length=128)
    channel_id: str = Field(min_length=1, max_length=200)
    quiet_start: time | None = None
    quiet_end: time | None = None
    lead_minutes: int = Field(strict=True, ge=5, le=1440)
    notify_changes: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def quiet(self):
        if (self.quiet_start is None) != (self.quiet_end is None):
            raise ValueError("Both quiet hours are required")
        if self.quiet_start and (
            self.quiet_start.tzinfo or self.quiet_end.tzinfo or self.quiet_start == self.quiet_end
        ):
            raise ValueError("Use distinct local quiet times")
        return self


@router.post("/sources", status_code=201)
async def create(body: CalendarCreate, response: Response, user=Depends(owner)):
    from app.calendar_sources import create_source

    response.headers["Cache-Control"] = "no-store"
    return await run(create_source, user, body.name, body.timezone)


@router.get("/sources")
async def sources(response: Response, user=Depends(owner)):
    from app.calendar_sources import list_sources

    response.headers["Cache-Control"] = "no-store"
    return await run(list_sources, user)


@router.post("/sources/{source_id}/imports", status_code=201)
async def import_preview(
    source_id: str,
    response: Response,
    file: UploadFile = File(...),
    start: date = Form(...),
    end_exclusive: date = Form(...),
    mode: Literal["merge", "replace_range"] = Form("merge"),
    user=Depends(owner),
):
    from app.calendar_sources import prepare

    response.headers["Cache-Control"] = "no-store"
    if not (file.filename or "").lower().endswith(".ics"):
        raise HTTPException(415, "Choose an .ics calendar file")
    return await prepare(
        user, source_id, await file.read(MAX_INPUT + 1), start, end_exclusive, mode
    )


@router.post("/sources/{source_id}/imports/{preview_id}/apply")
async def apply(
    source_id: str, preview_id: str, body: Confirmation, response: Response, user=Depends(owner)
):
    from app.calendar_sources import apply as apply_import

    response.headers["Cache-Control"] = "no-store"
    return await run(apply_import, user, source_id, preview_id, body.digest)


@router.post("/sources/{source_id}/graph-preview", status_code=201)
async def graph_preview(source_id: str, body: GraphImport, response: Response, user=Depends(owner)):
    from app.calendar_graph import prepare

    response.headers["Cache-Control"] = "no-store"
    try:
        return await prepare(
            user, source_id, body.access_token.get_secret_value(), body.start, body.end_exclusive
        )
    except TimeoutError:
        raise HTTPException(504, "Graph calendar request timed out") from None


@router.get("/sources/{source_id}/graph-watch")
async def graph_watch_status(source_id: str, user=Depends(owner)):
    from app.calendar_graph_watch import status

    return await run(status, user, source_id)


@router.put("/sources/{source_id}/graph-watch")
async def graph_watch_configure(source_id: str, body: GraphWatch, user=Depends(owner)):
    from app.calendar_graph_watch import configure

    return await run(configure, user, source_id, body)


@router.delete("/sources/{source_id}/graph-watch")
async def graph_watch_disable(source_id: str, user=Depends(owner)):
    from app.calendar_graph_watch import disable

    return await run(disable, user, source_id)


@router.get("/sources/{source_id}/events")
async def events(
    source_id: str,
    response: Response,
    start: date = Query(...),
    end_exclusive: date = Query(...),
    user=Depends(owner),
):
    from app.calendar_sources import events as calendar_events

    response.headers["Cache-Control"] = "no-store"
    return await run(calendar_events, user, source_id, start, end_exclusive)


@router.put("/sources/{source_id}/enabled")
async def enabled(source_id: str, body: Enabled, user=Depends(owner)):
    from app.calendar_sources import toggle

    return await run(toggle, user, source_id, body.enabled)


@router.delete("/sources/{source_id}")
async def delete(source_id: str, user=Depends(owner)):
    from app.calendar_sources import remove

    return await run(remove, user, source_id)


@router.get("/notifications")
async def get_notifications(user=Depends(owner)):
    from app.calendar_reminders import settings

    return await run(settings, user)


@router.put("/notifications")
async def put_notifications(body: ReminderSettings, user=Depends(owner)):
    from app.calendar_reminders import configure

    return await run(configure, user, body)


@router.delete("/notifications")
async def disable_notifications(user=Depends(owner)):
    from app.calendar_reminders import disable

    return await run(disable, user)
