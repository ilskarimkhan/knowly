"""app/video_agent/asset_hunter.py - Autonomous $0 hunter for studio SFX, music, B-roll & Vision QA."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from dotenv import load_dotenv
from scipy.io import wavfile

from app import ffmpeg_engine
from app.video_agent.sfx_synth import (
    SAMPLE_RATE,
    compute_peak_offset_frames,
    ensure_default_music_track,
    generate_sfx_catalog,
    normalize_audio_dbfs,
)

load_dotenv()

_log = logging.getLogger("knowly.video_agent.asset_hunter")

_STUDIO_SFX_QUERIES = {
    "sub_impact": "deep bass hit impact cinematic",
    "air_whoosh": "cinematic whoosh transition soft",
    "ui_click": "soft mechanical click ui",
    "key_tick": "soft keyboard tick subtle",
    "riser": "cinematic riser swell subtle",
    "glass_chime": "subtle shimmer chime ambient",
}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:48] or "asset"


async def _freesound_download_best(
    query: str,
    *,
    is_music: bool,
    target_wav: Path,
) -> bool:
    api_key = os.getenv("FREESOUND_API_KEY", "").strip()
    if not api_key or os.getenv("KNOWLY_OFFLINE") == "1":
        return False
    dur_filter = "duration:[25 TO 120]" if is_music else "duration:[0.2 TO 3.0]"
    filter_expr = f'license:"Creative Commons 0" {dur_filter}'
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(18.0, connect=6.0)) as client:
            resp = await client.get(
                "https://freesound.org/apiv2/search/text/",
                params={
                    "query": query,
                    "filter": filter_expr,
                    "fields": "id,name,duration,previews",
                    "sort": "rating_desc",
                    "page_size": 3,
                    "token": api_key,
                },
            )
            resp.raise_for_status()
            results = resp.json().get("results") or []
            if not results:
                return False
            previews = results[0].get("previews") or {}
            dl_url = previews.get("preview-hq-mp3") or previews.get("preview-lq-mp3")
            if not dl_url:
                return False
            raw_dl = target_wav.with_suffix(".mp3")
            dl_resp = await client.get(dl_url)
            dl_resp.raise_for_status()
            raw_dl.write_bytes(dl_resp.content)

            target_wav.parent.mkdir(parents=True, exist_ok=True)
            ffmpeg_engine.run_ffmpeg(
                ["-i", str(raw_dl), "-ac", "2", "-ar", str(SAMPLE_RATE), str(target_wav)]
            )
            raw_dl.unlink(missing_ok=True)

            # Normalize strictly (-14 dBFS music, -6 dBFS SFX)
            sr, data = wavfile.read(str(target_wav))
            arr = data.astype(np.float64) / 32767.0
            normed = normalize_audio_dbfs(arr, -14.0 if is_music else -6.0)
            wavfile.write(
                str(target_wav), sr, (np.clip(normed, -0.98, 0.98) * 32767.0).astype(np.int16)
            )
            return target_wav.is_file()
    except Exception as exc:
        _log.debug("Freesound search skipped (%s): %s", query, exc)
        return False


async def prepare_studio_audio(
    public_dir: Path,
    *,
    music_vibe_query: str = "minimal electronic ambient modern tech",
    fps: int = 30,
) -> tuple[dict[str, dict[str, Any]], Path]:
    """Hunts real CC0 Freesound audio when key is set, else uses zero-hiss studio synth & score."""
    cache_sfx_dir = public_dir / "cache" / "sfx"
    cache_music_dir = public_dir / "cache" / "music"
    synth_sfx_dir = public_dir / "sfx"
    music_dir = public_dir / "music"

    if not os.getenv("FREESOUND_API_KEY"):
        _log.info(
            "[AssetHunter] FREESOUND_API_KEY не задан в .env — использую встроенный low-hiss SFX-синтезатор "
            "и многосекционный Launch-трек. Для скачивания живых студийных сэмплов добавь бесплатный "
            "FREESOUND_API_KEY в .env."
        )
        catalog = generate_sfx_catalog(synth_sfx_dir, fps=fps)
        # Check if user placed custom MP3/WAV in public/music/ first
        custom = sorted(
            p
            for p in music_dir.glob("*")
            if p.is_file()
            and p.suffix.lower() in (".mp3", ".wav", ".m4a")
            and p.name not in ("minimal_launch_pulse.wav", "modern_launch_score.wav")
        )
        music_path = custom[0] if custom else ensure_default_music_track(music_dir)
        return catalog, music_path

    # Live Freesound CC0 hunting with local disk cache
    catalog = generate_sfx_catalog(synth_sfx_dir, fps=fps)
    for key, query in _STUDIO_SFX_QUERIES.items():
        cached_wav = cache_sfx_dir / f"{key}.wav"
        if cached_wav.is_file() and cached_wav.stat().st_size > 4000:
            ok = True
        else:
            ok = await _freesound_download_best(query, is_music=False, target_wav=cached_wav)
        if ok:
            sr, data = wavfile.read(str(cached_wav))
            arr = data.astype(np.float64) / 32767.0
            catalog[key] = {
                "file": f"cache/sfx/{key}.wav",
                "peak_offset_frames": compute_peak_offset_frames(arr, fps=fps),
                "duration_sec": round(len(arr) / max(1, sr), 3),
            }

    cached_music = cache_music_dir / f"{_slug(music_vibe_query)}.wav"
    if cached_music.is_file() and cached_music.stat().st_size > 100_000:
        music_path = cached_music
    elif await _freesound_download_best(music_vibe_query, is_music=True, target_wav=cached_music):
        music_path = cached_music
    else:
        music_path = ensure_default_music_track(music_dir)

    return catalog, music_path


async def _search_pexels_media(query: str, *, aspect_ratio: str) -> list[dict[str, str]]:
    key = os.getenv("PEXELS_API_KEY", "").strip()
    if not key:
        return []
    orient = "portrait" if aspect_ratio == "9:16" else "landscape"
    out: list[dict[str, str]] = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(18.0, connect=6.0)) as client:
        rv = await client.get(
            "https://api.pexels.com/videos/search",
            headers={"Authorization": key},
            params={"query": query, "per_page": 3, "orientation": orient},
        )
        if rv.status_code == 200:
            for vid in (rv.json().get("videos") or [])[:3]:
                files = [
                    f for f in (vid.get("video_files") or []) if f.get("file_type") == "video/mp4"
                ]
                if files:
                    files.sort(key=lambda f: abs(int(f.get("width") or 0) - 1920))
                    out.append(
                        {
                            "id": f"pxv_{vid.get('id')}",
                            "url": files[0]["link"],
                            "kind": "video",
                            "ext": ".mp4",
                        }
                    )
    return out


async def _search_pixabay_media(query: str) -> list[dict[str, str]]:
    key = os.getenv("PIXABAY_API_KEY", "").strip()
    if not key:
        return []
    out: list[dict[str, str]] = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(18.0, connect=6.0)) as client:
        rv = await client.get(
            "https://pixabay.com/api/videos/",
            params={"key": key, "q": query, "per_page": 3, "safesearch": "true"},
        )
        if rv.status_code == 200:
            for hit in (rv.json().get("hits") or [])[:3]:
                vids = hit.get("videos") or {}
                chosen = vids.get("large") or vids.get("medium")
                if chosen and chosen.get("url"):
                    out.append(
                        {
                            "id": f"pbv_{hit.get('id')}",
                            "url": chosen["url"],
                            "kind": "video",
                            "ext": ".mp4",
                        }
                    )
    return out


async def _search_openverse_images(query: str, *, aspect_ratio: str) -> list[dict[str, str]]:
    """Zero-key editorial image search via Openverse API with strict resolution check."""
    out: list[dict[str, str]] = []
    ar_param = "tall" if aspect_ratio == "9:16" else "wide"
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(15.0, connect=6.0),
            headers={"User-Agent": "KnowlyVideoAgent/2.0"},
        ) as client:
            resp = await client.get(
                "https://api.openverse.org/v1/images/",
                params={"q": query, "page_size": 8, "aspect_ratio": ar_param},
            )
            if resp.status_code != 200:
                return []
            for item in resp.json().get("results") or []:
                url = str(item.get("url") or "")
                w = int(item.get("width") or 0)
                h = int(item.get("height") or 0)
                if (
                    not url.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
                    and "images." not in url.lower()
                ):
                    continue
                if max(w, h) < 900:
                    continue
                out.append(
                    {
                        "id": f"ov_{str(item.get('id') or '')[:10]}",
                        "url": url,
                        "kind": "image",
                        "ext": ".jpg",
                    }
                )
                if len(out) >= 3:
                    break
    except Exception as exc:
        _log.debug("Openverse image search failed (%s): %s", query, exc)
    return out


async def _vision_approve_media(frame_png: Path, query: str) -> bool:
    if os.getenv("KNOWLY_OFFLINE") == "1" or not os.getenv("GEMINI_API_KEY"):
        return True
    try:
        from app.ai_router import FreeAIRouter

        b64 = base64.b64encode(frame_png.read_bytes()).decode("ascii")
        router = FreeAIRouter()
        raw = await router.chat_or_code(
            prompt=(
                f"Art-direct this image/video-frame for an Apple/Anthropic/Linear product launch B-roll matching '{query}'. "
                f"Reject watermarks, overlaid text, clipart, cheesy smiling business stock, overexposed glare, or unrelated visuals. "
                f'Reply single-line JSON: {{"approve": true|false, "reason": "short"}}'
            ),
            system_prompt="You are a strict film colorist & art director filtering B-roll.",
            role="vision",
            image_b64=b64,
            json_mode=True,
            max_tokens=1024,
        )
        clean = raw.strip()
        f_b, l_b = clean.find("{"), clean.rfind("}")
        if f_b != -1 and l_b > f_b:
            clean = clean[f_b : l_b + 1]
        data = json.loads(clean, strict=False)
        return bool(data.get("approve", True))
    except Exception as exc:
        _log.debug("Vision filter skipped (%s): %s", query, exc)
        return True


async def hunt_broll_asset(
    query: str,
    *,
    public_dir: Path,
    aspect_ratio: str = "16:9",
    exclude_files: set[str] | None = None,
) -> dict[str, str] | None:
    """Finds, caches, and Vision-filters real HD video (Pexels/Pixabay) or editorial photo (Openverse)."""
    clean_q = str(query or "").strip()
    if not clean_q or os.getenv("KNOWLY_OFFLINE") == "1":
        return None

    broll_cache = public_dir / "cache" / "broll"
    broll_cache.mkdir(parents=True, exist_ok=True)
    slug_q = _slug(clean_q)
    excluded = exclude_files or set()

    # Check warm disk cache first (excluding already used media in the same timeline)
    for ext, kind in ((".mp4", "video"), (".jpg", "image"), (".png", "image")):
        for existing in sorted(broll_cache.glob(f"{slug_q}_*{ext}")):
            rel = f"cache/broll/{existing.name}"
            if existing.stat().st_size > 20_000 and rel not in excluded:
                return {"mediaType": kind, "mediaFile": rel}

    candidates: list[dict[str, str]] = []
    if os.getenv("PEXELS_API_KEY"):
        candidates.extend(await _search_pexels_media(clean_q, aspect_ratio=aspect_ratio))
    if not candidates and os.getenv("PIXABAY_API_KEY"):
        candidates.extend(await _search_pixabay_media(clean_q))
    if not candidates:
        candidates.extend(await _search_openverse_images(clean_q, aspect_ratio=aspect_ratio))

    if not candidates:
        return None

    for cand in candidates[:3]:
        target_path = broll_cache / f"{slug_q}_{cand['id']}{cand['ext']}"
        check_png = broll_cache / f"{slug_q}_{cand['id']}_chk.png"
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(30.0, connect=8.0),
                headers={"User-Agent": "KnowlyVideoAgent/2.0"},
                follow_redirects=True,
            ) as client:
                resp = await client.get(cand["url"])
                resp.raise_for_status()
                if len(resp.content) < 20_000:
                    continue
                target_path.write_bytes(resp.content)

            if cand["kind"] == "video":
                probe = ffmpeg_engine.probe_media(target_path)
                mid_s = max(0.2, (probe.duration_ms / 1000.0) * 0.5)
                ffmpeg_engine.run_ffmpeg(
                    [
                        "-ss",
                        f"{mid_s:.2f}",
                        "-i",
                        str(target_path),
                        "-frames:v",
                        "1",
                        "-q:v",
                        "3",
                        str(check_png),
                    ]
                )
            else:
                # Re-encode editorial photo safely to clean progressive JPG/PNG <= 2000px wide
                from PIL import Image

                with Image.open(target_path) as im:
                    rgb = im.convert("RGB")
                    if rgb.width < 800:
                        target_path.unlink(missing_ok=True)
                        continue
                    rgb.thumbnail((1920, 1920), Image.Resampling.LANCZOS)
                    rgb.save(check_png, format="PNG")
                    rgb.save(target_path, format="JPEG", quality=92)

            approved = await _vision_approve_media(check_png, clean_q)
            check_png.unlink(missing_ok=True)
            if approved:
                return {"mediaType": cand["kind"], "mediaFile": f"cache/broll/{target_path.name}"}
            target_path.unlink(missing_ok=True)
        except Exception as exc:
            _log.debug("B-roll candidate error (%s): %s", cand["id"], exc)
            check_png.unlink(missing_ok=True)
            target_path.unlink(missing_ok=True)

    return None
