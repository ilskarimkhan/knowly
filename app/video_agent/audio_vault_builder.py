"""app/video_agent/audio_vault_builder.py - Studio Audio Vault builder (Kenney CC0 + Freesound + Gemini QA)."""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import logging
import os
import re
import shutil
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

import httpx

from app import ffmpeg_engine
from app.video_agent.audio_engine import analyze_beat_map
from app.video_agent.audio_vault import (
    MUSIC_SPECS,
    REPO_ROOT,
    VAULT_DIR,
    _download_and_normalize_audio,
    _freesound_key,
    _is_clean_sfx_spectrum,
    _is_offline,
    _search_freesound_candidates,
    _wav_peak_offset_frames,
    ensure_vault_music_catalog,
    load_vault_index,
    save_vault_index,
)
from app.video_agent.sfx_synth import generate_sfx_catalog

_log = logging.getLogger("knowly.video_agent.audio_vault_builder")

KENNEY_PAGE_URL = "https://kenney.nl/assets/interface-sounds"
KENNEY_FALLBACK_ZIP_URL = "https://kenney.nl/media/pages/assets/interface-sounds/4394923650-1677589660/kenney_interface-sounds.zip"

SFX_CATEGORY_SPECS: dict[str, dict[str, Any]] = {
    "ui_click": {
        "canonical_filename": "click.wav",
        "legacy_alias": "ui_click",
        "synth_source": "ui_click.wav",
        "queries": [
            "ui click subtle button",
            "soft mechanical key tap",
            "modern interface tap click",
        ],
        "filter": 'license:"Creative Commons 0" duration:[0.03 TO 0.6]',
        "extra_af": "highpass=f=120,lowpass=f=2400",
        "loudnorm": "loudnorm=I=-11:TP=-8.0:LRA=5",
        "max_sec": "0.22",
        "target_count": 6,
    },
    "soft_whoosh": {
        "canonical_filename": "whoosh.wav",
        "legacy_alias": "whoosh",
        "synth_source": "air_whoosh.wav",
        "queries": [
            "soft whoosh transition",
            "subtle air swoosh ui",
            "clean cloth whoosh",
        ],
        "filter": 'license:"Creative Commons 0" duration:[0.2 TO 1.8]',
        "extra_af": "highpass=f=60,lowpass=f=2000",
        "loudnorm": "loudnorm=I=-12:TP=-9.0:LRA=6",
        "max_sec": "1.2",
        "target_count": 6,
    },
    "sub_impact": {
        "canonical_filename": "impact.wav",
        "legacy_alias": "impact",
        "synth_source": "sub_impact.wav",
        "queries": [
            "deep sub bass thud hit",
            "cinematic soft bass drop impact",
            "low thump drum hit",
        ],
        "filter": 'license:"Creative Commons 0" duration:[0.2 TO 2.2]',
        "extra_af": "highpass=f=35,lowpass=f=900",
        "loudnorm": "loudnorm=I=-8:TP=-5.0:LRA=6",
        "max_sec": "1.6",
        "target_count": 5,
    },
    "riser": {
        "canonical_filename": "riser.wav",
        "legacy_alias": "riser",
        "synth_source": "riser.wav",
        "queries": [
            "smooth synth tension sweep",
            "subtle riser swell transition",
            "reverse cymbal soft swell",
        ],
        "filter": 'license:"Creative Commons 0" duration:[0.9 TO 3.5]',
        "extra_af": "highpass=f=80,lowpass=f=1800",
        "loudnorm": "loudnorm=I=-10:TP=-7.0:LRA=7",
        "max_sec": "1.9",
        "target_count": 5,
    },
    "chime": {
        "canonical_filename": "chime.wav",
        "legacy_alias": "chime",
        "synth_source": "glass_chime.wav",
        "queries": [
            "minimal glass ui chime",
            "soft notification bell clean",
            "short crystal marimba note",
        ],
        "filter": 'license:"Creative Commons 0" duration:[0.2 TO 2.0]',
        "extra_af": "highpass=f=220,lowpass=f=4800",
        "loudnorm": "loudnorm=I=-14:TP=-9.0:LRA=6",
        "max_sec": "1.2",
        "target_count": 5,
    },
    "shutter": {
        "canonical_filename": "shutter.wav",
        "legacy_alias": "shutter",
        "synth_source": "key_tick.wav",
        "queries": [
            "camera shutter snap clean",
            "short mechanical snap tick",
            "crisp switch toggle snap",
        ],
        "filter": 'license:"Creative Commons 0" duration:[0.04 TO 0.7]',
        "extra_af": "highpass=f=140,lowpass=f=3200",
        "loudnorm": "loudnorm=I=-12:TP=-8.0:LRA=5",
        "max_sec": "0.35",
        "target_count": 5,
    },
}


def _load_env_file() -> None:
    env_file = REPO_ROOT / ".env"
    if not env_file.is_file():
        return
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k and k not in os.environ:
            os.environ[k] = v.strip()


def _normalize_local_sfx(
    src_path: Path,
    dest_wav: Path,
    *,
    extra_af: str,
    loudnorm_expr: str,
    max_sec: str,
) -> bool:
    dest_wav.parent.mkdir(parents=True, exist_ok=True)
    filters = ["silenceremove=start_periods=1:start_duration=0.02:start_threshold=-45dB"]
    if extra_af:
        filters.append(extra_af)
    filters.append(loudnorm_expr)
    res = ffmpeg_engine.run_ffmpeg(
        [
            "-i",
            str(src_path),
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
    )
    return res.returncode == 0 and dest_wav.is_file() and dest_wav.stat().st_size > 1024


async def _fetch_kenney_pack_bytes(client: httpx.AsyncClient) -> bytes | None:
    zip_urls: list[str] = []
    try:
        page = await client.get(KENNEY_PAGE_URL, follow_redirects=True)
        if page.status_code == 200:
            for m in re.findall(r'https://kenney\.nl/[^\s"\'<>]+\.zip', page.text):
                if m not in zip_urls:
                    zip_urls.append(m)
            for rel in re.findall(
                r'href=["\']([^"\']+interface-sounds[^"\']*\.zip)["\']', page.text
            ):
                full = rel if rel.startswith("http") else f"https://kenney.nl{rel}"
                if full not in zip_urls:
                    zip_urls.append(full)
    except Exception as exc:
        _log.debug("Kenney HTML lookup failed: %s", exc)

    if KENNEY_FALLBACK_ZIP_URL not in zip_urls:
        zip_urls.append(KENNEY_FALLBACK_ZIP_URL)

    for url in zip_urls:
        try:
            resp = await client.get(url, follow_redirects=True)
            if resp.status_code == 200 and len(resp.content) > 50_000:
                if resp.content[:2] == b"PK":
                    return resp.content
        except Exception as exc:
            _log.debug("Kenney zip download failed (%s): %s", url, exc)
    return None


def _classify_kenney_filename(name: str) -> str | None:
    low = Path(name).stem.lower()
    if any(k in low for k in ("click", "select", "tick", "drop")):
        return "ui_click"
    if any(k in low for k in ("switch", "toggle")):
        return "shutter"
    if any(k in low for k in ("glass", "confirmation", "bong", "maximize", "open")):
        return "chime"
    return None


async def build_sfx_pools(
    *,
    vault_dir: Path = VAULT_DIR,
    fps: int = 30,
    force_sfx: bool = False,
) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Populates 5-8 normalized WAV variations across all 6 SFX categories via Kenney CC0 + Freesound."""
    sfx_dir = vault_dir / "sfx"
    sfx_dir.mkdir(parents=True, exist_ok=True)
    index = load_vault_index(vault_dir)
    sfx_pools: dict[str, list[dict[str, Any]]] = (
        {}
        if force_sfx
        else {k: list(v) for k, v in (index.get("sfx_pools") or {}).items() if isinstance(v, list)}
    )
    sfx_canonical: dict[str, dict[str, Any]] = {} if force_sfx else dict(index.get("sfx") or {})

    api_key = _freesound_key()
    offline = _is_offline()

    # 1. Seed tactile categories from Kenney CC0 Interface Sounds pack if needed
    kenney_seeded: dict[str, list[dict[str, Any]]] = {"ui_click": [], "shutter": [], "chime": []}
    need_kenney = any(
        len([x for x in (sfx_pools.get(cat) or []) if Path(str(x.get("path") or "")).is_file()]) < 4
        for cat in kenney_seeded
    )
    if need_kenney and not offline:
        async with httpx.AsyncClient(timeout=25.0) as client:
            zip_bytes = await _fetch_kenney_pack_bytes(client)
        if zip_bytes:
            with tempfile.TemporaryDirectory() as tmp_d:
                tmp_root = Path(tmp_d)
                try:
                    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
                        for member in sorted(zf.namelist()):
                            if not member.lower().endswith((".ogg", ".wav")):
                                continue
                            cat = _classify_kenney_filename(member)
                            if not cat:
                                continue
                            existing = sfx_pools.get(cat) or []
                            if len(existing) + len(kenney_seeded[cat]) >= 4:
                                continue
                            extracted = tmp_root / Path(member).name
                            extracted.write_bytes(zf.read(member))
                            slot_num = len(existing) + len(kenney_seeded[cat]) + 1
                            dest = sfx_dir / f"{cat}_{slot_num:02d}.wav"
                            spec = SFX_CATEGORY_SPECS[cat]
                            if _normalize_local_sfx(
                                extracted,
                                dest,
                                extra_af=str(spec["extra_af"]),
                                loudnorm_expr=str(spec["loudnorm"]),
                                max_sec=str(spec["max_sec"]),
                            ) and _is_clean_sfx_spectrum(dest):
                                kenney_seeded[cat].append(
                                    {
                                        "file": f"sfx/{dest.name}",
                                        "path": str(dest),
                                        "peak_offset_frames": _wav_peak_offset_frames(
                                            dest, fps=fps
                                        ),
                                        "source": "kenney_cc0",
                                        "name": Path(member).name,
                                    }
                                )
                except Exception as exc:
                    _log.warning("Kenney zip extraction failed: %s", exc)

    for cat, items in kenney_seeded.items():
        if items:
            cur = [
                x for x in (sfx_pools.get(cat) or []) if Path(str(x.get("path") or "")).is_file()
            ]
            seen_files = {str(x.get("file")) for x in cur}
            for item in items:
                if item["file"] not in seen_files:
                    cur.append(item)
                    seen_files.add(item["file"])
            sfx_pools[cat] = cur

    # 2. Expand all 6 categories to 5-8 clean sounds via Freesound CC0 preview-hq-mp3 + synth fallback
    synth_dir_tmp: Path | None = None
    synth_tmp_ctx: tempfile.TemporaryDirectory[str] | None = None
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            for cat, spec in SFX_CATEGORY_SPECS.items():
                target_n = int(spec["target_count"])
                cur_pool = [
                    x
                    for x in (sfx_pools.get(cat) or [])
                    if Path(str(x.get("path") or "")).is_file()
                    and Path(str(x.get("path") or "")).stat().st_size > 1024
                ]
                used_fids = {int(x["freesound_id"]) for x in cur_pool if x.get("freesound_id")}

                if api_key and not offline and len(cur_pool) < target_n:
                    for q in list(spec["queries"]):
                        if len(cur_pool) >= target_n:
                            break
                        try:
                            cands = await _search_freesound_candidates(
                                q,
                                str(spec["filter"]),
                                api_key=api_key,
                                client=client,
                                page_size=10,
                                sort="downloads_desc",
                            )
                        except Exception as exc:
                            _log.warning("Freesound SFX search failed (%s/%s): %s", cat, q, exc)
                            continue
                        for preview_url, item in cands:
                            if len(cur_pool) >= target_n:
                                break
                            fid = int(item.get("id") or 0)
                            if fid and fid in used_fids:
                                continue
                            slot_num = len(cur_pool) + 1
                            dest = sfx_dir / f"{cat}_{slot_num:02d}.wav"
                            ok = await _download_and_normalize_audio(
                                preview_url,
                                dest,
                                is_sfx=True,
                                client=client,
                                extra_af=str(spec["extra_af"]),
                                loudnorm_expr=str(spec["loudnorm"]),
                                max_sec=str(spec["max_sec"]),
                            )
                            if ok and _is_clean_sfx_spectrum(dest):
                                if fid:
                                    used_fids.add(fid)
                                cur_pool.append(
                                    {
                                        "file": f"sfx/{dest.name}",
                                        "path": str(dest),
                                        "peak_offset_frames": _wav_peak_offset_frames(
                                            dest, fps=fps
                                        ),
                                        "source": "freesound",
                                        "freesound_id": fid,
                                        "name": str(item.get("name") or dest.stem),
                                    }
                                )
                            else:
                                dest.unlink(missing_ok=True)

                # Fill up to target_n with clean procedural WAV variation if needed
                if len(cur_pool) < 5:
                    if synth_dir_tmp is None:
                        synth_tmp_ctx = tempfile.TemporaryDirectory()
                        synth_dir_tmp = Path(synth_tmp_ctx.name)
                        generate_sfx_catalog(synth_dir_tmp, fps=fps)
                    synth_src = synth_dir_tmp / str(spec["synth_source"])
                    while len(cur_pool) < 5 and synth_src.is_file():
                        slot_num = len(cur_pool) + 1
                        dest = sfx_dir / f"{cat}_{slot_num:02d}.wav"
                        shutil.copy2(synth_src, dest)
                        cur_pool.append(
                            {
                                "file": f"sfx/{dest.name}",
                                "path": str(dest),
                                "peak_offset_frames": _wav_peak_offset_frames(dest, fps=fps),
                                "source": "synth_fallback",
                                "name": dest.stem,
                            }
                        )

                sfx_pools[cat] = cur_pool[:8]
                # Sync #1 cleanest sound to canonical alias (`click.wav`, `whoosh.wav`, etc.)
                if cur_pool:
                    best = cur_pool[0]
                    canon_name = str(spec["canonical_filename"])
                    canon_path = sfx_dir / canon_name
                    best_path = Path(str(best["path"]))
                    if best_path.is_file():
                        shutil.copy2(best_path, canon_path)
                    canon_entry = {
                        "file": f"sfx/{canon_name}",
                        "path": str(canon_path),
                        "peak_offset_frames": int(best.get("peak_offset_frames") or 0),
                        "source": str(best.get("source") or "vault"),
                        "freesound_id": best.get("freesound_id"),
                        "freesound_name": best.get("name") or canon_name,
                        "updated_at": time.time(),
                    }
                    sfx_canonical[str(spec["legacy_alias"])] = canon_entry
                    if cat != spec["legacy_alias"]:
                        sfx_canonical[cat] = canon_entry
    finally:
        if synth_tmp_ctx is not None:
            synth_tmp_ctx.cleanup()

    index["sfx"] = sfx_canonical
    index["sfx_pools"] = sfx_pools
    save_vault_index(index, vault_dir)
    return sfx_canonical, sfx_pools


def index_user_local_music(
    *,
    vault_dir: Path = VAULT_DIR,
    fps: int = 30,
) -> dict[str, dict[str, Any]]:
    """Auto-indexes any user-dropped .mp3/.wav files in assets_vault/music/ with FFmpeg loudnorm + BeatMap."""
    music_dir = vault_dir / "music"
    music_dir.mkdir(parents=True, exist_ok=True)
    index = load_vault_index(vault_dir)
    music_index: dict[str, dict[str, Any]] = dict(index.get("music") or {})

    managed_slots = set(MUSIC_SPECS.keys())
    added: dict[str, dict[str, Any]] = {}

    for audio_file in sorted(music_dir.iterdir()):
        if not audio_file.is_file():
            continue
        if audio_file.name.startswith("."):
            continue
        if audio_file.suffix.lower() not in (".wav", ".mp3"):
            continue
        if audio_file.name in managed_slots:
            continue

        # Normalize user MP3 into canonical WAV or normalize WAV in-place
        target_wav = (
            audio_file
            if audio_file.suffix.lower() == ".wav"
            else music_dir / f"{audio_file.stem}.wav"
        )
        already = music_index.get(target_wav.name)
        if (
            already
            and already.get("source") == "user_local"
            and target_wav.is_file()
            and already.get("beatFrames")
        ):
            added[target_wav.name] = already
            continue

        tmp_norm = music_dir / f".norm_{target_wav.name}"
        res = ffmpeg_engine.run_ffmpeg(
            [
                "-i",
                str(audio_file),
                "-af",
                "loudnorm=I=-14:TP=-1.5:LRA=11",
                "-ar",
                "44100",
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                str(tmp_norm),
            ]
        )
        if res.returncode == 0 and tmp_norm.is_file() and tmp_norm.stat().st_size > 4096:
            shutil.move(str(tmp_norm), str(target_wav))
        else:
            tmp_norm.unlink(missing_ok=True)
            if audio_file.suffix.lower() == ".mp3" and not target_wav.is_file():
                continue

        beat_map = analyze_beat_map(target_wav, fps=fps)
        entry = {
            "file": f"music/{target_wav.name}",
            "path": str(target_wav),
            "vibe": "minimal_tech",
            "source": "user_local",
            "freesound_id": None,
            "freesound_name": audio_file.stem,
            "audio_qa_approved": True,
            "audio_qa_score": 10,
            "audio_qa_reason": "User-provided local soundtrack (loudnorm + beat-indexed)",
            "bpm": beat_map.bpm,
            "beats_per_sec": round(beat_map.bpm / 60.0, 2),
            "rhythmic_ok": True,
            "dropFrame": beat_map.dropFrame,
            "beatFrames": beat_map.beatFrames,
            "updated_at": time.time(),
        }
        music_index[target_wav.name] = entry
        added[target_wav.name] = entry

    index["music"] = music_index
    save_vault_index(index, vault_dir)
    return added


async def build_studio_audio_vault(
    *,
    vault_dir: Path = VAULT_DIR,
    fps: int = 30,
    force_sfx: bool = False,
    force_music: bool = False,
) -> dict[str, Any]:
    """Builds Kenney + Freesound SFX pools, indexes local music, and fills Gemini-QA Freesound tracks."""
    _load_env_file()
    sfx_canon, sfx_pools = await build_sfx_pools(vault_dir=vault_dir, fps=fps, force_sfx=force_sfx)
    local_music = index_user_local_music(vault_dir=vault_dir, fps=fps)
    music_catalog = await ensure_vault_music_catalog(
        vault_dir=vault_dir,
        fps=fps,
        force_refresh=force_music,
    )
    return {
        "vault_dir": str(vault_dir),
        "sfx_canonical_count": len(sfx_canon),
        "sfx_pools": {k: len(v) for k, v in sfx_pools.items()},
        "user_local_music_count": len(local_music),
        "music_count": len(music_catalog),
        "music": {
            k: {
                "file": v.get("file"),
                "source": v.get("source"),
                "name": v.get("freesound_name") or k,
                "score": v.get("audio_qa_score"),
                "bpm": v.get("bpm"),
            }
            for k, v in music_catalog.items()
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Build Studio Audio Vault (Kenney + Freesound + Gemini QA)."
    )
    parser.add_argument(
        "--force-sfx", action="store_true", help="Rebuild all 6 SFX pools from scratch."
    )
    parser.add_argument(
        "--force-music", action="store_true", help="Re-evaluate all music slots via Gemini QA."
    )
    args = parser.parse_args()
    summary = asyncio.run(
        build_studio_audio_vault(force_sfx=args.force_sfx, force_music=args.force_music)
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
