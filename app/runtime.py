"""Deployment boundaries and user privacy policy, shared by every AI adapter."""

import os
import platform
import shutil
import time
from urllib.parse import urlsplit

from fastapi import HTTPException

from app.db import db

MODES = ("local", "hybrid", "cloud")
LOCAL_PROVIDERS = ("ollama", "llamacpp")
CLOUD_PROVIDERS = ("groq", "gemini")
PURPOSES = ("chat", "extraction", "timetable", "study", "embedding", "voice_stt")


def deployment_mode():
    value = os.getenv("KNOWLY_MODE", "local")
    if value not in MODES:
        raise HTTPException(503, "Invalid KNOWLY_MODE")
    return value


def node_role():
    value = os.getenv("KNOWLY_NODE_ROLE", "server" if os.getenv("DATABASE_URL") else "device")
    if value not in ("device", "server"):
        raise HTTPException(503, "Invalid KNOWLY_NODE_ROLE")
    return value


def preferences(user):
    with db(read_only=True) as c:
        row = c.execute("SELECT * FROM runtime_preferences WHERE user_id=?", (user,)).fetchone()
    return (
        dict(row)
        if row
        else {
            "user_id": user,
            "mode": deployment_mode(),
            "age_group": "unknown",
            "country": "unknown",
        }
    )


def mode(user=None):
    ceiling = deployment_mode()
    if ceiling == "local" or os.getenv("KNOWLY_OFFLINE") == "1":
        return "local"
    return preferences(user)["mode"] if user else ceiling


def require_network(user=None):
    if mode(user) == "local":
        raise HTTPException(403, {"code": "OFFLINE_MODE", "detail": "External network is disabled"})


def choose_provider(user, requested="auto", purpose="chat"):
    if requested == "auto":
        requested = (
            os.getenv("KNOWLY_CLOUD_PROVIDER", "groq")
            if mode(user) == "cloud"
            else os.getenv("KNOWLY_LOCAL_PROVIDER", "ollama")
        )
    if requested not in LOCAL_PROVIDERS + CLOUD_PROVIDERS:
        raise HTTPException(422, "Unsupported AI provider")
    if requested in CLOUD_PROVIDERS:
        require_cloud_grant(user, requested, purpose)
    return requested


def require_cloud_grant(user, provider, purpose):
    require_network(user)
    if purpose not in PURPOSES:
        raise HTTPException(422, "Unknown AI purpose")
    check_provider_policy(user, provider)
    with db() as c:
        grant = c.execute(
            "SELECT 1 FROM cloud_grants WHERE user_id=? AND provider=? AND purpose=? AND expires_at>?",
            (user, provider, purpose, time.time()),
        ).fetchone()
    if not grant:
        raise HTTPException(
            403,
            {
                "code": "CLOUD_CONSENT_REQUIRED",
                "provider": provider,
                "purpose": purpose,
                "detail": "Explicit, expiring permission is required before sending content",
            },
        )


def check_provider_policy(user, provider):
    profile = preferences(user)
    if profile["age_group"] != "adult" or profile["country"] == "unknown":
        raise HTTPException(
            403,
            {
                "code": "CLOUD_PROFILE_REQUIRED",
                "detail": "Only configured adult cloud scenarios are currently supported",
            },
        )
    if provider == "gemini" and os.getenv("KNOWLY_GEMINI_ENABLED") != "1":
        raise HTTPException(403, {"code": "PROVIDER_DISABLED", "provider": "gemini"})
    if provider == "gemini" and profile["country"] == "RU":
        raise HTTPException(403, {"code": "PROVIDER_POLICY", "provider": "gemini"})


def loopback_url(value):
    """Local inference cannot be redirected to a LAN/cloud host or a metadata service."""
    try:
        url = urlsplit(value)
        valid = (
            url.scheme == "http"
            and url.hostname in ("127.0.0.1", "::1")
            and not url.username
            and not url.password
            and not url.query
            and not url.fragment
            and url.path in ("", "/")
            and url.port is not None
        )
    except ValueError:
        valid = False
    if not valid:
        raise HTTPException(503, "Local model URL must be an explicit loopback HTTP origin")
    return value.rstrip("/")


def hardware():
    # Availability hints, not a claim that a driver/model is working. No shell commands.
    ram = None
    if hasattr(os, "sysconf"):
        try:
            ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        except (OSError, ValueError):
            pass
    return {
        "os": platform.system(),
        "architecture": platform.machine(),
        "cpu_threads": os.cpu_count(),
        "ram_bytes": ram,
        "accelerator_hints": {
            "cuda_tool": bool(shutil.which("nvidia-smi")),
            "rocm_tool": bool(shutil.which("rocminfo")),
            "metal_candidate": platform.system() == "Darwin" and platform.machine() == "arm64",
        },
        "acceleration_verified": False,
        "note": "The installed inference runtime selects supported CPU/GPU backends; verify its logs.",
    }
