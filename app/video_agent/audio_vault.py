"""app/video_agent/audio_vault.py - Freesound API v2 studio SFX & music harvester + assets_vault cache."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx
from scipy.io import wavfile

from app import ffmpeg_engine
from app.video_agent.audio_engine import analyze_beat_map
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

FREESOUND_SEARCH_URL = "https://freesound.org/apiv2/search/text/"

SFX_SPECS: dict[str, dict[str, Any]] = {
    "whoosh": {
        "filename": "whoosh.wav",
        "synth_source": "air_whoosh.wav",
        "query": "cinematic whoosh transition",
        "filter": 'license:"Creative Commons 0" duration:[0.2 TO 2.5]',
    },
    "impact": {
        "filename": "impact.wav",
        "synth_source": "sub_impact.wav",
        "query": "deep bass impact hit",
        "filter": 'license:"Creative Commons 0" duration:[0.3 TO 3.0]',
    },
    "click": {
        "filename": "click.wav",
        "synth_source": "ui_click.wav",
        "query": "button click",
        "filter": 'license:"Creative Commons 0" duration:[0.05 TO 1.5]',
    },
    "shutter": {
        "filename": "shutter.wav",
        "synth_source": "key_tick.wav",
        "query": "camera shutter click",
        "filter": 'license:"Creative Commons 0" duration:[0.05 TO 1.5]',
    },
    "chime": {
        "filename": "chime.wav",
        "synth_source": "glass_chime.wav",
        "query": "glass bell shimmer chime",
        "filter": 'license:"Creative Commons 0" duration:[0.3 TO 3.0]',
    },
    "riser": {
        "filename": "riser.wav",
        "synth_source": "riser.wav",
        "query": "cinematic tension riser",
        "filter": 'license:"Creative Commons 0" duration:[1.0 TO 4.5]',
    },
}

MUSIC_SPECS: dict[str, dict[str, str]] = {
    "apple_minimal_electronic.wav": {
        "query": "electronic ambient",
        "filter": 'license:"Creative Commons 0" duration:[20 TO 150]',
        "preset": "apple_obsidian",
    },
    "anthropic_warm_ambient.wav": {
        "query": "warm ambient piano electronic",
        "filter": 'license:"Creative Commons 0" duration:[28 TO 120]',
        "preset": "anthropic_editorial",
    },
    "linear_synth_drive.wav": {
        "query": "modern synth bass beat",
        "filter": 'license:"Creative Commons 0" duration:[28 TO 120]',
        "preset": "linear_monochrome",
    },
}

PRESET_TO_MUSIC_FILE: dict[str, str] = {
    "apple_obsidian": "apple_minimal_electronic.wav",
    "google_clean": "apple_minimal_electronic.wav",
    "anthropic_editorial": "anthropic_warm_ambient.wav",
    "linear_monochrome": "linear_synth_drive.wav",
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


async def _fetch_freesound_preview(
    query: str,
    filter_expr: str,
    *,
    api_key: str,
    client: httpx.AsyncClient,
) -> tuple[str, dict[str, Any]] | None:
    headers = {"Authorization": f"Token {api_key}"}
    params = {
        "query": query,
        "filter": filter_expr,
        "fields": "id,name,duration,tags,previews,license",
        "page_size": 8,
    }
    resp = await client.get(FREESOUND_SEARCH_URL, params=params, headers=headers)
    if resp.status_code != 200:
        _log.warning("Freesound search HTTP %s for %r", resp.status_code, query)
        return None
    results = (resp.json() or {}).get("results") or []
    for item in results:
        if not isinstance(item, dict):
            continue
        url = _preview_url(item)
        if url:
            return url, item
    return None


async def _download_and_normalize_audio(
    url: str,
    dest_wav: Path,
    *,
    is_sfx: bool,
    client: httpx.AsyncClient,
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
            af = (
                "silenceremove=start_periods=1:start_duration=0.02:start_threshold=-45dB,"
                "loudnorm=I=-8:TP=-6.0:LRA=7"
            )
            args = [
                "-i",
                str(tmp_src),
                "-t",
                "3.2",
                "-af",
                af,
                "-ar",
                "44100",
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                str(dest_wav),
            ]
        else:
            af = "loudnorm=I=-14:TP=-1.5:LRA=11"
            args = [
                "-i",
                str(tmp_src),
                "-af",
                af,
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
    finally:
        tmp_src.unlink(missing_ok=True)


async def ensure_vault_sfx_catalog(
    *,
    vault_dir: Path = VAULT_DIR,
    fps: int = 30,
    force_refresh: bool = False,
) -> dict[str, dict[str, Any]]:
    """Ensures studio SFX (Freesound API v2 CC0 -> fallback sfx_synth) exist in assets_vault/sfx."""
    sfx_dir = vault_dir / "sfx"
    sfx_dir.mkdir(parents=True, exist_ok=True)
    index = load_vault_index(vault_dir)
    sfx_index: dict[str, dict[str, Any]] = dict(index.get("sfx") or {})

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
                    found = await _fetch_freesound_preview(
                        str(spec["query"]),
                        str(spec["filter"]),
                        api_key=api_key,
                        client=client,
                    )
                    if found:
                        preview_url, item = found
                        ok = await _download_and_normalize_audio(
                            preview_url,
                            dest,
                            is_sfx=True,
                            client=client,
                        )
                        if ok:
                            fetched = True
                            freesound_id = item.get("id")
                            freesound_name = str(item.get("name") or "")
                except Exception as exc:
                    _log.warning("Freesound SFX download failed for %s: %s", cue, exc)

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
    """Ensures 3 Freesound CC0 (or synthesized fallback) launch music tracks exist in assets_vault/music."""
    music_dir = vault_dir / "music"
    music_dir.mkdir(parents=True, exist_ok=True)
    index = load_vault_index(vault_dir)
    music_index: dict[str, dict[str, Any]] = dict(index.get("music") or {})

    api_key = _freesound_key()
    offline = _is_offline()
    out: dict[str, dict[str, Any]] = {}

    async with httpx.AsyncClient(timeout=30.0) as client:
        for filename, spec in MUSIC_SPECS.items():
            dest = music_dir / filename
            cached = music_index.get(filename) or {}
            source = str(cached.get("source") or "")
            should_use_cache = (
                not force_refresh
                and dest.exists()
                and dest.stat().st_size > 8192
                and (source == "freesound" or not api_key or offline)
            )
            if should_use_cache:
                out[filename] = cached
                continue

            fetched = False
            freesound_id = None
            freesound_name = ""
            if api_key and not offline:
                try:
                    found = await _fetch_freesound_preview(
                        spec["query"],
                        spec["filter"],
                        api_key=api_key,
                        client=client,
                    )
                    if found:
                        preview_url, item = found
                        ok = await _download_and_normalize_audio(
                            preview_url,
                            dest,
                            is_sfx=False,
                            client=client,
                        )
                        if ok:
                            fetched = True
                            freesound_id = item.get("id")
                            freesound_name = str(item.get("name") or "")
                except Exception as exc:
                    _log.warning("Freesound music failed for %s: %s", filename, exc)

            if not fetched:
                ensure_default_music_track(music_dir, filename=filename)
                source = "synth_fallback"
            else:
                source = "freesound"

            beat_map = analyze_beat_map(dest, fps=fps)
            entry = {
                "file": f"music/{filename}",
                "path": str(dest),
                "preset": spec["preset"],
                "source": source,
                "freesound_id": freesound_id,
                "freesound_name": freesound_name,
                "bpm": beat_map.bpm,
                "dropFrame": beat_map.dropFrame,
                "beatFrames": beat_map.beatFrames,
                "updated_at": time.time(),
            }
            music_index[filename] = entry
            out[filename] = entry

    index["music"] = music_index
    save_vault_index(index, vault_dir)
    return out


async def sync_audio_to_remotion_public(
    public_dir: Path,
    *,
    visual_preset: str = "apple_obsidian",
    vault_dir: Path = VAULT_DIR,
    fps: int = 30,
) -> dict[str, Any]:
    """Copies cached studio SFX & preset music into remotion_studio/public/ for rendering."""
    sfx_catalog = await ensure_vault_sfx_catalog(vault_dir=vault_dir, fps=fps)
    music_catalog = await ensure_vault_music_catalog(vault_dir=vault_dir, fps=fps)

    pub_sfx = public_dir / "sfx"
    pub_music = public_dir / "music"
    pub_sfx.mkdir(parents=True, exist_ok=True)
    pub_music.mkdir(parents=True, exist_ok=True)

    remotion_sfx_meta: dict[str, dict[str, Any]] = {}
    legacy_aliases = {
        "whoosh": "air_whoosh.wav",
        "impact": "sub_impact.wav",
        "click": "ui_click.wav",
        "shutter": "key_tick.wav",
        "chime": "glass_chime.wav",
        "riser": "riser.wav",
    }
    for cue, info in sfx_catalog.items():
        src = Path(info["path"])
        canonical_name = Path(info["file"]).name
        if src.exists():
            shutil.copy2(src, pub_sfx / canonical_name)
            alias = legacy_aliases.get(cue)
            if alias:
                shutil.copy2(src, pub_sfx / alias)
        remotion_sfx_meta[cue] = {
            "file": f"sfx/{canonical_name}",
            "peak_offset_frames": int(info.get("peak_offset_frames") or 0),
            "source": str(info.get("source") or "vault"),
        }
        if cue in legacy_aliases:
            remotion_sfx_meta[cue]["legacy_file"] = f"sfx/{legacy_aliases[cue]}"

    # Also support user-supplied non-default music tracks inside public/music
    user_tracks = sorted(
        p
        for p in pub_music.iterdir()
        if p.is_file()
        and p.suffix.lower() in (".mp3", ".wav", ".m4a", ".aac", ".ogg")
        and p.name not in MUSIC_SPECS
        and p.name not in ("minimal_launch_pulse.wav", "modern_launch_score.wav")
    )
    if user_tracks:
        chosen_path = user_tracks[0]
        beat_map = analyze_beat_map(chosen_path, fps=fps)
        return {
            "sfx": remotion_sfx_meta,
            "music_file": f"music/{chosen_path.name}",
            "music_path": str(chosen_path),
            "music_source": "user_custom",
            "beat_map": beat_map.model_dump(),
        }

    chosen_filename = PRESET_TO_MUSIC_FILE.get(visual_preset, "apple_minimal_electronic.wav")
    chosen_entry = music_catalog.get(chosen_filename) or next(iter(music_catalog.values()))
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

    return {
        "sfx": remotion_sfx_meta,
        "music_file": f"music/{chosen_filename}",
        "music_path": str(dst_music),
        "music_source": str(chosen_entry.get("source") or "vault"),
        "beat_map": beat_map.model_dump(),
    }


async def _cli_seed() -> dict[str, Any]:
    sfx = await ensure_vault_sfx_catalog()
    music = await ensure_vault_music_catalog()
    return {
        "vault_dir": str(VAULT_DIR),
        "sfx_count": len(sfx),
        "sfx": {k: {"file": v["file"], "source": v["source"]} for k, v in sfx.items()},
        "music_count": len(music),
        "music": {
            k: {"file": v["file"], "source": v["source"], "bpm": v["bpm"]} for k, v in music.items()
        },
    }


if __name__ == "__main__":
    # Load .env cleanly if executed directly via python -m app.video_agent.audio_vault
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
    summary = asyncio.run(_cli_seed())
    print(json.dumps(summary, ensure_ascii=False, indent=2))
