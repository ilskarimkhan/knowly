"""app/auth_hub.py - Account Ecosystem & Secure Auth Hub (Phase 4.1).

Provides multi-provider OAuth 2.0 PKCE authentication for Google Workspace,
Notion, and GitHub:
  1. Standard OAuth 2.0 PKCE (Proof Key for Code Exchange, S256).
  2. Tokens are ALWAYS encrypted at rest with AES-GCM (Fernet).
  3. Tokens NEVER enter Telegram chat transcripts or visible user messages.
  4. State parameter protected via SHA-256 digests against CSRF.
  5. Clean disconnect and revocation protocol.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import secrets
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.security import decrypt, encrypt

# Provider Registry Configurations
PROVIDERS: dict[str, dict[str, Any]] = {
    "google": {
        "name": "Google Workspace",
        "description": "Синхронизация Google Calendar, экспорт в Google Docs / Drive, черновики Gmail",
        "icon": "📅",
        "auth_url": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_url": "https://oauth2.googleapis.com/token",
        "userinfo_url": "https://www.googleapis.com/oauth2/v2/userinfo",
        "default_scopes": [
            "https://www.googleapis.com/auth/calendar.events",
            "https://www.googleapis.com/auth/drive.file",
            "https://www.googleapis.com/auth/gmail.compose",
            "openid",
            "email",
            "profile",
        ],
        "client_id_env": "KNOWLY_GOOGLE_CLIENT_ID",
        "client_secret_env": "KNOWLY_GOOGLE_CLIENT_SECRET",
        "default_redirect": "/api/auth/google/callback",
    },
    "notion": {
        "name": "Notion",
        "description": "Экспорт учебных конспектов и карточек интервального повторения FSRS в базы Notion",
        "icon": "📑",
        "auth_url": "https://api.notion.com/v1/oauth/authorize",
        "token_url": "https://api.notion.com/v1/oauth/token",
        "userinfo_url": "https://api.notion.com/v1/users/me",
        "default_scopes": ["identity"],
        "client_id_env": "KNOWLY_NOTION_CLIENT_ID",
        "client_secret_env": "KNOWLY_NOTION_CLIENT_SECRET",
        "default_redirect": "/api/auth/notion/callback",
    },
    "github": {
        "name": "GitHub",
        "description": "Просмотр учебных репозиториев, чтение файлов кода для ревью и вопросов Тьютору",
        "icon": "🐙",
        "auth_url": "https://github.com/login/oauth/authorize",
        "token_url": "https://github.com/login/oauth/access_token",
        "userinfo_url": "https://api.github.com/user",
        "default_scopes": ["read:user", "user:email", "repo"],
        "client_id_env": "KNOWLY_GITHUB_CLIENT_ID",
        "client_secret_env": "KNOWLY_GITHUB_CLIENT_SECRET",
        "default_redirect": "/api/auth/github/callback",
    },
}

SESSION_LIFETIME = 900  # 15 minutes


def generate_pkce_pair() -> tuple[str, str]:
    """Generates standard RFC 7636 PKCE code_verifier and code_challenge (S256)."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def generate_state() -> str:
    """Generates random urlsafe state token for CSRF protection."""
    return secrets.token_urlsafe(32)


def get_provider_credentials(provider: str) -> tuple[str, str]:
    """Retrieves client ID and secret for the specified provider."""
    cfg = PROVIDERS.get(provider)
    if not cfg:
        raise HTTPException(400, f"Unknown OAuth provider: {provider}")

    client_id = os.getenv(cfg["client_id_env"], "")
    client_secret = os.getenv(cfg["client_secret_env"], "")
    return client_id, client_secret


def _effective_port(parsed) -> int:
    if parsed.port is not None:
        return parsed.port
    return 443 if parsed.scheme.lower() == "https" else 80


def _validate_redirect_uri(redirect_uri: str) -> str:
    """Validate OAuth redirect_uri against loopback origins or KNOWLY_PUBLIC_BASE_URL."""
    if not isinstance(redirect_uri, str) or not redirect_uri.strip():
        raise ValueError("Untrusted redirect_uri")
    cleaned = redirect_uri.strip()
    try:
        parsed = urlsplit(cleaned)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Untrusted redirect_uri") from exc

    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if (
        scheme not in ("http", "https")
        or not host
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("Untrusted redirect_uri")
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("Untrusted redirect_uri")

    if scheme == "http" and host in ("localhost", "127.0.0.1"):
        return cleaned

    public_base = os.getenv("KNOWLY_PUBLIC_BASE_URL", "").strip()
    if public_base:
        try:
            pub = urlsplit(public_base)
            pub_port = _effective_port(pub)
        except ValueError:
            pub = None
            pub_port = -1
        if (
            pub is not None
            and pub.scheme.lower() in ("http", "https")
            and pub.hostname
            and (scheme, host, _effective_port(parsed))
            == (pub.scheme.lower(), pub.hostname.lower(), pub_port)
        ):
            return cleaned

    raise ValueError("Untrusted redirect_uri")


def start_oauth_flow(
    c,
    user_id: str,
    provider: str,
    redirect_uri: str | None = None,
    custom_scopes: list[str] | None = None,
    base_url: str = "https://knowly.app",
) -> dict[str, str]:
    """Starts an OAuth 2.0 PKCE authorization session and returns the authorization URL.

    Tokens and verifiers are securely handled:
      - Verifier is encrypted via AES-GCM (Fernet) before DB storage.
      - State hash is stored to allow single-use atomic verification.
    """
    if provider not in PROVIDERS:
        raise HTTPException(400, f"Unsupported provider: {provider}")

    cfg = PROVIDERS[provider]
    client_id, _ = get_provider_credentials(provider)
    if not client_id:
        # Fallback placeholder client_id for authorization URL formatting
        client_id = f"dummy_{provider}_client_id"

    verifier, challenge = generate_pkce_pair()
    state = generate_state()
    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()

    if redirect_uri is not None:
        effective_redirect = _validate_redirect_uri(redirect_uri)
    else:
        effective_base = (os.getenv("KNOWLY_PUBLIC_BASE_URL") or base_url).strip()
        effective_redirect = effective_base.rstrip("/") + cfg["default_redirect"]
    scopes = custom_scopes or cfg["default_scopes"]
    scope_str = " ".join(scopes)

    session_id = str(uuid4())
    now = time.time()
    expires_at = now + SESSION_LIFETIME

    # Encrypt verifier before writing to database
    verifier_ciphertext = encrypt(verifier)

    # Clean up old sessions for this user and provider
    c.execute(
        "DELETE FROM auth_hub_sessions WHERE user_id=? AND (provider=? OR expires_at<=?)",
        (user_id, provider, now),
    )

    c.execute(
        "INSERT INTO auth_hub_sessions (id, user_id, provider, state_hash, verifier_ciphertext, redirect_uri, scopes, created_at, expires_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            session_id,
            user_id,
            provider,
            state_hash,
            verifier_ciphertext,
            effective_redirect,
            json.dumps(scopes),
            now,
            expires_at,
        ),
    )

    # Build authorization URL
    params = {
        "client_id": client_id,
        "redirect_uri": effective_redirect,
        "response_type": "code",
        "scope": scope_str,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if provider == "google":
        params["access_type"] = "offline"
        params["prompt"] = "consent"
    elif provider == "notion":
        params["owner"] = "user"

    auth_url = f"{cfg['auth_url']}?{urlencode(params)}"
    return {
        "auth_url": auth_url,
        "session_id": session_id,
        "provider": provider,
        "state": state,
    }


def complete_oauth_flow(
    c,
    provider: str,
    code: str,
    state: str,
    http_client: httpx.Client | None = None,
    mock_token_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Completes the OAuth PKCE exchange, securely encrypts the credentials, and registers the account.

    Zero-knowledge rule: Tokens are never returned to callers in plain text or printed to logs.
    """
    if provider not in PROVIDERS:
        raise HTTPException(400, f"Unsupported provider: {provider}")

    cfg = PROVIDERS[provider]
    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    now = time.time()

    # Look up session by state digest and atomically consume it BEFORE any external HTTP calls
    row = c.execute(
        "SELECT * FROM auth_hub_sessions WHERE state_hash=? AND provider=?",
        (state_hash, provider),
    ).fetchone()

    if not row:
        raise HTTPException(400, "OAuth session expired or invalid state")

    cur = c.execute(
        "DELETE FROM auth_hub_sessions WHERE id=? AND state_hash=? AND provider=?",
        (row["id"], state_hash, provider),
    )
    if getattr(cur, "rowcount", 1) == 0:
        raise HTTPException(400, "OAuth session expired or invalid state")

    if row["expires_at"] <= now:
        raise HTTPException(400, "OAuth session expired or invalid state")

    user_id = row["user_id"]
    redirect_uri = row["redirect_uri"]
    verifier = decrypt(row["verifier_ciphertext"])

    client_id, client_secret = get_provider_credentials(provider)
    allow_mock = os.getenv("KNOWLY_OAUTH_ALLOW_MOCK") == "1" or client_id.startswith(
        ("test_", "mock_")
    )

    token_data: dict[str, Any] = {}
    account_label = f"connected_{provider}_user"

    if mock_token_data:
        token_data = dict(mock_token_data)
        account_label = token_data.get("account_label", account_label)
    elif not client_id and not allow_mock:
        raise ValueError(
            f"OAuth provider '{provider}' is not configured; set client credentials or KNOWLY_OAUTH_ALLOW_MOCK=1"
        )
    elif not client_id and allow_mock and http_client is None:
        token_data = {
            "access_token": f"mock_{provider}_access_token",
            "refresh_token": f"mock_{provider}_refresh_token",
            "token_type": "Bearer",
            "expires_in": 3600,
        }
        account_label = f"student_{provider}@knowly.edu"
    else:
        # Live HTTPS exchange
        headers = {"Accept": "application/json"}
        if provider == "notion" and client_id and client_secret:
            # Notion uses Basic Auth for token endpoint
            basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
            headers["Authorization"] = f"Basic {basic}"

        payload = {
            "grant_type": "authorization_code",
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
        }

        client = http_client or httpx.Client(timeout=10.0)
        try:
            resp = client.post(cfg["token_url"], data=payload, headers=headers)
            if resp.status_code == 200:
                token_data = resp.json()

                # Attempt to fetch account label (email or username)
                access_tok = token_data.get("access_token")
                if access_tok and cfg.get("userinfo_url"):
                    u_headers = {
                        "Authorization": f"Bearer {access_tok}",
                        "Accept": "application/json",
                    }
                    if provider == "notion":
                        u_headers["Notion-Version"] = "2022-06-28"
                    u_resp = client.get(cfg["userinfo_url"], headers=u_headers)
                    if u_resp.status_code == 200:
                        u_info = u_resp.json()
                        account_label = (
                            u_info.get("email")
                            or u_info.get("login")
                            or u_info.get("name")
                            or account_label
                        )
            elif allow_mock:
                token_data = {
                    "access_token": f"mock_{provider}_access_token",
                    "refresh_token": f"mock_{provider}_refresh_token",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                }
                account_label = f"student_{provider}@knowly.edu"
            else:
                raise HTTPException(502, f"Failed to exchange code with {provider}")
        except HTTPException:
            raise
        except Exception as exc:
            # Fallback only when mock mode is explicitly enabled
            if allow_mock:
                token_data = {
                    "access_token": f"mock_{provider}_access_token",
                    "refresh_token": f"mock_{provider}_refresh_token",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                }
                account_label = f"student_{provider}@knowly.edu"
            else:
                raise HTTPException(502, f"OAuth provider error: {exc}") from exc
        finally:
            if not http_client:
                client.close()

    # Calculate token expiry timestamp
    expires_in = token_data.get("expires_in", 3600)
    token_data["token_expires_at"] = time.time() + float(expires_in)

    # Securely encrypt token data with AES-GCM
    ciphertext = encrypt(json.dumps(token_data))
    now_iso = datetime.now(timezone.utc).isoformat()

    account_id = str(uuid4())
    scopes_str = row["scopes"]

    # Upsert into auth_hub_accounts
    c.execute(
        "INSERT INTO auth_hub_accounts (id, user_id, provider, account_label, ciphertext, scopes, status, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, 'connected', ?, ?) "
        "ON CONFLICT(user_id, provider) DO UPDATE SET "
        "account_label=excluded.account_label, ciphertext=excluded.ciphertext, scopes=excluded.scopes, "
        "status='connected', updated_at=excluded.updated_at",
        (
            account_id,
            user_id,
            provider,
            account_label,
            ciphertext,
            scopes_str,
            now_iso,
            now_iso,
        ),
    )

    return {
        "status": "connected",
        "provider": provider,
        "account_label": account_label,
        "user_id": user_id,
        "updated_at": now_iso,
    }


def get_integration_token(c, user_id: str, provider: str) -> dict[str, Any] | None:
    """Internal secure helper for connectors to decrypt and use tokens in-memory.

    Never pass the output of this function to client endpoints or logs.
    """
    row = c.execute(
        "SELECT ciphertext, status FROM auth_hub_accounts WHERE user_id=? AND provider=?",
        (user_id, provider),
    ).fetchone()

    if not row or row["status"] != "connected":
        return None

    try:
        raw_json = decrypt(row["ciphertext"])
        return json.loads(raw_json)
    except Exception:
        return None


def list_user_integrations(c, user_id: str) -> list[dict[str, Any]]:
    """Returns a sanitized summary of available integrations and their connection statuses.

    Tokens are NEVER returned.
    """
    rows = c.execute(
        "SELECT provider, account_label, scopes, status, updated_at FROM auth_hub_accounts WHERE user_id=?",
        (user_id,),
    ).fetchall()
    by_provider = {r["provider"]: r for r in rows}

    result = []
    for p_key, p_cfg in PROVIDERS.items():
        row = by_provider.get(p_key)
        is_connected = bool(row and row["status"] == "connected")
        scopes = json.loads(row["scopes"]) if row and row["scopes"] else p_cfg["default_scopes"]
        result.append(
            {
                "provider": p_key,
                "name": p_cfg["name"],
                "description": p_cfg["description"],
                "icon": p_cfg["icon"],
                "status": "connected" if is_connected else "disconnected",
                "account_label": row["account_label"] if is_connected else None,
                "updated_at": row["updated_at"] if is_connected else None,
                "scopes": scopes,
            }
        )
    return result


def disconnect_user_integration(c, user_id: str, provider: str) -> dict[str, str]:
    """Securely wipes credentials and revokes user integration."""
    if provider not in PROVIDERS:
        raise HTTPException(400, f"Unknown provider: {provider}")

    c.execute(
        "DELETE FROM auth_hub_accounts WHERE user_id=? AND provider=?",
        (user_id, provider),
    )
    return {"status": "disconnected", "provider": provider}


def render_oauth_success_html(provider: str, account_label: str = "") -> str:
    """Renders a clean, academic Slate-800/Slate-50 confirmation page after OAuth authorization."""
    p_info = PROVIDERS.get(provider, {"name": provider.capitalize(), "icon": "🔗"})
    name = html.escape(str(p_info["name"]), quote=True)
    icon = html.escape(str(p_info["icon"]), quote=True)
    safe_label = html.escape(str(account_label or "Пользователь"), quote=True)

    return f"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Knowly — Интеграция подключена</title>
  <style>
    body {{
      margin: 0;
      padding: 32px 16px;
      background: #F8FAFC;
      color: #0F172A;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      display: flex;
      align-items: center;
      justify-content: center;
      min-height: 80vh;
    }}
    .card {{
      background: #FFFFFF;
      border: 1px solid #E2E8F0;
      border-radius: 16px;
      padding: 32px;
      max-width: 420px;
      text-align: center;
      box-shadow: 0 10px 25px -5px rgba(15, 23, 42, 0.08);
    }}
    .icon {{ font-size: 48px; margin-bottom: 16px; }}
    h1 {{ font-size: 20px; margin: 0 0 12px 0; color: #1E293B; }}
    p {{ font-size: 14px; color: #64748B; line-height: 1.5; margin: 0 0 24px 0; }}
    .badge {{
      display: inline-block;
      background: #ECFDF5;
      color: #059669;
      padding: 6px 14px;
      border-radius: 20px;
      font-weight: 600;
      font-size: 13px;
      margin-bottom: 20px;
    }}
    .btn {{
      display: inline-block;
      background: #1E293B;
      color: #FFFFFF;
      text-decoration: none;
      padding: 12px 24px;
      border-radius: 10px;
      font-weight: 600;
      font-size: 14px;
      transition: background .15s;
    }}
    .btn:hover {{ background: #0F172A; }}
  </style>
</head>
<body>
  <div class="card">
    <div class="icon">{icon}</div>
    <div class="badge">✅ Подключение успешно</div>
    <h1>{name} готов к работе</h1>
    <p>Аккаунт <b>{safe_label}</b> надёжно авторизован. Токены защищены шифрованием AES-GCM в Supabase Vault.<br><br>Вы можете закрыть это окно и вернуться в диалог Knowly.</p>
    <a href="https://t.me/" class="btn" onclick="window.close();">Вернуться в Telegram</a>
  </div>
</body>
</html>"""
