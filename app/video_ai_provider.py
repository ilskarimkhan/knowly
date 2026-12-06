"""app/video_ai_provider.py - Gemini Omni 1.2 Flash AI Video generation adapter."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app import ffmpeg_engine

_log = logging.getLogger("knowly.video_ai_provider")

OMNI_VIDEO_MODEL = "gemini-omni-1.2-flash"
MIN_OMNI_DURATION = 3
MAX_OMNI_DURATION = 15


@dataclass
class OmniClipResult:
    clip_path: Path
    interaction_id: str = ""
    duration_sec: int = 5
    resolution: str = "720p"
    aspect_ratio: str = "16:9"
    model: str = OMNI_VIDEO_MODEL


def sanitize_omni_error(err: Any) -> str:
    """Redacts API keys, OAuth tokens, and auth query params from Gemini errors."""
    msg = str(err or "")
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if key and len(key) >= 8:
        msg = msg.replace(key, "[REDACTED_KEY]")
    msg = re.sub(r"AIza[0-9A-Za-z_\-]{20,}", "[REDACTED_KEY]", msg)
    msg = re.sub(r"AQ\.[0-9A-Za-z_\-]{16,}", "[REDACTED_KEY]", msg)
    msg = re.sub(r"ya29\.[0-9A-Za-z_\-]+", "[REDACTED_TOKEN]", msg)
    msg = re.sub(r"Bearer\s+[A-Za-z0-9_\-\.]+", "Bearer [REDACTED_TOKEN]", msg, flags=re.IGNORECASE)
    msg = re.sub(
        r"([?&](?:key|api_key|apiKey|access_token|auth|signature)=)[^&\s\"'<>()]+",
        r"\1[REDACTED]",
        msg,
    )
    msg = re.sub(r"\s+", " ", msg).strip()
    return msg[:500]


def is_omni_video_available() -> bool:
    """Returns True when online, Gemini API key is configured, and google-genai SDK is present."""
    if os.getenv("KNOWLY_OFFLINE") == "1":
        return False
    if os.getenv("KNOWLY_ENABLE_OMNI_VIDEO", "1").strip() == "0":
        return False
    if not os.getenv("GEMINI_API_KEY", "").strip():
        return False
    try:
        import google.genai  # noqa: F401

        return True
    except Exception:
        return False


def _resolve_omni_params(duration_sec: float, width: int, height: int) -> tuple[int, str, str]:
    dur_int = max(MIN_OMNI_DURATION, min(MAX_OMNI_DURATION, int(round(float(duration_sec or 5)))))
    aspect_ratio = "9:16" if int(height) > int(width) else "16:9"
    resolution = "1080p" if max(int(width), int(height)) >= 1920 else "720p"
    return dur_int, aspect_ratio, resolution


def _upload_image_sync(client: Any, image_path: Path, timeout_sec: int = 60) -> tuple[str, str]:
    uploaded = client.files.upload(file=str(image_path))
    file_name = getattr(uploaded, "name", "")
    deadline = time.monotonic() + timeout_sec
    state_name = str(getattr(getattr(uploaded, "state", None), "name", "") or "").upper()
    while state_name and state_name == "PROCESSING" and time.monotonic() < deadline:
        time.sleep(1.5)
        uploaded = client.files.get(name=file_name)
        state_name = str(getattr(getattr(uploaded, "state", None), "name", "") or "").upper()
    if state_name and state_name == "FAILED":
        raise RuntimeError(f"Gemini Files upload failed for {image_path.name}")
    uri = str(getattr(uploaded, "uri", "") or "")
    mime = str(getattr(uploaded, "mime_type", "") or "image/png")
    return uri, mime


def _generate_omni_clip_sync(
    prompt: str,
    output_path: Path,
    *,
    duration_sec: float,
    width: int,
    height: int,
    first_frame_path: Path | None = None,
    previous_interaction_id: str | None = None,
    strip_audio: bool = True,
    timeout_sec: int = 300,
) -> OmniClipResult:
    from google import genai
    from google.genai import types

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured")

    dur_int, aspect_ratio, resolution = _resolve_omni_params(duration_sec, width, height)
    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=max(30, int(timeout_sec)) * 1000),
    )

    input_parts: list[dict[str, Any]] = []
    if first_frame_path and Path(first_frame_path).is_file():
        uri, mime = _upload_image_sync(client, Path(first_frame_path))
        input_parts.append({"type": "image", "uri": uri, "mime_type": mime})

    clean_prompt = str(prompt or "").strip() or "Educational smooth motion scene"
    if first_frame_path and "starting frame" not in clean_prompt.lower():
        clean_prompt = f"{clean_prompt.rstrip('.')}. Use this image as the starting frame."
    input_parts.append({"type": "text", "text": clean_prompt})

    create_kwargs: dict[str, Any] = {
        "model": OMNI_VIDEO_MODEL,
        "input": input_parts,
        "response_format": {
            "type": "video",
            "delivery": "uri",
            "aspect_ratio": aspect_ratio,
            "duration": f"{dur_int}s",
            "resolution": resolution,
        },
    }
    if previous_interaction_id:
        create_kwargs["previous_interaction_id"] = previous_interaction_id

    interaction = client.interactions.create(**create_kwargs)
    interaction_id = str(getattr(interaction, "id", "") or "")
    out_video = getattr(interaction, "output_video", None)
    video_uri = getattr(out_video, "uri", None) if out_video is not None else None
    if not video_uri:
        raise RuntimeError("Gemini Omni returned no output_video URI")

    video_bytes = client.files.download(file=video_uri)
    if not video_bytes:
        raise RuntimeError("Gemini Omni downloaded empty video payload")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if strip_audio:
        raw_tmp = output_path.with_name(f".omni_raw_{uuid.uuid4().hex[:8]}.mp4")
        raw_tmp.write_bytes(video_bytes)
        try:
            ffmpeg_engine.run_ffmpeg(["-i", str(raw_tmp), "-c:v", "copy", "-an", str(output_path)])
        finally:
            if raw_tmp.exists():
                try:
                    raw_tmp.unlink()
                except OSError:
                    pass
    else:
        output_path.write_bytes(video_bytes)

    return OmniClipResult(
        clip_path=output_path,
        interaction_id=interaction_id,
        duration_sec=dur_int,
        resolution=resolution,
        aspect_ratio=aspect_ratio,
    )


async def generate_omni_video_clip(
    prompt: str,
    output_path: str | Path,
    *,
    duration_sec: float = 5.0,
    width: int = 1280,
    height: int = 720,
    first_frame_path: Path | None = None,
    previous_interaction_id: str | None = None,
    strip_audio: bool = True,
    timeout_sec: int = 300,
) -> OmniClipResult | None:
    """Async wrapper generating a Gemini Omni clip, returning None on unavailability or failure."""
    if not is_omni_video_available():
        return None
    out = Path(output_path)
    try:
        return await asyncio.to_thread(
            _generate_omni_clip_sync,
            prompt,
            out,
            duration_sec=duration_sec,
            width=width,
            height=height,
            first_frame_path=first_frame_path,
            previous_interaction_id=previous_interaction_id,
            strip_audio=strip_audio,
            timeout_sec=timeout_sec,
        )
    except Exception as exc:
        _log.warning(
            "Gemini Omni clip generation failed (falling back): %s", sanitize_omni_error(exc)
        )
        return None


def create_omni_video_renderer(
    interaction_ids: dict[str, str] | None = None,
) -> Callable[..., Awaitable[Path | None]]:
    """Builds a VideoSceneRenderer-compatible callback that logs Omni interaction IDs."""

    async def _render(
        *,
        scene: Any,
        duration_sec: float,
        width: int,
        height: int,
        fps: int,
        work_dir: Path,
    ) -> Path | None:
        del fps
        scene_id = str(getattr(scene, "scene_id", "scene") or "scene")
        prompt = str(getattr(scene, "visual_prompt", "") or getattr(scene, "title", "")).strip()
        out_path = Path(work_dir) / f"{scene_id}_omni.mp4"
        res = await generate_omni_video_clip(
            prompt=prompt,
            output_path=out_path,
            duration_sec=duration_sec,
            width=width,
            height=height,
            strip_audio=True,
        )
        if res is None or not res.clip_path.is_file():
            return None
        if interaction_ids is not None and res.interaction_id:
            interaction_ids[scene_id] = res.interaction_id
        return res.clip_path

    return _render
