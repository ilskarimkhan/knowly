"""app/video_agent/audio_vault.py - Freesound API v2 + Gemini Flash Audio Taste Gate + DSP arc slicing."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, find_peaks, sosfilt

from app import ffmpeg_engine
from app.video_agent.audio_engine import analyze_beat_map, compute_bar_frames
from app.video_agent.schemas import BeatMapSpec
from app.video_agent.sfx_synth import (
    compute_peak_offset_frames,
    ensure_default_music_track,
    generate_sfx_catalog,
)

_log = logging.getLogger("knowly.video_agent.audio_vault")

REPO_ROOT = Path(__file__).resolve().parents[2]
VAULT_DIR = REPO_ROOT / "assets_vault"
VAULT_SFX_DIR = VAULT_DIR / "sfx"
VAULT_MUSIC_DIR = VAULT_DIR / "music"
VAULT_INDEX_PATH = VAULT_DIR / "index.json"
AUDIO_QA_LOG_PATH = VAULT_DIR / "audio_qa_log.json"

FREESOUND_SEARCH_URL = "https://freesound.org/apiv2/search/text/"

# 4 restrained, studio-clean SFX layers (zero ringing bells, zero harsh white noise)
SFX_SPECS: dict[str, dict[str, Any]] = {
    "whoosh": {
        "filename": "whoosh.wav",
        "synth_source": "air_whoosh.wav",
        "query": "soft whoosh transition",
        "filter": 'license:"Creative Commons 0" duration:[0.2 TO 1.8]',
        "extra_af": "highpass=f=60,lowpass=f=1600",
        "loudnorm": "loudnorm=I=-12:TP=-9.0:LRA=6",
        "max_sec": "1.3",
    },
    "impact": {
        "filename": "impact.wav",
        "synth_source": "sub_impact.wav",
        "query": "deep sub bass thud hit",
        "filter": 'license:"Creative Commons 0" duration:[0.2 TO 2.2]',
        "extra_af": "highpass=f=35,lowpass=f=900",
        "loudnorm": "loudnorm=I=-8:TP=-5.0:LRA=6",
        "max_sec": "1.8",
    },
    "click": {
        "filename": "click.wav",
        "synth_source": "ui_click.wav",
        "query": "soft mechanical key tap",
        "filter": 'license:"Creative Commons 0" duration:[0.03 TO 0.6]',
        "extra_af": "highpass=f=120,lowpass=f=2200",
        "loudnorm": "loudnorm=I=-11:TP=-8.0:LRA=5",
        "max_sec": "0.18",
    },
    "riser": {
        "filename": "riser.wav",
        "synth_source": "riser.wav",
        "query": "smooth synth tension sweep",
        "filter": 'license:"Creative Commons 0" duration:[0.9 TO 3.5]',
        "extra_af": "highpass=f=80,lowpass=f=1800",
        "loudnorm": "loudnorm=I=-10:TP=-7.0:LRA=7",
        "max_sec": "1.9",
    },
}

MUSIC_BLACKLIST: tuple[str, ...] = (
    "dubstep",
    "wobble",
    "wub",
    "funk",
    "8bit",
    "8-bit",
    "chiptune",
    "game",
    "retro",
    "comedy",
    "cartoon",
    "acid",
    "horror",
    "drone",
    "scary",
    "dark ambient",
    "atonal",
    "experimental",
    "noise",
    "ufo",
    "creepy",
    "ominous",
    "cinematic pad",
    "soundscape",
    "vocal",
    "voice",
    "scream",
    "trap",
    "edm",
    "metal",
    "glitch",
    "[fx]",
    "sfx",
    "spooky",
    "ghost",
    "battle",
    "war",
    "cinematic soundtrack",
)

MUSIC_SPECS: dict[str, dict[str, Any]] = {
    "obsidian_minimal_tech.wav": {
        "vibe": "minimal_tech",
        "queries": [
            "minimal",
            "minimal beat",
            "tech groove",
            "techno loop",
        ],
        "filter": 'license:"Creative Commons 0" duration:[25 TO 120] tag:music',
    },
    "swiss_editorial_warm.wav": {
        "vibe": "editorial_warm",
        "queries": [
            "corporate",
            "lofi",
            "chill",
            "downtempo",
        ],
        "filter": 'license:"Creative Commons 0" duration:[25 TO 120] tag:music',
    },
    "kinetic_bold_groove.wav": {
        "vibe": "energetic_bold",
        "queries": [
            "upbeat",
            "synthwave",
            "electronic groove",
            "electro beat",
        ],
        "filter": 'license:"Creative Commons 0" duration:[25 TO 120] tag:music',
    },
    "studio_clean_pulse.wav": {
        "vibe": "minimal_tech",
        "queries": [
            "ambient",
            "minimal",
            "chill",
            "piano",
            "electronic",
        ],
        "filter": 'license:"Creative Commons 0" duration:[25 TO 120] tag:music',
    },
    "precision_mono_drive.wav": {
        "vibe": "cinematic",
        "queries": [
            "tech",
            "synth loop",
            "synthwave",
            "minimal beat",
        ],
        "filter": 'license:"Creative Commons 0" duration:[25 TO 120] tag:music',
    },
}

WORLD_TO_MUSIC_FILE: dict[str, str] = {
    "obsidian_cinema": "obsidian_minimal_tech.wav",
    "swiss_editorial": "swiss_editorial_warm.wav",
    "kinetic_bold": "kinetic_bold_groove.wav",
    "clean_studio_light": "studio_clean_pulse.wav",
    "precision_mono": "precision_mono_drive.wav",
}


def _wav_peak_offset_frames(wav_path: Path, fps: int = 30) -> int:
    try:
        _, arr = wavfile.read(str(wav_path))
        return compute_peak_offset_frames(arr.astype("float64"), fps=fps)
    except Exception:
        return 0


def load_vault_index(vault_dir: Path = VAULT_DIR) -> dict[str, Any]:
    index_path = vault_dir / "index.json"
    if index_path.exists():
        try:
            data = json.loads(index_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("sfx", {})
                data.setdefault("music", {})
                data.setdefault("broll", {})
                return data
        except Exception:
            pass
    return {"sfx": {}, "music": {}, "broll": {}}


def save_vault_index(data: dict[str, Any], vault_dir: Path = VAULT_DIR) -> None:
    vault_dir.mkdir(parents=True, exist_ok=True)
    index_path = vault_dir / "index.json"
    index_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _freesound_key() -> str:
    return os.getenv("FREESOUND_API_KEY", "").strip()


def _gemini_key() -> str:
    return os.getenv("GEMINI_API_KEY", "").strip()


def _is_offline() -> bool:
    return os.getenv("KNOWLY_OFFLINE", "").strip().lower() in ("1", "true", "yes")


def _preview_url(item: dict[str, Any]) -> str:
    previews = item.get("previews")
    if not isinstance(previews, dict):
        return ""
    for key in ("preview-hq-mp3", "preview-lq-mp3", "preview-hq-ogg", "preview-lq-ogg"):
        val = str(previews.get(key) or "").strip()
        if val.startswith("https://"):
            return val
    return ""


def _is_blacklisted_freesound_item(item: dict[str, Any]) -> bool:
    name = str(item.get("name") or "").lower()
    tags = " ".join(str(t) for t in (item.get("tags") or [])).lower()
    blob = f"{name} {tags}"
    return any(bad in blob for bad in MUSIC_BLACKLIST)


def is_rhythmic_launch_track(wav_path: Path, fps: int = 30) -> tuple[bool, float, float]:
    """DSP filter checking BPM (95-138) and onset density (>= 1.2 hits/sec)."""
    try:
        sr, data = wavfile.read(str(wav_path))
        arr = data.astype(np.float64)
        mono = np.mean(arr, axis=1) if arr.ndim == 2 else arr
        if len(mono) < sr * 8:
            return False, 0.0, 0.0
        mono = mono / (float(np.max(np.abs(mono))) + 1e-9)
        dur_sec = len(mono) / float(sr)

        sos = butter(3, [60.0, min(2200.0, sr * 0.45)], btype="bandpass", fs=sr, output="sos")
        perc = sosfilt(sos, mono)
        hop_sec = 0.01
        hop = max(1, int(sr * hop_sec))
        n_hops = len(perc) // hop
        if n_hops < 40:
            return False, 0.0, 0.0
        rms = np.sqrt(np.mean(perc[: n_hops * hop].reshape(n_hops, hop) ** 2, axis=1))
        onset = np.maximum(0.0, np.diff(rms, prepend=rms[0]))
        med = float(np.median(onset))
        p90 = float(np.percentile(onset, 90))
        prom = max(med * 2.4, p90 * 0.35, 1e-4)
        min_dist = int(0.18 / hop_sec)
        peaks, _ = find_peaks(onset, distance=max(1, min_dist), prominence=prom)
        beats_per_sec = round(len(peaks) / max(1.0, dur_sec), 2)

        bm = analyze_beat_map(wav_path, fps=fps)
        bpm = float(bm.bpm or 0.0)
        is_ok = (95.0 <= bpm <= 138.0) and (beats_per_sec >= 1.2)
        return is_ok, bpm, beats_per_sec
    except Exception as exc:
        _log.debug("is_rhythmic_launch_track failed on %s: %s", wav_path, exc)
        return False, 0.0, 0.0


def _is_clean_sfx_spectrum(wav_path: Path) -> bool:
    """Rejects harsh high-frequency ringing/hiss in SFX cues."""
    try:
        sr, data = wavfile.read(str(wav_path))
        arr = data.astype(np.float64)
        mono = np.mean(arr, axis=1) if arr.ndim == 2 else arr
        if len(mono) < 256:
            return False
        fft_mag = np.abs(np.fft.rfft(mono)) ** 2
        freqs = np.fft.rfftfreq(len(mono), 1.0 / sr)
        high_ratio = float(np.sum(fft_mag[freqs > 3800.0]) / (np.sum(fft_mag) + 1e-9))
        return high_ratio < 0.06
    except Exception:
        return True


def slice_track_with_arc(wav_path: Path, target_sec: float = 34.0) -> None:
    """Finds the best energy-developing segment with climax at ~40%, 0.3s breath dip, and fade-out."""
    try:
        sr, data = wavfile.read(str(wav_path))
        arr = data.astype(np.float64)
        mono = np.mean(arr, axis=1) if arr.ndim == 2 else arr
        dur_sec = len(mono) / float(sr)
        if dur_sec <= target_sec + 4.0:
            return
        # Scan 1s RMS curve to pick window peaking near 35-45%
        sec_rms = [
            float(np.sqrt(np.mean(mono[s * sr : (s + 1) * sr] ** 2))) for s in range(int(dur_sec))
        ]
        win_len = int(target_sec)
        best_start = 0
        best_score = -1.0
        for start_s in range(0, max(1, len(sec_rms) - win_len)):
            seg = sec_rms[start_s : start_s + win_len]
            early = float(np.mean(seg[: max(2, int(win_len * 0.25))])) + 1e-6
            mid = float(np.mean(seg[int(win_len * 0.35) : int(win_len * 0.65)]))
            score = mid / early + mid * 0.5
            if score > best_score:
                best_score = score
                best_start = start_s

        out_path = wav_path.with_suffix(".arc.wav")
        dip_t = max(2.0, round(target_sec * 0.34, 2))
        fade_out_t = max(1.0, round(target_sec - 1.2, 2))
        af = (
            f"volume='if(between(t,{dip_t},{dip_t + 0.30:.2f}),0.78,1.0)':eval=frame,"
            f"afade=t=in:st=0:d=0.15,"
            f"afade=t=out:st={fade_out_t}:d=1.2"
        )
        res = ffmpeg_engine.run_ffmpeg(
            [
                "-ss",
                f"{best_start}",
                "-i",
                str(wav_path),
                "-t",
                f"{target_sec:.2f}",
                "-af",
                af,
                "-ar",
                "44100",
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                str(out_path),
            ]
        )
        if res.returncode == 0 and out_path.exists() and out_path.stat().st_size > 8192:
            shutil.move(str(out_path), str(wav_path))
        else:
            out_path.unlink(missing_ok=True)
    except Exception as exc:
        _log.debug("slice_track_with_arc skipped for %s: %s", wav_path, exc)


def _gemini_audio_models() -> list[str]:
    from app.ai_models import get_gemini_audio_models

    return get_gemini_audio_models()


async def _call_gemini_audio_json(
    mp3_bytes: bytes,
    prompt: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any] | None:
    """Calls Gemini Flash audio QA with 429/503 exponential backoff and shared cooldown updates."""
    api_key = _gemini_key()
    if _is_offline() or not api_key:
        return None
    from app.ai_router import _parse_retry_after, get_ai_router

    b64_audio = base64.b64encode(mp3_bytes).decode("ascii")
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": "audio/mp3", "data": b64_audio}},
                ]
            }
        ],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.1,
        },
    }
    own_client = client is None
    http = client or httpx.AsyncClient(timeout=30.0)
    router = get_ai_router()
    try:
        for model in _gemini_audio_models():
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            for attempt in range(3):
                try:
                    resp = await http.post(url, json=payload)
                    if resp.status_code == 429:
                        router.mark_provider_cooldown(
                            f"Google AI Studio:{model}",
                            status_code=429,
                            retry_after_sec=_parse_retry_after(resp),
                        )
                        if attempt < 2:
                            await asyncio.sleep(1.5 * (2**attempt))
                            continue
                        break
                    if resp.status_code == 503:
                        if attempt < 2:
                            await asyncio.sleep(1.5 * (2**attempt))
                            continue
                        break
                    if resp.status_code != 200:
                        break
                    body = resp.json()
                    parts = (
                        ((body.get("candidates") or [{}])[0].get("content") or {}).get("parts")
                    ) or []
                    text = "".join(str(p.get("text") or "") for p in parts).strip()
                    m = re.search(r"\{.*\}", text, re.DOTALL)
                    if not m:
                        break
                    parsed = json.loads(m.group(0))
                    if isinstance(parsed, dict):
                        parsed["_model"] = model
                        return parsed
                except Exception as exc:
                    _log.debug("Gemini Audio QA error (%s, attempt=%s): %s", model, attempt, exc)
                    if attempt < 2:
                        await asyncio.sleep(1.0)
                    else:
                        break
    finally:
        if own_client:
            await http.aclose()
    return None


def _encode_audio_snippet_mp3(
    wav_path: Path, *, start_sec: float = 0.0, max_sec: float = 12.0
) -> bytes | None:
    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
        snip_mp3 = Path(tmp.name)
    try:
        args = [
            "-ss",
            f"{max(0.0, start_sec):.2f}",
            "-i",
            str(wav_path),
            "-t",
            f"{max_sec:.2f}",
            "-ac",
            "1",
            "-ar",
            "24000",
            "-b:a",
            "64k",
            str(snip_mp3),
        ]
        res = ffmpeg_engine.run_ffmpeg(args)
        if res.returncode != 0 or not snip_mp3.exists() or snip_mp3.stat().st_size < 512:
            return None
        return snip_mp3.read_bytes()
    finally:
        snip_mp3.unlink(missing_ok=True)


async def evaluate_track_with_gemini_audio(
    wav_path: Path,
    *,
    client: httpx.AsyncClient | None = None,
    track_name: str = "",
) -> dict[str, Any]:
    """Extracts a 12s mid-track MP3 and runs Gemini Flash multimodal Audio Taste QA."""
    api_key = _gemini_key()
    if _is_offline() or not api_key:
        return {
            "approved": True,
            "score_1_10": 8,
            "vibe": "minimal_tech",
            "reason": "Offline/no-key bypass",
            "evaluated": False,
        }

    try:
        sr, data = wavfile.read(str(wav_path))
        dur_sec = len(data) / max(1.0, float(sr))
        mid_start = max(0.0, round(dur_sec * 0.5 - 6.0, 2))
        mp3_bytes = _encode_audio_snippet_mp3(wav_path, start_sec=mid_start, max_sec=12.0)
        if not mp3_bytes:
            return {
                "approved": False,
                "score_1_10": 1,
                "vibe": "minimal_tech",
                "reason": "snippet extract failed",
            }

        prompt = (
            "Evaluate this soundtrack strictly for a minimalist Apple / Anthropic / Linear Product Launch video. "
            "Strictly REJECT (`approved: false`) if you hear ANY of: vocals, voice, singing, vocal chops, rap, "
            "dubstep/wobble synths, 8-bit/chiptune/comedy vibe, horror drones, harsh dissonances, or chaotic noise. "
            "Approve (`approved: true`, score >= 8) ONLY clean modern instrumental music with steady rhythm. "
            'Return strict JSON: {"approved": bool, "has_vocals": bool, "score_1_10": int, '
            '"vibe": "minimal_tech|editorial_warm|energetic_bold|cinematic", "reason": "short"}'
        )
        parsed = await _call_gemini_audio_json(mp3_bytes, prompt, client=client)
        if parsed is not None:
            has_vocals = bool(parsed.get("has_vocals", False))
            approved = bool(parsed.get("approved", False)) and not has_vocals
            return {
                "approved": approved,
                "has_vocals": has_vocals,
                "score_1_10": int(parsed.get("score_1_10") or 0),
                "vibe": str(parsed.get("vibe") or "minimal_tech"),
                "reason": str(parsed.get("reason") or ""),
                "model": str(parsed.get("_model") or ""),
                "track_name": track_name,
                "evaluated": True,
            }
        return {
            "approved": False,
            "has_vocals": False,
            "score_1_10": 0,
            "vibe": "minimal_tech",
            "reason": "Gemini Audio QA unavailable/rate-limited",
            "evaluated": False,
        }
    except Exception as exc:
        return {
            "approved": False,
            "score_1_10": 1,
            "vibe": "minimal_tech",
            "reason": f"Audio QA error: {exc}",
        }


async def _search_freesound_candidates(
    query: str,
    filter_expr: str,
    *,
    api_key: str,
    client: httpx.AsyncClient,
    page_size: int = 12,
    apply_music_blacklist: bool = False,
    sort: str | None = None,
) -> list[tuple[str, dict[str, Any]]]:
    headers = {"Authorization": f"Token {api_key}"}
    params: dict[str, Any] = {
        "query": query,
        "filter": filter_expr,
        "fields": "id,name,duration,tags,previews,license",
        "page_size": page_size,
    }
    if sort:
        params["sort"] = sort
    resp = await client.get(FREESOUND_SEARCH_URL, params=params, headers=headers)
    if resp.status_code != 200:
        _log.warning("Freesound search HTTP %s for %r", resp.status_code, query)
        return []
    results = (resp.json() or {}).get("results") or []
    out: list[tuple[str, dict[str, Any]]] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        if apply_music_blacklist and _is_blacklisted_freesound_item(item):
            continue
        url = _preview_url(item)
        if url:
            out.append((url, item))
    return out


async def _download_and_normalize_audio(
    url: str,
    dest_wav: Path,
    *,
    is_sfx: bool,
    client: httpx.AsyncClient,
    extra_af: str = "",
    loudnorm_expr: str = "",
    max_sec: str = "3.0",
    fast_preview: bool = False,
) -> bool:
    dest_wav.parent.mkdir(parents=True, exist_ok=True)
    resp = await client.get(url, follow_redirects=True)
    if resp.status_code != 200 or len(resp.content) < 1024:
        return False

    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
        tmp.write(resp.content)
        tmp_src = Path(tmp.name)

    try:
        if is_sfx:
            filters = [
                "silenceremove=start_periods=1:start_duration=0.02:start_threshold=-45dB",
            ]
            if extra_af:
                filters.append(extra_af)
            filters.append(loudnorm_expr or "loudnorm=I=-11:TP=-8.0:LRA=6")
            args = [
                "-i",
                str(tmp_src),
                "-t",
                max_sec,
                "-af",
                ",".join(filters),
                "-ar",
                "44100",
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                str(dest_wav),
            ]
        elif fast_preview:
            args = [
                "-i",
                str(tmp_src),
                "-ar",
                "44100",
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                str(dest_wav),
            ]
        else:
            args = [
                "-i",
                str(tmp_src),
                "-af",
                "loudnorm=I=-14:TP=-1.5:LRA=11",
                "-ar",
                "44100",
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                str(dest_wav),
            ]
        res = ffmpeg_engine.run_ffmpeg(args)
        if res.returncode != 0 or not dest_wav.exists() or dest_wav.stat().st_size < 1024:
            return False
        return True
    except Exception:
        return False
    finally:
        tmp_src.unlink(missing_ok=True)


async def ensure_vault_sfx_catalog(
    *,
    vault_dir: Path = VAULT_DIR,
    fps: int = 30,
    force_refresh: bool = False,
) -> dict[str, dict[str, Any]]:
    """Ensures 4 restrained clean SFX cues exist in assets_vault/sfx."""
    sfx_dir = vault_dir / "sfx"
    sfx_dir.mkdir(parents=True, exist_ok=True)
    index = load_vault_index(vault_dir)
    sfx_index: dict[str, dict[str, Any]] = {} if force_refresh else dict(index.get("sfx") or {})

    api_key = _freesound_key()
    offline = _is_offline()
    synth_meta: dict[str, dict[str, Any]] | None = None
    out: dict[str, dict[str, Any]] = {}

    async with httpx.AsyncClient(timeout=20.0) as client:
        for cue, spec in SFX_SPECS.items():
            filename = str(spec["filename"])
            dest = sfx_dir / filename
            cached = sfx_index.get(cue) or {}
            source = str(cached.get("source") or "")
            should_use_cache = (
                not force_refresh
                and dest.exists()
                and dest.stat().st_size > 1024
                and _is_clean_sfx_spectrum(dest)
                and (source == "freesound" or not api_key or offline)
            )
            if should_use_cache:
                peak_frames = int(
                    cached.get("peak_offset_frames") or _wav_peak_offset_frames(dest, fps=fps)
                )
                out[cue] = {
                    "file": f"sfx/{filename}",
                    "path": str(dest),
                    "peak_offset_frames": peak_frames,
                    "source": source or "vault",
                    "freesound_id": cached.get("freesound_id"),
                }
                continue

            fetched = False
            freesound_id = None
            freesound_name = ""
            if api_key and not offline:
                try:
                    cands = await _search_freesound_candidates(
                        str(spec["query"]),
                        str(spec["filter"]),
                        api_key=api_key,
                        client=client,
                        page_size=6,
                    )
                    for preview_url, item in cands[:3]:
                        ok = await _download_and_normalize_audio(
                            preview_url,
                            dest,
                            is_sfx=True,
                            client=client,
                            extra_af=str(spec.get("extra_af") or ""),
                            loudnorm_expr=str(spec.get("loudnorm") or ""),
                            max_sec=str(spec.get("max_sec") or "1.8"),
                        )
                        if ok and _is_clean_sfx_spectrum(dest):
                            fetched = True
                            freesound_id = item.get("id")
                            freesound_name = str(item.get("name") or "")
                            break
                except Exception as exc:
                    _log.warning("Freesound SFX failed for %s: %s", cue, exc)

            if not fetched:
                if synth_meta is None:
                    with tempfile.TemporaryDirectory() as tmp_d:
                        synth_dir = Path(tmp_d)
                        synth_meta = generate_sfx_catalog(synth_dir, fps=fps)
                        for s_spec in SFX_SPECS.values():
                            s_file = synth_dir / str(s_spec["synth_source"])
                            t_file = sfx_dir / str(s_spec["filename"])
                            if s_file.exists() and (force_refresh or not t_file.exists()):
                                shutil.copy2(s_file, t_file)
                source = "synth_fallback"
            else:
                source = "freesound"

            peak_frames = _wav_peak_offset_frames(dest, fps=fps)
            entry = {
                "file": f"sfx/{filename}",
                "path": str(dest),
                "peak_offset_frames": peak_frames,
                "source": source,
                "freesound_id": freesound_id,
                "freesound_name": freesound_name,
                "updated_at": time.time(),
            }
            sfx_index[cue] = entry
            out[cue] = entry

    index["sfx"] = sfx_index
    save_vault_index(index, vault_dir)
    return out


async def ensure_vault_music_catalog(
    *,
    vault_dir: Path = VAULT_DIR,
    fps: int = 30,
    force_refresh: bool = False,
) -> dict[str, dict[str, Any]]:
    """Fills 5 music tracks screened by BPM/onset DSP AND Gemini Flash multimodal Audio QA (>=8/10)."""
    music_dir = vault_dir / "music"
    music_dir.mkdir(parents=True, exist_ok=True)
    index = load_vault_index(vault_dir)
    music_index: dict[str, dict[str, Any]] = {} if force_refresh else dict(index.get("music") or {})

    api_key = _freesound_key()
    offline = _is_offline()
    qa_log_path = vault_dir / "audio_qa_log.json"
    qa_log: list[dict[str, Any]] = []
    if not force_refresh and qa_log_path.is_file():
        try:
            loaded_log = json.loads(qa_log_path.read_text(encoding="utf-8"))
            if isinstance(loaded_log, list):
                qa_log = loaded_log
        except Exception:
            pass
    seen_freesound_ids: set[int] = {
        int(v["freesound_id"])
        for v in music_index.values()
        if isinstance(v, dict) and v.get("freesound_id")
    }
    out: dict[str, dict[str, Any]] = {}
    for k, v in music_index.items():
        if (
            isinstance(v, dict)
            and v.get("source") in ("user_local", "user_mp3")
            and Path(str(v.get("path") or "")).is_file()
        ):
            out[k] = v

    async with httpx.AsyncClient(timeout=35.0) as client:
        for slot_idx, (filename, spec) in enumerate(MUSIC_SPECS.items()):
            dest = music_dir / filename
            cached = music_index.get(filename) or {}
            source = str(cached.get("source") or "")
            cached_score = int(cached.get("audio_qa_score") or 0)
            cached_approved = bool(cached.get("audio_qa_approved", False))
            cached_rhythmic = False
            cached_bpm = float(cached.get("bpm") or 0.0)
            cached_bps = float(cached.get("beats_per_sec") or 0.0)
            if not force_refresh and dest.exists() and dest.stat().st_size > 8192:
                cached_rhythmic, cached_bpm, cached_bps = is_rhythmic_launch_track(dest, fps=fps)

            should_use_cache = (
                not force_refresh
                and dest.exists()
                and dest.stat().st_size > 8192
                and cached_rhythmic
                and (
                    source == "user_local"
                    or (source == "freesound" and cached_approved and cached_score >= 8)
                    or not api_key
                    or offline
                )
            )
            if should_use_cache:
                if cached.get("freesound_id"):
                    seen_freesound_ids.add(int(cached["freesound_id"]))
                cached["bpm"] = cached_bpm
                cached["beats_per_sec"] = cached_bps
                cached["rhythmic_ok"] = True
                music_index[filename] = cached
                out[filename] = cached
                continue

            fetched = False
            freesound_id = None
            freesound_name = ""
            qa_score = 0
            qa_vibe = str(spec["vibe"])
            qa_reason = ""
            chosen_bpm = 120.0
            chosen_bps = 2.0

            if api_key and not offline:
                qa_checks_for_slot = 0
                for q in list(spec.get("queries") or []):
                    if fetched or qa_checks_for_slot >= 8:
                        break
                    try:
                        cands = await _search_freesound_candidates(
                            q,
                            str(spec["filter"]),
                            api_key=api_key,
                            client=client,
                            page_size=12,
                            apply_music_blacklist=True,
                            sort="downloads_desc",
                        )
                    except Exception as exc:
                        _log.warning(
                            "Freesound music search failed (%s / %s): %s", filename, q, exc
                        )
                        continue

                    for preview_url, item in cands:
                        if qa_checks_for_slot >= 8:
                            break
                        fid = int(item.get("id") or 0)
                        fname = str(item.get("name") or "")
                        if fid and fid in seen_freesound_ids:
                            continue
                        if fid:
                            seen_freesound_ids.add(fid)
                        tmp_dest = music_dir / f".cand_{filename}"
                        try:
                            ok = await _download_and_normalize_audio(
                                preview_url,
                                tmp_dest,
                                is_sfx=False,
                                client=client,
                                fast_preview=True,
                            )
                            if not ok:
                                tmp_dest.unlink(missing_ok=True)
                                continue
                            r_ok, r_bpm, r_bps = is_rhythmic_launch_track(tmp_dest, fps=fps)
                            if not r_ok:
                                qa_log.append(
                                    {
                                        "slot": filename,
                                        "freesound_id": fid,
                                        "name": fname,
                                        "approved": False,
                                        "score_1_10": 0,
                                        "stage": "dsp_filter",
                                        "reason": f"Failed DSP filter (bpm={r_bpm}, bps={r_bps})",
                                    }
                                )
                                tmp_dest.unlink(missing_ok=True)
                                continue

                            # Gemini Flash Audio Taste Gate
                            qa_checks_for_slot += 1
                            qa_res = await evaluate_track_with_gemini_audio(
                                tmp_dest,
                                client=client,
                                track_name=fname,
                            )
                            qa_score = int(qa_res.get("score_1_10") or 0)
                            approved = bool(qa_res.get("approved", False)) and qa_score >= 8
                            qa_log.append(
                                {
                                    "slot": filename,
                                    "freesound_id": fid,
                                    "name": fname,
                                    "bpm": r_bpm,
                                    "beats_per_sec": r_bps,
                                    "approved": approved,
                                    "score_1_10": qa_score,
                                    "vibe": qa_res.get("vibe"),
                                    "reason": qa_res.get("reason"),
                                    "stage": "gemini_audio_qa",
                                }
                            )
                            if not approved:
                                tmp_dest.unlink(missing_ok=True)
                                continue

                            norm_dest = music_dir / f".norm_{filename}"
                            n_res = ffmpeg_engine.run_ffmpeg(
                                [
                                    "-i",
                                    str(tmp_dest),
                                    "-af",
                                    "loudnorm=I=-14:TP=-1.5:LRA=11",
                                    "-ar",
                                    "44100",
                                    "-ac",
                                    "2",
                                    "-c:a",
                                    "pcm_s16le",
                                    str(norm_dest),
                                ]
                            )
                            if (
                                n_res.returncode == 0
                                and norm_dest.exists()
                                and norm_dest.stat().st_size > 8192
                            ):
                                shutil.move(str(norm_dest), str(tmp_dest))
                            else:
                                norm_dest.unlink(missing_ok=True)

                            slice_track_with_arc(tmp_dest, target_sec=34.0)
                            shutil.move(str(tmp_dest), str(dest))
                            fetched = True
                            freesound_id = fid
                            freesound_name = fname
                            qa_vibe = str(qa_res.get("vibe") or spec["vibe"])
                            qa_reason = str(qa_res.get("reason") or "")
                            chosen_bpm = r_bpm
                            chosen_bps = r_bps
                            break
                        except Exception as exc:
                            tmp_dest.unlink(missing_ok=True)
                            _log.debug("Audio QA candidate failed (%s): %s", fname, exc)

            if not fetched:
                # Generate clean musical synth track at slot-distinct tempo (so tracks stay distinct even in fallback)
                slot_bpms = [118.0, 108.0, 126.0, 114.0, 122.0]
                ensure_default_music_track(
                    music_dir,
                    filename=filename,
                    bpm=slot_bpms[slot_idx % len(slot_bpms)],
                )
                source = "synth_fallback"
                _, chosen_bpm, chosen_bps = is_rhythmic_launch_track(dest, fps=fps)
                qa_score = 8
                qa_reason = "Clean synthesized multi-section groove fallback"
            else:
                source = "freesound"

            beat_map = analyze_beat_map(dest, fps=fps)
            entry = {
                "file": f"music/{filename}",
                "path": str(dest),
                "vibe": qa_vibe,
                "source": source,
                "freesound_id": freesound_id,
                "freesound_name": freesound_name,
                "audio_qa_approved": True,
                "audio_qa_score": qa_score,
                "audio_qa_reason": qa_reason,
                "bpm": chosen_bpm or beat_map.bpm,
                "beats_per_sec": chosen_bps,
                "rhythmic_ok": True,
                "dropFrame": beat_map.dropFrame,
                "beatFrames": beat_map.beatFrames,
                "updated_at": time.time(),
            }
            music_index[filename] = entry
            out[filename] = entry
            index["music"] = music_index
            save_vault_index(index, vault_dir)
            if qa_log or force_refresh:
                (vault_dir / "audio_qa_log.json").write_text(
                    json.dumps(qa_log, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )

    return out


LAUNCH_CLEAN_SFX_CATEGORIES = ("soft_whoosh", "clean_sub", "ui_click", "gentle_rise")

_SFX_GARBAGE_NAME_RX = re.compile(
    r"(?i)(ufo|speeder|laser|blaster|robot|cease_fire|firecracker|slam|retro|magic|"
    r"respawn|303|stormy|swarmy|splok|sploop|ploppy|hurt|cher_effect|low_blow|chord_nordic|crystal)"
)


def _wav_duration_sec(wav_path: Path) -> float:
    try:
        sr, arr = wavfile.read(str(wav_path))
        return round(len(arr) / max(1.0, float(sr)), 3)
    except Exception:
        return 0.0


def _sfx_category_filter_expr(category: str, max_dur: float) -> list[str]:
    if category == "soft_whoosh":
        return [
            "silenceremove=start_periods=1:start_duration=0.01:start_threshold=-46dB",
            "highpass=f=60",
            "lowpass=f=2200",
            "loudnorm=I=-12:TP=-6.0:LRA=6",
            f"afade=t=out:st={max(0.12, max_dur - 0.08):.2f}:d=0.08",
        ]
    if category == "clean_sub":
        return [
            "silenceremove=start_periods=1:start_duration=0.01:start_threshold=-46dB",
            "highpass=f=32",
            "lowpass=f=420",
            "loudnorm=I=-10:TP=-5.0:LRA=6",
            f"afade=t=out:st={max(0.06, max_dur - 0.06):.2f}:d=0.06",
        ]
    if category == "ui_click":
        return [
            "silenceremove=start_periods=1:start_duration=0.005:start_threshold=-46dB",
            "highpass=f=140",
            "lowpass=f=2400",
            "loudnorm=I=-12:TP=-7.0:LRA=5",
            f"afade=t=out:st={max(0.02, max_dur - 0.025):.2f}:d=0.025",
        ]
    return [
        "silenceremove=start_periods=1:start_duration=0.01:start_threshold=-48dB",
        "highpass=f=70",
        "lowpass=f=1900",
        "loudnorm=I=-12:TP=-6.0:LRA=6",
        "afade=t=in:st=0:d=0.08",
        f"afade=t=out:st={max(0.30, max_dur - 0.08):.2f}:d=0.08",
    ]


async def _evaluate_sfx_with_gemini_audio(
    wav_path: Path,
    *,
    filename: str,
    dur_sec: float,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Uses Gemini Flash Audio QA to reject trailer/sci-fi/horror SFX and classify clean minimal cues."""
    if _SFX_GARBAGE_NAME_RX.search(filename):
        return {
            "approved": False,
            "category": "reject",
            "reason": "Rejected by strict launch_clean name filter (sci-fi/horror/trailer FX)",
            "evaluated": True,
        }
    api_key = _gemini_key()
    if _is_offline() or not api_key:
        low = filename.lower()
        if "whoosh" in low or "flyby" in low or "swish" in low:
            cat = "soft_whoosh"
        elif "sub" in low or "impact" in low:
            cat = "clean_sub"
        elif "riser" in low or "rise" in low:
            cat = "gentle_rise"
        elif "click" in low or "shutter" in low or "tap" in low:
            cat = "ui_click"
        else:
            return {
                "approved": False,
                "category": "reject",
                "reason": "Offline unmatched",
                "evaluated": False,
            }
        return {
            "approved": True,
            "category": cat,
            "reason": "Offline studio clean cue",
            "evaluated": False,
        }

    mp3_bytes = _encode_audio_snippet_mp3(
        wav_path, start_sec=0.0, max_sec=min(2.5, max(0.3, dur_sec))
    )
    if not mp3_bytes:
        return {
            "approved": False,
            "category": "reject",
            "reason": "Failed MP3 snippet encode",
            "evaluated": False,
        }

    prompt = (
        f"Evaluate this short sound effect (`{filename}`, {dur_sec:.2f}s) for an Apple / Anthropic / Linear style minimalist Product Launch video. "
        "STRICTLY REJECT (`approved: false`, `category: 'reject'`) if it sounds like ANY of: sci-fi blaster/laser/UFO, robotic screech, "
        "horror/movie-trailer braam, explosive slam, glitch/buzz, retro 8-bit/303 synth, comic pop/boing, harsh alarm, or loud metallic bell. "
        "APPROVE (`approved: true`) ONLY ultra-clean minimalist studio UI/motion sounds and assign exact category: "
        "- `soft_whoosh`: airy clean swipe/whoosh without harsh hiss\n"
        "- `clean_sub`: deep dry clean sub-bass thud without metallic ring\n"
        "- `ui_click`: crisp dry tactile tap / shutter / micro click\n"
        "- `gentle_rise`: smooth subtle tension swell without screechy resonance\n"
        'Return strict JSON: {"approved": bool, "category": "soft_whoosh|clean_sub|ui_click|gentle_rise|reject", "reason": "short"}'
    )
    parsed = await _call_gemini_audio_json(mp3_bytes, prompt, client=client)
    if not parsed:
        return {
            "approved": False,
            "category": "reject",
            "reason": "Gemini Audio QA unavailable",
            "evaluated": False,
        }
    cat = str(parsed.get("category") or "reject").strip()
    approved = bool(parsed.get("approved", False)) and cat in LAUNCH_CLEAN_SFX_CATEGORIES
    return {
        "approved": approved,
        "category": cat if approved else "reject",
        "reason": str(parsed.get("reason") or ""),
        "evaluated": True,
    }


async def audit_sfx_vault_launch_clean(
    *,
    vault_dir: Path = VAULT_DIR,
    fps: int = 30,
) -> dict[str, Any]:
    """Audits every SFX in assets_vault/sfx/, discards trailer/sci-fi garbage, builds launch_clean pools."""
    import hashlib

    sfx_dir = vault_dir / "sfx"
    clean_root = sfx_dir / "launch_clean"
    if clean_root.exists():
        shutil.rmtree(clean_root, ignore_errors=True)
    for cat in LAUNCH_CLEAN_SFX_CATEGORIES:
        (clean_root / cat).mkdir(parents=True, exist_ok=True)

    candidates = sorted(
        p for p in sfx_dir.rglob("*.wav") if p.is_file() and "launch_clean" not in p.parts
    )
    seen_hashes: set[str] = set()
    pools: dict[str, list[dict[str, Any]]] = {c: [] for c in LAUNCH_CLEAN_SFX_CATEGORIES}
    audit_items: list[dict[str, Any]] = []
    rejected_garbage = 0

    bounds: dict[str, tuple[float, float]] = {
        "soft_whoosh": (0.18, 0.85),
        "clean_sub": (0.06, 0.60),
        "ui_click": (0.03, 0.15),
        "gentle_rise": (0.75, 1.50),
    }

    async with httpx.AsyncClient(timeout=30.0) as client:
        for wav_path in candidates:
            rel_orig = str(wav_path.relative_to(sfx_dir)).replace("\\", "/")
            digest = hashlib.sha256(wav_path.read_bytes()).hexdigest()[:16]
            if digest in seen_hashes:
                audit_items.append(
                    {"file": rel_orig, "approved": False, "reason": "duplicate_bytes"}
                )
                continue
            seen_hashes.add(digest)

            dur_sec = _wav_duration_sec(wav_path)
            if dur_sec < 0.03 or dur_sec > 3.2:
                rejected_garbage += 1
                audit_items.append(
                    {
                        "file": rel_orig,
                        "approved": False,
                        "duration_sec": dur_sec,
                        "reason": "duration_out_of_bounds",
                    }
                )
                continue

            verdict = await _evaluate_sfx_with_gemini_audio(
                wav_path, filename=wav_path.name, dur_sec=dur_sec, client=client
            )
            if not verdict.get("approved"):
                rejected_garbage += 1
                audit_items.append(
                    {
                        "file": rel_orig,
                        "approved": False,
                        "duration_sec": dur_sec,
                        "reason": verdict.get("reason") or "rejected",
                    }
                )
                continue

            cat = str(verdict["category"])
            min_d, max_d = bounds[cat]
            if cat == "gentle_rise" and dur_sec < min_d:
                rejected_garbage += 1
                audit_items.append(
                    {
                        "file": rel_orig,
                        "approved": False,
                        "duration_sec": dur_sec,
                        "reason": "riser_too_short",
                    }
                )
                continue

            target_dur = min(dur_sec, max_d)
            idx_num = len(pools[cat]) + 1
            dest_wav = clean_root / cat / f"{cat}_{idx_num:02d}.wav"
            af_parts = _sfx_category_filter_expr(cat, target_dur)
            res = ffmpeg_engine.run_ffmpeg(
                [
                    "-i",
                    str(wav_path),
                    "-t",
                    f"{max_d:.2f}",
                    "-af",
                    ",".join(af_parts),
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                    "-c:a",
                    "pcm_s16le",
                    str(dest_wav),
                ]
            )
            if res.returncode != 0 or not dest_wav.is_file() or dest_wav.stat().st_size < 1024:
                rejected_garbage += 1
                continue

            final_dur = _wav_duration_sec(dest_wav)
            if final_dur < min_d * 0.65:
                dest_wav.unlink(missing_ok=True)
                rejected_garbage += 1
                audit_items.append(
                    {
                        "file": rel_orig,
                        "approved": False,
                        "reason": f"post_trim_too_short ({final_dur:.2f}s)",
                    }
                )
                continue

            peak_frames = _wav_peak_offset_frames(dest_wav, fps=fps)
            entry = {
                "file": f"sfx/launch_clean/{cat}/{dest_wav.name}",
                "path": str(dest_wav),
                "category": cat,
                "source": "launch_clean_qa",
                "origin_file": rel_orig,
                "duration_sec": final_dur,
                "peak_offset_frames": peak_frames,
                "qa_reason": verdict.get("reason") or "",
            }
            pools[cat].append(entry)
            audit_items.append(
                {"file": rel_orig, "approved": True, "category": cat, "clean_file": entry["file"]}
            )

    # Ensure every launch_clean category has >= 2 clean minimalist cues (using zero-hiss filtered synth studio fallback if needed)
    synth_map = {
        "soft_whoosh": "air_whoosh.wav",
        "clean_sub": "sub_impact.wav",
        "ui_click": "ui_click.wav",
        "gentle_rise": "riser.wav",
    }
    if any(len(pools[c]) < 2 for c in LAUNCH_CLEAN_SFX_CATEGORIES):
        with tempfile.TemporaryDirectory() as tmp_d:
            synth_dir = Path(tmp_d)
            generate_sfx_catalog(synth_dir, fps=fps)
            for cat in LAUNCH_CLEAN_SFX_CATEGORIES:
                min_d, max_d = bounds[cat]
                src_synth = synth_dir / synth_map[cat]
                while len(pools[cat]) < 2 and src_synth.is_file():
                    idx_num = len(pools[cat]) + 1
                    dest_wav = clean_root / cat / f"{cat}_{idx_num:02d}_studio.wav"
                    af_parts = _sfx_category_filter_expr(
                        cat, min(max_d, max(min_d, 0.85 if cat == "gentle_rise" else max_d))
                    )
                    res = ffmpeg_engine.run_ffmpeg(
                        [
                            "-i",
                            str(src_synth),
                            "-t",
                            f"{max_d:.2f}",
                            "-af",
                            ",".join(af_parts),
                            "-ar",
                            "44100",
                            "-ac",
                            "2",
                            "-c:a",
                            "pcm_s16le",
                            str(dest_wav),
                        ]
                    )
                    if res.returncode != 0 or not dest_wav.is_file():
                        break
                    pools[cat].append(
                        {
                            "file": f"sfx/launch_clean/{cat}/{dest_wav.name}",
                            "path": str(dest_wav),
                            "category": cat,
                            "source": "studio_clean_fallback",
                            "origin_file": synth_map[cat],
                            "duration_sec": _wav_duration_sec(dest_wav),
                            "peak_offset_frames": _wav_peak_offset_frames(dest_wav, fps=fps),
                            "qa_reason": "Studio low-passed minimalist cue",
                        }
                    )

    index = load_vault_index(vault_dir)
    launch_clean_sfx: dict[str, dict[str, Any]] = {}
    for cat, items in pools.items():
        if items:
            first = dict(items[0])
            first["variations"] = items
            launch_clean_sfx[cat] = first

    index["launch_clean_sfx"] = launch_clean_sfx
    # Mirror into legacy sfx/sfx_pools keys so older callers never play unscreened horror/sci-fi files
    legacy_mirror = {
        "whoosh": "soft_whoosh",
        "impact": "clean_sub",
        "click": "ui_click",
        "riser": "gentle_rise",
    }
    for leg_key, clean_key in legacy_mirror.items():
        if clean_key in launch_clean_sfx:
            index["sfx"][leg_key] = launch_clean_sfx[clean_key]
    index["sfx_pools"] = {
        "soft_whoosh": pools["soft_whoosh"],
        "whoosh_soft": pools["soft_whoosh"],
        "sub_impact": pools["clean_sub"],
        "clean_sub": pools["clean_sub"],
        "ui_click": pools["ui_click"],
        "riser": pools["gentle_rise"],
        "gentle_rise": pools["gentle_rise"],
        "shimmer_outro": pools["gentle_rise"],
    }
    report = {
        "total_scanned": len(candidates),
        "unique_evaluated": len(seen_hashes),
        "rejected_trailer_garbage": rejected_garbage,
        "approved_counts": {c: len(v) for c, v in pools.items()},
        "approved_total": sum(len(v) for v in pools.values()),
        "items": audit_items,
    }
    index["launch_clean_sfx_report"] = {k: v for k, v in report.items() if k != "items"}
    save_vault_index(index, vault_dir)
    return report


def _normalize_launch_bpm(raw_bpm: float) -> tuple[bool, float]:
    """Maps steady rhythm into 105-130 BPM (supports clean double/half time)."""
    b = float(raw_bpm or 0.0)
    if 105.0 <= b <= 130.0:
        return True, round(b, 1)
    if 52.5 <= b < 105.0 and 105.0 <= b * 2.0 <= 130.0:
        return True, round(b * 2.0, 1)
    if 130.0 < b <= 260.0 and 105.0 <= b * 0.5 <= 130.0:
        return True, round(b * 0.5, 1)
    return False, round(b, 1)


def _compute_best_start_sec(wav_path: Path, beat_frames: list[int], fps: int = 30) -> float:
    """Finds clean non-silent phrase entry in the first 6s snapped onto a musical beat."""
    try:
        sr, data = wavfile.read(str(wav_path))
        arr = data.astype(np.float64)
        mono = np.mean(arr, axis=1) if arr.ndim == 2 else arr
        peak = float(np.max(np.abs(mono))) or 1.0
        mono = mono / peak
        # Find first moment sustained RMS rises above 22% of median track energy
        hop = max(1, int(sr * 0.25))
        n_hops = min(int(len(mono) // hop), 32)
        if n_hops < 4:
            return 0.0
        rms = [float(np.sqrt(np.mean(mono[i * hop : (i + 1) * hop] ** 2))) for i in range(n_hops)]
        med = float(np.median(rms))
        entry_sec = 0.0
        for i, val in enumerate(rms):
            if val >= max(0.03, med * 0.65):
                entry_sec = i * 0.25
                break
        if entry_sec <= 0.4:
            return 0.0
        if beat_frames:
            target_f = int(round(entry_sec * fps))
            snap_f = min(beat_frames, key=lambda bf: abs(bf - target_f))
            return round(max(0.0, snap_f / float(fps)), 2)
        return round(entry_sec, 2)
    except Exception:
        return 0.0


async def audit_music_vault_instrumental(
    *,
    vault_dir: Path = VAULT_DIR,
    fps: int = 30,
) -> dict[str, Any]:
    """Audits every music track in assets_vault/music/ for instrumental purity and 105-130 BPM groove."""
    music_dir = vault_dir / "music"
    music_dir.mkdir(parents=True, exist_ok=True)
    index = load_vault_index(vault_dir)
    music_index: dict[str, dict[str, Any]] = dict(index.get("music") or {})

    # Collect unique candidate files without double-counting .norm_<slot>.wav duplicates
    track_candidates: dict[str, dict[str, Any]] = {}
    for k, entry in music_index.items():
        if isinstance(entry, dict) and Path(str(entry.get("path") or "")).is_file():
            track_candidates[k] = dict(entry)
    for wav in sorted(music_dir.glob("*.wav")):
        base_name = wav.name[6:] if wav.name.startswith(".norm_") else wav.name
        if base_name not in track_candidates:
            track_candidates[base_name] = {
                "file": f"music/{wav.name}",
                "path": str(wav),
                "source": "user_mp3" if wav.name.startswith(".norm_") else "vault",
            }

    approved_music: dict[str, dict[str, Any]] = {}
    audit_items: list[dict[str, Any]] = []
    rejected_count = 0

    async with httpx.AsyncClient(timeout=30.0) as client:
        for track_key, entry in track_candidates.items():
            wav_path = Path(str(entry.get("path") or ""))
            if not wav_path.is_file():
                continue

            beat_map = analyze_beat_map(wav_path, fps=fps)
            bpm_ok, norm_bpm = _normalize_launch_bpm(beat_map.bpm)
            rhythmic_ok, _, bps = is_rhythmic_launch_track(wav_path, fps=fps)
            if not bpm_ok or bps < 1.0:
                rejected_count += 1
                entry["audio_qa_approved"] = False
                entry["audio_qa_reason"] = (
                    f"Tempo/rhythm outside 105-130 BPM launch grid (raw={beat_map.bpm}, norm={norm_bpm}, bps={bps})"
                )
                audit_items.append(
                    {
                        "track": track_key,
                        "approved": False,
                        "bpm": beat_map.bpm,
                        "reason": entry["audio_qa_reason"],
                    }
                )
                continue

            qa_res = await evaluate_track_with_gemini_audio(
                wav_path, client=client, track_name=track_key
            )
            qa_score = int(qa_res.get("score_1_10") or 0)
            qa_ok = (
                bool(qa_res.get("approved", False))
                and not bool(qa_res.get("has_vocals", False))
                and qa_score >= 7
            )
            if not qa_ok:
                rejected_count += 1
                entry["audio_qa_approved"] = False
                entry["audio_qa_score"] = qa_score
                entry["audio_qa_reason"] = str(
                    qa_res.get("reason") or "Failed instrumental Audio QA"
                )
                audit_items.append(
                    {
                        "track": track_key,
                        "approved": False,
                        "bpm": norm_bpm,
                        "has_vocals": bool(qa_res.get("has_vocals", False)),
                        "score_1_10": qa_score,
                        "reason": entry["audio_qa_reason"],
                    }
                )
                continue

            total_frames = max(900, int(_wav_duration_sec(wav_path) * fps))
            bar_frames = compute_bar_frames(
                beat_map.beatFrames, norm_bpm, fps=fps, total_frames=total_frames
            )
            best_start_sec = _compute_best_start_sec(wav_path, beat_map.beatFrames, fps=fps)

            updated = {
                **entry,
                "file": f"music/{wav_path.name}",
                "path": str(wav_path),
                "vibe": str(qa_res.get("vibe") or entry.get("vibe") or "minimal_tech"),
                "audio_qa_approved": True,
                "audio_qa_score": qa_score,
                "audio_qa_reason": str(qa_res.get("reason") or ""),
                "bpm": norm_bpm,
                "raw_bpm": beat_map.bpm,
                "beats_per_sec": bps,
                "rhythmic_ok": True,
                "beatFrames": beat_map.beatFrames,
                "barFrames": bar_frames,
                "best_start_sec": best_start_sec,
                "dropFrame": beat_map.dropFrame,
                "updated_at": time.time(),
            }
            approved_music[track_key] = updated
            music_index[track_key] = updated
            audit_items.append(
                {
                    "track": track_key,
                    "approved": True,
                    "bpm": norm_bpm,
                    "vibe": updated["vibe"],
                    "score_1_10": qa_score,
                    "best_start_sec": best_start_sec,
                    "reason": updated["audio_qa_reason"],
                }
            )

    index["music"] = music_index
    index["launch_clean_music"] = approved_music
    report = {
        "total_scanned": len(track_candidates),
        "rejected_tracks": rejected_count,
        "approved_count": len(approved_music),
        "approved_tracks": [
            {
                "track": k,
                "bpm": v["bpm"],
                "vibe": v["vibe"],
                "score": v["audio_qa_score"],
                "best_start_sec": v["best_start_sec"],
            }
            for k, v in approved_music.items()
        ],
        "items": audit_items,
    }
    index["launch_clean_music_report"] = {k: v for k, v in report.items() if k != "items"}
    save_vault_index(index, vault_dir)
    return report


async def run_full_launch_clean_audit(
    *,
    vault_dir: Path = VAULT_DIR,
    fps: int = 30,
) -> dict[str, Any]:
    sfx_report = await audit_sfx_vault_launch_clean(vault_dir=vault_dir, fps=fps)
    music_report = await audit_music_vault_instrumental(vault_dir=vault_dir, fps=fps)
    full_report = {"sfx_audit": sfx_report, "music_audit": music_report}
    (vault_dir / "audio_clean_audit.json").write_text(
        json.dumps(full_report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return full_report


async def sync_audio_to_remotion_public(
    public_dir: Path,
    *,
    visual_preset: str = "apple_obsidian",
    visual_world: str | None = None,
    preferred_music_file: str | None = None,
    exclude_music_files: list[str] | None = None,
    vault_dir: Path = VAULT_DIR,
    fps: int = 30,
) -> dict[str, Any]:
    """Copies screened launch_clean SFX & clean instrumental track into remotion_studio/public/."""
    vault_idx = load_vault_index(vault_dir)
    launch_clean_sfx = dict(vault_idx.get("launch_clean_sfx") or {})
    launch_clean_music = dict(vault_idx.get("launch_clean_music") or {})

    sfx_catalog = launch_clean_sfx or await ensure_vault_sfx_catalog(vault_dir=vault_dir, fps=fps)
    music_catalog = launch_clean_music or await ensure_vault_music_catalog(
        vault_dir=vault_dir, fps=fps
    )
    # Filter to approved tracks when any approved tracks exist
    approved_only = {
        k: v
        for k, v in music_catalog.items()
        if isinstance(v, dict) and v.get("audio_qa_approved", True)
    }
    if approved_only:
        music_catalog = approved_only

    sfx_pools_raw = dict(vault_idx.get("sfx_pools") or {})
    if launch_clean_sfx:
        for cat, item in launch_clean_sfx.items():
            if isinstance(item, dict) and isinstance(item.get("variations"), list):
                sfx_pools_raw[cat] = item["variations"]

    pub_sfx = public_dir / "sfx"
    pub_music = public_dir / "music"
    pub_sfx.mkdir(parents=True, exist_ok=True)
    pub_music.mkdir(parents=True, exist_ok=True)

    remotion_sfx_meta: dict[str, dict[str, Any]] = {}
    legacy_aliases = {
        "soft_whoosh": "air_whoosh.wav",
        "clean_sub": "sub_impact.wav",
        "ui_click": "ui_click.wav",
        "gentle_rise": "riser.wav",
        "whoosh": "air_whoosh.wav",
        "impact": "sub_impact.wav",
        "click": "ui_click.wav",
        "riser": "riser.wav",
    }
    pool_map_to_cue = {
        "soft_whoosh": ("soft_whoosh", "whoosh", "whoosh_soft", "air_whoosh"),
        "clean_sub": ("clean_sub", "impact", "sub_impact"),
        "ui_click": ("ui_click", "click", "hit_punch", "shutter"),
        "gentle_rise": ("gentle_rise", "riser"),
        "whoosh_soft": ("soft_whoosh", "whoosh", "whoosh_soft", "air_whoosh"),
        "sub_impact": ("clean_sub", "impact", "sub_impact"),
        "riser": ("gentle_rise", "riser"),
    }
    copied_variations: dict[str, list[dict[str, Any]]] = {}
    for pool_cat, pool_items in sfx_pools_raw.items():
        if not isinstance(pool_items, list):
            continue
        var_list: list[dict[str, Any]] = []
        for item in pool_items:
            if not isinstance(item, dict):
                continue
            src_v = Path(str(item.get("path") or ""))
            if src_v.is_file():
                rel_file = str(item.get("file") or f"sfx/{src_v.name}")
                rel_sub = rel_file[4:] if rel_file.startswith("sfx/") else src_v.name
                dst_v = pub_sfx / rel_sub
                dst_v.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_v, dst_v)
                var_list.append(
                    {
                        "file": f"sfx/{rel_sub.replace(chr(92), '/')}",
                        "peak_offset_frames": int(item.get("peak_offset_frames") or 0),
                        "duration_sec": float(item.get("duration_sec") or 0.0),
                        "source": str(item.get("source") or "launch_clean"),
                    }
                )
        if var_list:
            copied_variations[pool_cat] = var_list
            for alias_cue in pool_map_to_cue.get(pool_cat, (pool_cat,)):
                copied_variations[alias_cue] = var_list

    for cue, info in sfx_catalog.items():
        src = Path(info["path"])
        rel_info = str(info.get("file") or f"sfx/{Path(info['file']).name}")
        rel_sub = rel_info[4:] if rel_info.startswith("sfx/") else Path(info["file"]).name
        canonical_name = Path(info["file"]).name
        if src.exists():
            dst_nested = pub_sfx / rel_sub
            dst_nested.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst_nested)
            shutil.copy2(src, pub_sfx / canonical_name)
            alias = legacy_aliases.get(cue)
            if alias:
                shutil.copy2(src, pub_sfx / alias)
        meta_obj = {
            "file": f"sfx/{rel_sub.replace(chr(92), '/')}",
            "peak_offset_frames": int(info.get("peak_offset_frames") or 0),
            "duration_sec": float(info.get("duration_sec") or 0.0),
            "source": str(info.get("source") or "launch_clean"),
            "variations": copied_variations.get(cue, []),
        }
        remotion_sfx_meta[cue] = meta_obj
        for alias_cue in pool_map_to_cue.get(cue, ()):
            remotion_sfx_meta.setdefault(alias_cue, meta_obj)
    for extra_cue in (
        "soft_whoosh",
        "clean_sub",
        "ui_click",
        "gentle_rise",
        "whoosh_soft",
        "sub_impact",
        "riser",
    ):
        if (
            extra_cue not in remotion_sfx_meta
            and extra_cue in copied_variations
            and copied_variations[extra_cue]
        ):
            first_v = copied_variations[extra_cue][0]
            remotion_sfx_meta[extra_cue] = {
                "file": first_v["file"],
                "peak_offset_frames": int(first_v.get("peak_offset_frames") or 0),
                "duration_sec": float(first_v.get("duration_sec") or 0.0),
                "source": str(first_v.get("source") or "launch_clean"),
                "variations": copied_variations[extra_cue],
            }

    excluded = set(exclude_music_files or [])
    pref_name = Path(preferred_music_file).name if preferred_music_file else ""
    world_to_mood = {
        "obsidian_cinema": "dark_tech",
        "precision_mono": "dark_tech",
        "kinetic_bold": "energetic_percussion",
        "swiss_editorial": "editorial_warm",
        "clean_studio_light": "editorial_warm",
    }
    target_mood = world_to_mood.get(visual_world or "", "dark_tech")
    user_mp3_matching = [
        k
        for k, v in music_catalog.items()
        if str(v.get("source") or "") in ("user_mp3", "user_local")
        and str(v.get("mood") or "") == target_mood
    ]
    user_mp3_any = [
        k
        for k, v in music_catalog.items()
        if str(v.get("source") or "") in ("user_mp3", "user_local")
    ]
    world_default = WORLD_TO_MUSIC_FILE.get(visual_world or "", "")
    if not world_default:
        world_default = {
            "apple_obsidian": "obsidian_minimal_tech.wav",
            "anthropic_editorial": "swiss_editorial_warm.wav",
            "google_clean": "studio_clean_pulse.wav",
            "linear_monochrome": "precision_mono_drive.wav",
        }.get(visual_preset, "obsidian_minimal_tech.wav")

    chosen_entry = None
    ordered_cands = [
        pref_name,
        *user_mp3_matching,
        world_default,
        *user_mp3_any,
        *music_catalog.keys(),
    ]
    for cand_name in ordered_cands:
        if cand_name and cand_name in music_catalog:
            rel = f"music/{Path(str(music_catalog[cand_name]['file'])).name}"
            if rel not in excluded and f"music/{cand_name}" not in excluded:
                chosen_entry = music_catalog[cand_name]
                break
    if not chosen_entry:
        chosen_entry = (
            music_catalog.get(pref_name)
            or music_catalog.get(world_default)
            or next(iter(music_catalog.values()))
        )

    chosen_filename = Path(str(chosen_entry["file"])).name
    src_music = Path(chosen_entry["path"])
    dst_music = pub_music / chosen_filename
    if src_music.exists():
        shutil.copy2(src_music, dst_music)

    beat_map = BeatMapSpec(
        bpm=float(chosen_entry.get("bpm") or 120.0),
        beatFrames=list(chosen_entry.get("beatFrames") or []),
        dropFrame=int(chosen_entry.get("dropFrame") or 8 * fps),
    )
    if not beat_map.beatFrames and dst_music.exists():
        beat_map = analyze_beat_map(dst_music, fps=fps)
    bar_frames = list(chosen_entry.get("barFrames") or []) or compute_bar_frames(
        beat_map.beatFrames, beat_map.bpm, fps=fps
    )
    best_start_sec = float(chosen_entry.get("best_start_sec") or 0.0)

    return {
        "sfx": remotion_sfx_meta,
        "music_file": f"music/{chosen_filename}",
        "music_path": str(dst_music),
        "music_source": str(chosen_entry.get("source") or "vault"),
        "music_name": str(chosen_entry.get("freesound_name") or chosen_filename),
        "vibe": str(chosen_entry.get("vibe") or "minimal_tech"),
        "audio_qa_score": int(chosen_entry.get("audio_qa_score") or 8),
        "beats_per_sec": float(chosen_entry.get("beats_per_sec") or 0.0),
        "rhythmic_ok": bool(chosen_entry.get("rhythmic_ok", True)),
        "bpm": beat_map.bpm,
        "bar_frames": bar_frames,
        "best_start_sec": best_start_sec,
        "beat_map": beat_map.model_dump(),
    }


async def _cli_seed(*, force_refresh: bool = False) -> dict[str, Any]:
    sfx = await ensure_vault_sfx_catalog(force_refresh=force_refresh)
    music = await ensure_vault_music_catalog(force_refresh=force_refresh)
    qa_log_path = VAULT_DIR / "audio_qa_log.json"
    qa_log = []
    if qa_log_path.is_file():
        try:
            qa_log = json.loads(qa_log_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "vault_dir": str(VAULT_DIR),
        "sfx_count": len(sfx),
        "sfx": {k: {"file": v["file"], "source": v["source"]} for k, v in sfx.items()},
        "music_count": len(music),
        "music": {
            k: {
                "file": v["file"],
                "vibe": v.get("vibe"),
                "source": v["source"],
                "freesound_name": v.get("freesound_name"),
                "audio_qa_score": v.get("audio_qa_score"),
                "bpm": v["bpm"],
                "beats_per_sec": v.get("beats_per_sec"),
            }
            for k, v in music.items()
        },
        "qa_candidates_logged": len(qa_log),
    }


if __name__ == "__main__":
    import sys

    env_file = REPO_ROOT / ".env"
    if env_file.exists():
        for raw_line in env_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            if k and k not in os.environ:
                os.environ[k] = v.strip()
    if "--audit-clean" in sys.argv:
        summary = asyncio.run(run_full_launch_clean_audit())
        compact = {
            "sfx_audit": {k: v for k, v in summary["sfx_audit"].items() if k != "items"},
            "music_audit": {k: v for k, v in summary["music_audit"].items() if k != "items"},
        }
        print(json.dumps(compact, ensure_ascii=False, indent=2))
    else:
        force_flag = "--force" in sys.argv
        summary = asyncio.run(_cli_seed(force_refresh=force_flag))
        print(json.dumps(summary, ensure_ascii=False, indent=2))
