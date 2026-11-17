"""app/api_auth_hub.py - FastAPI Routes for Auth Hub (Phase 4.1).

Exposes:
  - GET /api/auth/{provider}/start: Starts OAuth PKCE authorization.
  - GET /api/auth/{provider}/callback: Handles provider redirect and stores encrypted token.
  - GET /api/auth/integrations: Lists user's connected integrations.
  - POST /api/auth/integrations/disconnect: Safely revokes and disconnects an integration.
"""

from __future__ import annotations

from fastapi import APIRouter, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from app.auth_hub import (
    complete_oauth_flow,
    disconnect_user_integration,
    list_user_integrations,
    render_oauth_success_html,
    start_oauth_flow,
)
from app.db import db

router = APIRouter(prefix="/api/auth", tags=["auth-hub"])


class DisconnectRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=100)
    provider: str = Field(pattern=r"^(google|notion|github)$")


@router.get("/{provider}/start")
async def oauth_start(
    provider: str,
    user_id: str = Query(..., min_length=1, max_length=100),
    redirect_uri: str | None = Query(None),
):
    """Initiates an OAuth 2.0 PKCE flow for the user."""
    with db(write=True) as c:
        result = start_oauth_flow(c, user_id=user_id, provider=provider, redirect_uri=redirect_uri)
    return result


@router.get("/{provider}/callback", response_class=HTMLResponse)
async def oauth_callback(
    provider: str,
    code: str = Query(..., min_length=1),
    state: str = Query(..., min_length=1),
):
    """Processes the redirect callback from the OAuth provider."""
    with db(write=True) as c:
        res = complete_oauth_flow(c, provider=provider, code=code, state=state)
    html = render_oauth_success_html(provider=provider, account_label=res.get("account_label", ""))
    return HTMLResponse(content=html, status_code=200)


@router.get("/integrations")
async def get_integrations(user_id: str = Query(..., min_length=1, max_length=100)):
    """Returns a list of all supported integrations and their connection status."""
    with db(read_only=True) as c:
        items = list_user_integrations(c, user_id=user_id)
    return {"integrations": items}


@router.post("/integrations/disconnect")
async def disconnect_integration(payload: DisconnectRequest):
    """Disconnects and revokes an integration for the user."""
    with db(write=True) as c:
        res = disconnect_user_integration(c, user_id=payload.user_id, provider=payload.provider)
    return res
