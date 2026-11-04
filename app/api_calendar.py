"""Authenticated, reviewed calendar imports and opt-in reminders."""

from datetime import date, time
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import HTMLResponse, RedirectResponse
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


class GraphWindow(Model):
    enabled: bool = Field(strict=True)
    expected_watch_version: int = Field(strict=True, ge=1)
    expected_policy_version: int = Field(strict=True, ge=0)
    acknowledges_expanded_access: bool = Field(default=False, strict=True)
    lookback_days: int = Field(default=7, strict=True, ge=0, le=30)
    ahead_days: int = Field(default=84, strict=True, ge=14, le=90)
    trigger_days: int = Field(default=21, strict=True, ge=1, le=30)

    @model_validator(mode="after")
    def policy_valid(self):
        if self.enabled and not self.acknowledges_expanded_access:
            raise ValueError("Expanded calendar access requires separate consent")
        if self.lookback_days + self.ahead_days > 93 or self.trigger_days >= self.ahead_days:
            raise ValueError("Invalid rolling calendar window")
        return self


class Enabled(Model):
    enabled: bool = Field(strict=True)


class MicrosoftStart(Model):
    start: date
    end_exclusive: date
    acknowledges_calendar_access: Literal[True]
    background: bool = Field(strict=True)
    acknowledges_background_access: bool = Field(default=False, strict=True)
    interval_minutes: int = Field(default=15, strict=True, ge=15, le=1440)
    reset_cursor: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def background_consent(self):
        if self.background and not self.acknowledges_background_access:
            raise ValueError("Background calendar access requires separate consent")
        return self


class MicrosoftApply(Model):
    confirm_import: Literal[True]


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


@router.post("/sources/{source_id}/microsoft/start", status_code=201)
async def microsoft_start(
    source_id: UUID, body: MicrosoftStart, response: Response, user=Depends(owner)
):
    from app.calendar_oauth import start

    response.headers["Cache-Control"] = "no-store"
    return await run(
        start,
        user,
        str(source_id),
        body.start,
        body.end_exclusive,
        body.background,
        body.interval_minutes,
        None,
        body.reset_cursor,
    )


@router.post("/microsoft/callback", include_in_schema=False)
async def microsoft_callback(request: Request):
    from app.calendar_oauth import callback

    form = await request.form()
    states, codes, errors = form.getlist("state"), form.getlist("code"), form.getlist("error")
    valid = (
        len(states) == 1 and len(codes) + len(errors) == 1 and len(codes) <= 1 and len(errors) <= 1
    )
    accepted = False
    if valid:
        accepted = await run(
            callback,
            states[0],
            codes[0] if codes else "",
            bool(errors),
            request.cookies.get("knowly_ms_oauth"),
        )
    response = HTMLResponse(
        "<!doctype html><html lang='ru'><meta charset='utf-8'><title>Knowly</title><p>Вернитесь в Knowly и проверьте состояние подключения.</p></html>",
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; base-uri 'none'; frame-ancestors 'none'",
            "X-Content-Type-Options": "nosniff",
        },
    )
    if accepted:
        response.delete_cookie(
            "knowly_ms_oauth",
            path="/api/calendar/microsoft/callback",
            secure=True,
            httponly=True,
            samesite="none",
        )
    return response


@router.get("/microsoft/launch/{session_id}", include_in_schema=False)
async def microsoft_launch_page(session_id: UUID):
    return HTMLResponse(
        "<!doctype html><html lang='ru'><meta charset='utf-8'><meta name='viewport' content='width=device-width'><title>Knowly</title><h1>Подключение Microsoft</h1><p>Введите восьмизначный код, показанный в Knowly. Никому не сообщайте его.</p><form method='post'><label>Код <input name='code' inputmode='numeric' pattern='[0-9]{8}' maxlength='8' required></label><button type='submit'>Продолжить</button></form></html>",
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/microsoft/launch/{session_id}", include_in_schema=False)
async def microsoft_launch_submit(session_id: UUID, request: Request):
    from app.calendar_oauth import launch

    form = await request.form()
    codes = form.getlist("code")
    result = await run(launch, str(session_id), codes[0] if len(codes) == 1 else "")
    if not result:
        return HTMLResponse(
            "<!doctype html><html lang='ru'><meta charset='utf-8'><p>Код неверный, подключение истекло или отменено. Вернитесь в Knowly.</p></html>",
            status_code=400,
            headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
            },
        )
    url, browser = result
    response = RedirectResponse(
        url,
        status_code=303,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )
    response.set_cookie(
        "knowly_ms_oauth",
        browser,
        max_age=900,
        path="/api/calendar/microsoft/callback",
        secure=True,
        httponly=True,
        samesite="none",
    )
    return response


@router.get("/microsoft/sessions/{session_id}")
async def microsoft_status(session_id: UUID, response: Response, user=Depends(owner)):
    from app.calendar_oauth import status

    response.headers["Cache-Control"] = "no-store"
    return await run(status, user, str(session_id))


@router.post("/microsoft/sessions/{session_id}/preview")
async def microsoft_preview(session_id: UUID, response: Response, user=Depends(owner)):
    from app.calendar_oauth import preview

    response.headers["Cache-Control"] = "no-store"
    return await preview(user, str(session_id))


@router.post("/microsoft/sessions/{session_id}/apply")
async def microsoft_apply(
    session_id: UUID, body: MicrosoftApply, response: Response, user=Depends(owner)
):
    from app.calendar_oauth import apply

    response.headers["Cache-Control"] = "no-store"
    return await run(apply, user, str(session_id))


@router.delete("/microsoft/sessions/{session_id}")
async def microsoft_cancel(session_id: UUID, response: Response, user=Depends(owner)):
    from app.calendar_oauth import cancel

    response.headers["Cache-Control"] = "no-store"
    return await run(cancel, user, str(session_id))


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


@router.put("/sources/{source_id}/graph-window")
async def graph_window(source_id: UUID, body: GraphWindow, response: Response, user=Depends(owner)):
    from app.calendar_window import set_policy

    response.headers["Cache-Control"] = "no-store"
    return await run(
        set_policy,
        user,
        str(source_id),
        body.enabled,
        body.expected_watch_version,
        body.expected_policy_version,
        body.lookback_days,
        body.ahead_days,
        body.trigger_days,
    )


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
