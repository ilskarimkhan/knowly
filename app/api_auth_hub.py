"""app/api_auth_hub.py - FastAPI Routes for Auth Hub (Phase 4.1).

Exposes:
  - GET /api/auth/{provider}/start: Starts OAuth PKCE authorization.
  - GET /api/auth/{provider}/callback: Handles provider redirect and stores encrypted token.
  - GET /api/auth/integrations: Lists user's connected integrations.
  - POST /api/auth/integrations/disconnect: Safely revokes and disconnects an integration.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from app.auth_hub import (
    complete_oauth_flow,
    disconnect_user_integration,
    list_user_integrations,
    render_oauth_success_html,
    start_oauth_flow,
)
from app.blocking import run
from app.db import db
from app.security import owner

router = APIRouter(prefix="/api/auth", tags=["auth-hub"])


class DisconnectRequest(BaseModel):
    provider: str = Field(pattern=r"^(google|notion|github)$")


@router.get("/{provider}/start")
async def oauth_start(
    provider: str,
    redirect_uri: str | None = Query(None),
    user: str = Depends(owner),
):
    """Initiates an OAuth 2.0 PKCE flow for the user."""

    def _work():
        with db(write=True) as c:
            try:
                return start_oauth_flow(
                    c, user_id=user, provider=provider, redirect_uri=redirect_uri
                )
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc

    return await run(_work)


@router.get("/{provider}/callback", response_class=HTMLResponse)
async def oauth_callback(
    provider: str,
    code: str = Query(..., min_length=1),
    state: str = Query(..., min_length=1),
):
    """Processes the redirect callback from the OAuth provider."""

    def _work():
        with db(write=True) as c:
            try:
                return complete_oauth_flow(c, provider=provider, code=code, state=state)
            except ValueError as exc:
                raise HTTPException(503, str(exc)) from exc

    res = await run(_work)
    html = render_oauth_success_html(provider=provider, account_label=res.get("account_label", ""))
    return HTMLResponse(content=html, status_code=200)


@router.get("/integrations")
async def get_integrations(user: str = Depends(owner)):
    """Returns a list of all supported integrations and their connection status."""

    def _work():
        with db(read_only=True) as c:
            return list_user_integrations(c, user_id=user)

    items = await run(_work)
    return {"integrations": items}


@router.post("/integrations/disconnect")
async def disconnect_integration(payload: DisconnectRequest, user: str = Depends(owner)):
    """Disconnects and revokes an integration for the user."""

    def _work():
        with db(write=True) as c:
            return disconnect_user_integration(c, user_id=user, provider=payload.provider)

    return await run(_work)
