"""app/video_agent/ingest_audio_vault.py - 99Sounds studio pack & music vault ingestor."""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
from scipy.io import wavfile

from app import ffmpeg_engine
from app.video_agent.audio_engine import analyze_beat_map
from app.video_agent.audio_vault import (
    REPO_ROOT,
    VAULT_DIR,
    load_vault_index,
    save_vault_index,
)
from app.video_agent.sfx_synth import SAMPLE_RATE, compute_peak_offset_frames

_log = logging.getLogger("knowly.video_agent.ingest_audio_vault")

AUDIO_EXTS = (".wav", ".mp3", ".flac", ".aiff", ".ogg")
ARCHIVE_EXTS = (".zip", ".rar")

SFX_CATEGORIES = (
    "sub_impact",
    "whoosh_soft",
    "riser",
    "ui_click",
    "shimmer_outro",
)

# Mixing reference levels requested by spec: music -13 LUFS, SFX normalized around -5 LUFS / peak
MUSIC_LOUDNORM_FILTER = "loudnorm=I=-13:TP=-1.5:LRA=7"
SFX_LOUDNORM_FILTER = "loudnorm=I=-5:TP=-1.5:LRA=6"


def _slugify(name: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9]+", "_", str(name or "").strip()).strip("_").lower()
    return clean[:52] or "cue"


def find_raw_packs(repo_root: Path = REPO_ROOT, vault_dir: Path = VAULT_DIR) -> list[Path]:
    """Finds .zip and .rar sound packs in assets_vault/raw_packs/ (with root fallbacks)."""
    found: list[Path] = []
    seen_resolved: set[str] = set()
    search_dirs = [vault_dir / "raw_packs", vault_dir, repo_root]
    for sdir in search_dirs:
        if not sdir.is_dir():
            continue
        for item in sorted(sdir.iterdir()):
            if not item.is_file() or item.suffix.lower() not in ARCHIVE_EXTS:
                continue
            low = item.name.lower()
            if sdir != vault_dir / "raw_packs" and not any(
                tok in low for tok in ("99", "sound", "sfx", "cinematic", "sxfs")
            ):
                continue
            res = str(item.resolve()).lower()
            if res not in seen_resolved:
                seen_resolved.add(res)
                found.append(item)
    return found


def extract_archive_safe(archive_path: Path, dest_dir: Path) -> Path:
    """Extracts .zip (via zipfile) or .rar (via Windows tar.exe), skipping __MACOSX noise."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    suffix = archive_path.suffix.lower()
    if suffix == ".zip":
        with zipfile.ZipFile(archive_path, "r") as zf:
            for member in zf.infolist():
                norm = member.filename.replace("\\", "/")
                if (
                    member.is_dir()
                    or "__MACOSX" in norm
                    or Path(norm).name.startswith("._")
                    or Path(norm).name == ".DS_Store"
                ):
                    continue
                target = (dest_dir / norm).resolve()
                if not str(target).startswith(str(dest_dir.resolve())):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member, "r") as src_f, open(target, "wb") as dst_f:
                    shutil.copyfileobj(src_f, dst_f)
        return dest_dir

    if suffix == ".rar":
        tar_bin = shutil.which("tar") or "tar"
        proc = subprocess.run(
            [tar_bin, "-xf", str(archive_path), "-C", str(dest_dir)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120.0,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"Failed to extract RAR archive {archive_path.name}: {proc.stderr or proc.stdout}"
            )
        return dest_dir

    raise ValueError(f"Unsupported archive format: {archive_path}")


def _decode_to_temp_mono_wav(audio_path: Path, tmp_dir: Path) -> tuple[np.ndarray, int]:
    """Decodes any WAV/MP3/FLAC (including 24-bit WAV) into 22.05kHz mono float array."""
    probe_wav = (
        tmp_dir / f".probe_{_slugify(audio_path.stem)}_{abs(hash(str(audio_path))) % 99999}.wav"
    )
    res = ffmpeg_engine.run_ffmpeg(
        [
            "-i",
            str(audio_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "22050",
            "-acodec",
            "pcm_s16le",
            str(probe_wav),
        ]
    )
    if res.returncode != 0 or not probe_wav.is_file():
        return np.zeros(0, dtype=np.float64), 22050
    try:
        sr, data = wavfile.read(str(probe_wav))
        arr = data.astype(np.float64)
        if arr.ndim == 2:
            arr = np.mean(arr, axis=1)
        return arr / 32768.0, int(sr)
    finally:
        probe_wav.unlink(missing_ok=True)


def analyze_sfx_dsp(audio_path: Path, tmp_dir: Path) -> dict[str, Any] | None:
    """Computes duration, crest factor, spectral centroid, and <150Hz bass ratio."""
    mono, sr = _decode_to_temp_mono_wav(audio_path, tmp_dir)
    if len(mono) < 64 or sr <= 0:
        return None
    # Trim leading/trailing near-silence when computing active duration
    peak = float(np.max(np.abs(mono)))
    if peak < 1e-4:
        return None
    norm = mono / peak
    active_idx = np.where(np.abs(norm) > 0.015)[0]
    if len(active_idx) == 0:
        return None
    trimmed = norm[int(active_idx[0]) : int(active_idx[-1]) + 1]
    dur_sec = float(len(trimmed) / float(sr))
    rms = float(np.sqrt(np.mean(trimmed**2))) or 1e-6
    crest_factor = float(1.0 / rms)

    win = np.hanning(len(trimmed))
    spec = np.abs(np.fft.rfft(trimmed * win)) ** 2
    freqs = np.fft.rfftfreq(len(trimmed), d=1.0 / sr)
    total_e = float(np.sum(spec)) + 1e-9
    centroid_hz = float(np.sum(freqs * spec) / total_e)
    low_ratio = float(np.sum(spec[freqs < 150.0]) / total_e)
    high_ratio = float(np.sum(spec[freqs > 3800.0]) / total_e)

    # Energy rise heuristic (used to spot risers whose tail peaks later)
    half = max(1, len(trimmed) // 2)
    head_rms = float(np.sqrt(np.mean(trimmed[:half] ** 2))) + 1e-6
    tail_rms = float(np.sqrt(np.mean(trimmed[half:] ** 2))) + 1e-6
    tail_to_head = tail_rms / head_rms

    return {
        "duration_sec": round(dur_sec, 3),
        "raw_duration_sec": round(len(mono) / float(sr), 3),
        "spectral_centroid_hz": round(centroid_hz, 1),
        "low_freq_ratio": round(low_ratio, 3),
        "high_freq_ratio": round(high_ratio, 3),
        "crest_factor": round(crest_factor, 2),
        "tail_to_head": round(tail_to_head, 2),
    }


def classify_sfx_candidate(
    audio_path: Path,
    dsp: dict[str, Any],
) -> tuple[str | None, float]:
    """Classifies SFX file into 1 of 5 strict launch categories + quality score."""
    blob = f"{audio_path.parent.name} {audio_path.stem}".lower()
    dur = float(dsp["duration_sec"])
    centroid = float(dsp["spectral_centroid_hz"])
    low_ratio = float(dsp["low_freq_ratio"])
    high_ratio = float(dsp["high_freq_ratio"])
    crest = float(dsp["crest_factor"])
    tail_to_head = float(dsp["tail_to_head"])

    # Reject horror/glitch/industrial noise/long drones that clash with clean product launches
    bad_tokens = (
        "horror",
        "scare",
        "spooky",
        "alien",
        "monster",
        "zombie",
        "scream",
        "drone",
        "chopper",
        "vhs",
        "broken",
        "distorted",
        "gun",
        "rifle",
        "explosion",
    )
    if any(tok in blob for tok in bad_tokens):
        return None, 0.0

    # 1. Riser (1.0 - 4.0s crescendo swells before reveals)
    if any(tok in blob for tok in ("riser", "rise", "swell", "tension", "build")) and (
        0.9 <= dur <= 4.5
    ):
        score = 80.0 + min(15.0, tail_to_head * 6.0) - (high_ratio * 25.0)
        return "riser", round(score, 2)

    # 2. Whoosh soft (0.2 - 4.5s air transitions/flybys/sweeps, trimmed to <= 1.45s)
    if any(
        tok in blob
        for tok in ("whoosh", "swoosh", "flyby", "transition", "transit", "sweep", "pass")
    ) and (0.2 <= dur <= 4.5):
        score = 85.0 - max(0.0, (centroid - 2200.0) / 180.0) - (high_ratio * 20.0)
        return "whoosh_soft", round(score, 2)

    # 3. Shimmer outro (clean tonal reveal chords, bells, stingers, crystal accents)
    if any(
        tok in blob
        for tok in (
            "chord",
            "nordic",
            "shimmer",
            "reveal",
            "crystal",
            "bell",
            "chime",
            "magic",
            "stinger",
            "warm",
            "ambient",
        )
    ) and (0.5 <= dur <= 6.5):
        score = 82.0 - abs(centroid - 1400.0) / 250.0 - (high_ratio * 15.0)
        return "shimmer_outro", round(score, 2)

    # 4. Short dry clicks / punches / accents / clock ticks -> ui_click (trimmed cleanly <= 0.35s)
    if (0.04 <= dur <= 0.48) and (
        any(tok in blob for tok in ("click", "tap", "tick", "clock", "snap", "accent", "punch"))
        or crest >= 4.2
    ):
        score = 84.0 + min(12.0, crest * 1.5) - dur * 12.0
        return "ui_click", round(score, 2)

    # Also crisp short punchy hits/accents in 99Sounds (0.48 - 1.05s accent/punch/clock) -> ui_click / hit_punch
    if any(tok in blob for tok in ("accent", "clock", "punch")) and (0.25 <= dur <= 1.15):
        score = 74.0 + min(10.0, crest * 1.2)
        return "ui_click", round(score, 2)

    # 5. Sub impact / deep cinematic hit (0.3 - 2.5s, low_freq_ratio >= 0.22)
    if (
        any(tok in blob for tok in ("impact", "boom", "sub", "slam", "thud", "hit", "downer"))
        and (0.3 <= dur <= 2.6)
        and (low_ratio >= 0.22 or any(tok in blob for tok in ("sub", "deep", "low", "boom")))
    ):
        score = 78.0 + min(22.0, low_ratio * 35.0) - (high_ratio * 20.0)
        return "sub_impact", round(score, 2)

    # Pure DSP fallback classification when filename is generic
    if 0.3 <= dur <= 2.5 and low_ratio >= 0.32 and centroid < 850.0:
        return "sub_impact", round(65.0 + low_ratio * 20.0, 2)
    if 1.0 <= dur <= 4.0 and tail_to_head >= 1.35:
        return "riser", 66.0
    if 0.05 <= dur <= 0.35 and crest >= 4.0:
        return "ui_click", 68.0
    return None, 0.0


def _convert_sfx_to_vault(
    src_path: Path,
    dest_path: Path,
    category: str,
    dsp: dict[str, Any],
) -> bool:
    """Normalizes SFX with silence removal, safe lowpass anti-hiss, and -5 LUFS loudnorm."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    max_dur = {
        "ui_click": 0.32,
        "whoosh_soft": 1.45,
        "sub_impact": 2.2,
        "riser": 2.6,
        "shimmer_outro": 2.8,
    }.get(category, 2.0)

    filters: list[str] = ["silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.015"]
    centroid = float(dsp.get("spectral_centroid_hz") or 1200.0)
    if category == "sub_impact":
        filters.append("highpass=f=32,lowpass=f=1200")
    elif category == "whoosh_soft":
        cutoff = 2100 if centroid > 2500 else 3000
        filters.append(f"highpass=f=60,lowpass=f={cutoff}")
    elif category == "riser":
        filters.append("highpass=f=70,lowpass=f=2400")
    elif category == "ui_click":
        filters.append("highpass=f=120,lowpass=f=3400")
    elif category == "shimmer_outro":
        filters.append("highpass=f=140,lowpass=f=5200")

    filters.append(SFX_LOUDNORM_FILTER)
    fade_in_sec = 0.005 if category == "ui_click" else 0.015
    filters.append(f"afade=t=in:ss=0:d={fade_in_sec}")
    # Short smooth fade-out at end to eliminate any abrupt truncation clicks
    eff_dur = min(max_dur, max(0.12, float(dsp.get("duration_sec") or 1.0)))
    fade_out_d = 0.06 if category == "ui_click" else 0.16
    fade_out_st = max(0.05, eff_dur - fade_out_d)
    filters.append(f"afade=t=out:st={fade_out_st:.3f}:d={fade_out_d:.3f}")

    res = ffmpeg_engine.run_ffmpeg(
        [
            "-i",
            str(src_path),
            "-t",
            f"{eff_dur:.3f}",
            "-af",
            ",".join(filters),
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(dest_path),
        ]
    )
    return res.returncode == 0 and dest_path.is_file() and dest_path.stat().st_size > 2048


def _wav_peak_frames(wav_path: Path, fps: int = 30) -> tuple[int, float]:
    sr, arr = wavfile.read(str(wav_path))
    data = arr.astype(np.float64)
    mono = np.mean(data, axis=1) if data.ndim == 2 else data
    dur_sec = round(len(mono) / float(max(1, sr)), 3)
    peak_fr = compute_peak_offset_frames(data, fps=fps)
    return peak_fr, dur_sec


def _find_best_music_window(
    audio_path: Path,
    tmp_dir: Path,
    window_sec: float = 38.0,
) -> tuple[float, str, float, float]:
    """Scans full music track for best energetic segment with development + drop."""
    mono, sr = _decode_to_temp_mono_wav(audio_path, tmp_dir)
    if len(mono) < sr * 6:
        return 0.0, "dark_tech", 0.0, 1200.0
    total_sec = len(mono) / float(sr)
    peak = float(np.max(np.abs(mono))) or 1.0
    norm = mono / peak

    # Spectral centroid for mood classification
    fft_n = min(len(norm), sr * 12)
    spec = np.abs(np.fft.rfft(norm[:fft_n] * np.hanning(fft_n))) ** 2
    freqs = np.fft.rfftfreq(fft_n, d=1.0 / sr)
    centroid_hz = float(np.sum(freqs * spec) / (float(np.sum(spec)) + 1e-9))

    sec_len = int(total_sec)
    if sec_len <= 10:
        best_start = 0.0
    elif sec_len <= int(window_sec) + 2:
        # Still skip any silent/quiet fade-in in first few seconds
        sec_rms = [
            float(np.sqrt(np.mean(norm[s * sr : (s + 1) * sr] ** 2))) for s in range(sec_len)
        ]
        max_rms = max(sec_rms) if sec_rms else 0.1
        first_active = next((i for i, v in enumerate(sec_rms) if v >= max_rms * 0.25), 0)
        best_start = float(min(first_active, max(0, sec_len - 25)))
    else:
        sec_rms = [
            float(np.sqrt(np.mean(norm[s * sr : (s + 1) * sr] ** 2))) for s in range(sec_len)
        ]
        win = int(min(window_sec, max(24, sec_len - 2)))
        best_s = 0
        best_score = -1e9
        max_global_rms = max(sec_rms) or 1.0
        for s in range(0, max(1, sec_len - win + 1)):
            seg = sec_rms[s : s + win]
            head = float(np.mean(seg[: max(3, int(win * 0.18))]))
            body = float(np.mean(seg[int(win * 0.25) : int(win * 0.72)]))
            tail = float(np.mean(seg[int(win * 0.72) :]))
            # Prefer segments that start cleanly audible (>22% peak), build into strong chorus drop, and keep momentum
            audibility = 1.0 if head >= max_global_rms * 0.22 else -0.8
            growth = min(2.2, body / (head + 1e-5))
            punch = (body + tail * 0.65) / max_global_rms
            score = audibility * 1.5 + punch * 2.4 + growth * 0.85
            if score > best_score:
                best_score = score
                best_s = s
        best_start = float(best_s)

    low_name = audio_path.stem.lower()
    if any(k in low_name for k in ("piano", "warm", "inspiring", "ambient", "chill", "acoustic")):
        mood = "editorial_warm"
    elif any(k in low_name for k in ("stomp", "clap", "percussion", "trap", "action", "kinetic")):
        mood = "energetic_percussion"
    elif centroid_hz < 950.0 or any(k in low_name for k in ("techno", "tech", "neural", "dark")):
        mood = "dark_tech"
    else:
        mood = "energetic_percussion"

    return round(best_start, 2), mood, round(total_sec, 2), round(centroid_hz, 1)


def ingest_audio_vault(
    *,
    vault_dir: Path = VAULT_DIR,
    public_dir: Path | None = None,
    repo_root: Path = REPO_ROOT,
    fps: int = 30,
    max_per_category: int = 10,
) -> dict[str, Any]:
    """Unpacks 99Sounds studio SFX packs + indexes music vault into Remotion public assets."""
    eff_public = public_dir or (repo_root / "remotion_studio" / "public")
    sfx_vault_dir = vault_dir / "sfx"
    music_vault_dir = vault_dir / "music"
    pub_sfx_dir = eff_public / "sfx"
    pub_music_dir = eff_public / "music"
    sfx_vault_dir.mkdir(parents=True, exist_ok=True)
    music_vault_dir.mkdir(parents=True, exist_ok=True)
    pub_sfx_dir.mkdir(parents=True, exist_ok=True)
    pub_music_dir.mkdir(parents=True, exist_ok=True)

    packs = find_raw_packs(repo_root=repo_root, vault_dir=vault_dir)
    sfx_pools: dict[str, list[dict[str, Any]]] = {cat: [] for cat in SFX_CATEGORIES}

    with tempfile.TemporaryDirectory() as tmp_raw:
        tmp_dir = Path(tmp_raw)
        candidates_by_cat: dict[str, list[tuple[float, Path, dict[str, Any], str]]] = {
            cat: [] for cat in SFX_CATEGORIES
        }

        for pack_idx, pack_path in enumerate(packs):
            pack_out = tmp_dir / f"pack_{pack_idx}_{_slugify(pack_path.stem)}"
            extract_archive_safe(pack_path, pack_out)
            for af in sorted(pack_out.rglob("*")):
                if not af.is_file() or af.suffix.lower() not in AUDIO_EXTS:
                    continue
                low_parts = [p.lower() for p in af.parts]
                if "music" in low_parts or af.name.startswith("._") or "__macosx" in low_parts:
                    continue
                dsp = analyze_sfx_dsp(af, tmp_dir)
                if not dsp:
                    continue
                cat, score = classify_sfx_candidate(af, dsp)
                if cat and score > 0:
                    candidates_by_cat[cat].append((score, af, dsp, pack_path.name))

        # Convert top candidates per category to assets_vault/sfx/<cat>/ AND remotion_studio/public/sfx/<cat>/
        for cat in SFX_CATEGORIES:
            ranked = sorted(candidates_by_cat[cat], key=lambda item: item[0], reverse=True)
            cat_vault = sfx_vault_dir / cat
            cat_pub = pub_sfx_dir / cat
            cat_vault.mkdir(parents=True, exist_ok=True)
            cat_pub.mkdir(parents=True, exist_ok=True)

            # Clear old synthetic files in category folder so studio sounds stay pure
            for old_f in list(cat_vault.glob("*.wav")) + list(cat_pub.glob("*.wav")):
                if old_f.name.startswith("kenney_") and cat == "ui_click":
                    continue
                if cat != "ui_click" or old_f.name.startswith("99s_"):
                    old_f.unlink(missing_ok=True)

            taken = 0
            seen_stems: set[str] = set()
            for score, src_af, dsp, pack_name in ranked:
                if taken >= max_per_category:
                    break
                slug = _slugify(src_af.stem)
                if slug in seen_stems:
                    continue
                seen_stems.add(slug)
                out_name = f"99s_{slug}.wav"
                vault_wav = cat_vault / out_name
                if not _convert_sfx_to_vault(src_af, vault_wav, cat, dsp):
                    continue
                pub_wav = cat_pub / out_name
                shutil.copy2(vault_wav, pub_wav)
                peak_fr, final_dur = _wav_peak_frames(vault_wav, fps=fps)
                sfx_pools[cat].append(
                    {
                        "file": f"sfx/{cat}/{out_name}",
                        "path": str(vault_wav),
                        "public_path": str(pub_wav),
                        "category": cat,
                        "source": "99sounds",
                        "pack": pack_name,
                        "orig_name": src_af.name,
                        "score": score,
                        "duration_sec": final_dur,
                        "peak_offset_frames": peak_fr,
                        "spectral_centroid_hz": dsp["spectral_centroid_hz"],
                        "low_freq_ratio": dsp["low_freq_ratio"],
                    }
                )
                taken += 1

        # Guarantee clean ui_click taps >= 4 by keeping Kenney CC0 clean clicks if needed
        existing_kenney = sorted((sfx_vault_dir / "ui_click").glob("kenney_*.wav"))
        if len(sfx_pools["ui_click"]) < 5 and existing_kenney:
            for k_wav in existing_kenney[: max(0, 6 - len(sfx_pools["ui_click"]))]:
                k_pub = pub_sfx_dir / "ui_click" / k_wav.name
                k_pub.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(k_wav, k_pub)
                peak_fr, final_dur = _wav_peak_frames(k_wav, fps=fps)
                sfx_pools["ui_click"].append(
                    {
                        "file": f"sfx/ui_click/{k_wav.name}",
                        "path": str(k_wav),
                        "public_path": str(k_pub),
                        "category": "ui_click",
                        "source": "kenney_cc0",
                        "pack": "kenney_interface",
                        "orig_name": k_wav.name,
                        "score": 78.0,
                        "duration_sec": final_dur,
                        "peak_offset_frames": peak_fr,
                    }
                )

    # Canonical SFX mapping + aliases
    sfx_catalog: dict[str, dict[str, Any]] = {}
    alias_groups = {
        "sub_impact": ("sub_impact", "impact"),
        "whoosh_soft": ("whoosh_soft", "whoosh", "soft_whoosh", "air_whoosh"),
        "riser": ("riser",),
        "ui_click": ("ui_click", "click", "hit_punch", "shutter", "key_tick"),
        "shimmer_outro": ("shimmer_outro", "chime", "glass_chime"),
    }
    for cat in SFX_CATEGORIES:
        pool = sfx_pools.get(cat) or []
        if not pool:
            continue
        primary = pool[0]
        pub_alias_files = {
            "sub_impact": "impact.wav",
            "whoosh_soft": "whoosh.wav",
            "riser": "riser.wav",
            "ui_click": "click.wav",
            "shimmer_outro": "chime.wav",
        }
        canonical_name = pub_alias_files[cat]
        shutil.copy2(primary["path"], pub_sfx_dir / canonical_name)
        shutil.copy2(primary["path"], sfx_vault_dir / canonical_name)
        for alias in alias_groups[cat]:
            sfx_catalog[alias] = {
                "file": primary["file"],
                "path": primary["path"],
                "source": primary["source"],
                "peak_offset_frames": primary["peak_offset_frames"],
                "duration_sec": primary["duration_sec"],
                "variations": [
                    {
                        "file": item["file"],
                        "path": item["path"],
                        "peak_offset_frames": item["peak_offset_frames"],
                        "duration_sec": item["duration_sec"],
                        "source": item["source"],
                    }
                    for item in pool
                ],
            }

    # Preserve existing cataloged tracks then scan assets_vault/music/ cleanly, prioritizing user MP3s
    index = load_vault_index(vault_dir)
    music_index: dict[str, Any] = {}
    old_music = dict(index.get("music") or {})

    with tempfile.TemporaryDirectory() as tmp_music_raw:
        tmp_mdir = Path(tmp_music_raw)
        raw_tracks = sorted(
            p
            for p in music_vault_dir.iterdir()
            if p.is_file()
            and not p.name.startswith(".")
            and p.suffix.lower() in (".mp3", ".wav", ".m4a", ".flac")
        )
        # Process user .mp3 first, then existing .wav slots
        raw_tracks.sort(key=lambda p: (0 if p.suffix.lower() == ".mp3" else 1, p.name.lower()))

        for track in raw_tracks:
            best_start_sec, mood, raw_dur, centroid_hz = _find_best_music_window(
                track, tmp_mdir, window_sec=38.0
            )
            seg_dur = min(38.0, max(24.0, raw_dur - best_start_sec))
            out_slug = f"{_slugify(track.stem)}.wav"
            vault_cut_wav = music_vault_dir / f".norm_{out_slug}"
            pub_wav = pub_music_dir / out_slug

            fade_out_st = max(18.0, seg_dur - 1.5)
            af = (
                f"afade=t=in:ss=0:d=0.15,"
                f"afade=t=out:st={fade_out_st:.2f}:d=1.5,"
                f"{MUSIC_LOUDNORM_FILTER}"
            )
            res = ffmpeg_engine.run_ffmpeg(
                [
                    "-ss",
                    f"{best_start_sec:.2f}",
                    "-t",
                    f"{seg_dur:.2f}",
                    "-i",
                    str(track),
                    "-af",
                    af,
                    "-ar",
                    str(SAMPLE_RATE),
                    "-ac",
                    "2",
                    "-c:a",
                    "pcm_s16le",
                    str(vault_cut_wav),
                ]
            )
            if res.returncode != 0 or not vault_cut_wav.is_file():
                continue
            shutil.copy2(vault_cut_wav, pub_wav)
            bm = analyze_beat_map(pub_wav, fps=fps)

            is_mp3 = track.suffix.lower() == ".mp3"
            prev_meta = old_music.get(track.name) or old_music.get(out_slug) or {}
            vibe_map = {
                "dark_tech": "minimal_tech",
                "energetic_percussion": "energetic_bold",
                "editorial_warm": "editorial_warm",
            }
            entry_key = out_slug
            music_index[entry_key] = {
                "file": f"music/{out_slug}",
                "path": str(vault_cut_wav),
                "public_path": str(pub_wav),
                "orig_file": track.name,
                "vibe": vibe_map.get(mood, str(prev_meta.get("vibe") or "minimal_tech")),
                "mood": mood,
                "source": "user_mp3" if is_mp3 else str(prev_meta.get("source") or "vault_wav"),
                "freesound_name": track.stem,
                "audio_qa_approved": True,
                "audio_qa_score": 10 if is_mp3 else int(prev_meta.get("audio_qa_score") or 9),
                "bpm": bm.bpm,
                "best_start_sec": best_start_sec,
                "dropFrame": bm.dropFrame,
                "drop_frame": bm.dropFrame,
                "beatFrames": bm.beatFrames,
                "spectral_centroid_hz": centroid_hz,
                "duration_sec": round(seg_dur, 2),
                "rhythmic_ok": True,
                "updated_at": time.time(),
            }
            if track.name != entry_key and not is_mp3:
                # Copy original wav name too so backwards-compatible WORLD_TO_MUSIC_FILE names work
                shutil.copy2(pub_wav, pub_music_dir / track.name)

    index["sfx"] = sfx_catalog
    index["sfx_pools"] = sfx_pools
    index["music"] = music_index
    index["raw_packs_ingested"] = [p.name for p in packs]
    save_vault_index(index, vault_dir)

    return {
        "packs": [p.name for p in packs],
        "sfx_categories": {cat: len(sfx_pools[cat]) for cat in SFX_CATEGORIES},
        "sfx_samples": {
            cat: [
                {
                    "file": item["file"],
                    "source": item["source"],
                    "duration_sec": item["duration_sec"],
                    "peak_offset_frames": item["peak_offset_frames"],
                }
                for item in sfx_pools[cat][:3]
            ]
            for cat in SFX_CATEGORIES
        },
        "music_count": len(music_index),
        "music": {
            k: {
                "file": v["file"],
                "orig_file": v["orig_file"],
                "source": v["source"],
                "mood": v["mood"],
                "bpm": v["bpm"],
                "best_start_sec": v["best_start_sec"],
                "drop_frame": v["drop_frame"],
                "beat_count": len(v["beatFrames"]),
            }
            for k, v in music_index.items()
        },
    }


def _main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    summary = ingest_audio_vault()
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    _main()
