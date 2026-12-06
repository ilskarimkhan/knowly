"""app/video_agent/reference_analyzer.py - Reference DNA Analyzer (PySceneDetect + SciPy + Gemini Video)."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import logging
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Literal

import httpx
import numpy as np
from PIL import Image
from pydantic import BaseModel, Field
from scipy.io import wavfile
from scipy.signal import butter, find_peaks, sosfilt

from app import ffmpeg_engine

_log = logging.getLogger("knowly.video_agent.reference_analyzer")

REPO_ROOT = Path(__file__).resolve().parents[2]
REFERENCES_DIR = REPO_ROOT / "references"
RAW_DIR = REFERENCES_DIR / "raw"
BLUEPRINTS_DIR = REFERENCES_DIR / "blueprints"
GAP_REPORT_PATH = REFERENCES_DIR / "gap_report.md"

StyleArchetype = Literal[
    "dark_ui_hero",
    "ultra_fast_kinetic",
    "glassy_motion",
    "hybrid_broll",
]
RefPolarity = Literal["dark", "light", "accent", "broll"]
RefLayoutVariant = Literal[
    "centered",
    "split_50_50",
    "swiss_asymmetric",
    "framed_cinema",
    "ui_zoom",
    "giant_word_mask",
]
RefTextAnim = Literal[
    "masked_rise",
    "tracking_resolve",
    "word_spotlight",
    "opposing_split",
    "beat_punch",
    "vertical_stack",
]
RefTransitionOut = Literal["hard_cut", "whip_pan", "zoom_through", "shutter_wipe"]
RefSfxCue = Literal["sub_impact", "soft_whoosh", "ui_click", "riser", "silence_drop"]


class BreathGapEvent(BaseModel):
    start_sec: float = Field(ge=0.0)
    end_sec: float = Field(ge=0.0)
    duration_sec: float = Field(ge=0.0)
    pre_peak_ratio: float = Field(default=1.0, ge=0.0)


class ReferenceShotSpec(BaseModel):
    index: int = Field(ge=0)
    start_sec: float = Field(ge=0.0)
    end_sec: float = Field(ge=0.0)
    duration_sec: float = Field(ge=0.1)
    surface_polarity: RefPolarity = "dark"
    layout_variant: RefLayoutVariant = "centered"
    camera_motion: str = "push_in"
    text_animation: RefTextAnim = "masked_rise"
    transition_out: RefTransitionOut = "hard_cut"
    sfx_cue: RefSfxCue = "sub_impact"
    has_breath_gap_before: bool = False
    notes: str = ""


class ReferenceBlueprint(BaseModel):
    slug: str
    source_title: str = ""
    source_url: str = ""
    duration_sec: float = 0.0
    style_archetype: StyleArchetype = "dark_ui_hero"
    avg_shot_duration_sec: float = 2.0
    bpm: float = 120.0
    beat_times_sec: list[float] = Field(default_factory=list)
    energy_curve: list[float] = Field(default_factory=list)
    breath_gaps: list[BreathGapEvent] = Field(default_factory=list)
    color_polarity_sequence: list[str] = Field(default_factory=list)
    shot_map: list[ReferenceShotSpec] = Field(default_factory=list)
    signature_techniques: list[str] = Field(default_factory=list)
    missing_in_remotion: list[str] = Field(default_factory=list)
    analyzed_by: str = ""
    updated_at: float = 0.0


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


def _probe_duration_sec(mp4_path: Path) -> float:
    try:
        info = ffmpeg_engine.probe_media(mp4_path)
        if info.duration_ms > 0:
            return round(info.duration_ms / 1000.0, 3)
    except Exception:
        pass
    return 0.0


def detect_shots_pyscenedetect(mp4_path: Path) -> tuple[list[dict[str, float]], float]:
    """Extracts exact shot cut timestamps using PySceneDetect ContentDetector."""
    from scenedetect import ContentDetector, SceneManager, open_video

    def _run_detect(threshold: float) -> tuple[list[dict[str, float]], float]:
        try:
            video = open_video(str(mp4_path), backend="pyav")
        except Exception:
            video = open_video(str(mp4_path))

        scene_manager = SceneManager()
        scene_manager.add_detector(ContentDetector(threshold=threshold, min_scene_len=8))
        scene_manager.detect_scenes(video, show_progress=False)
        scene_list = scene_manager.get_scene_list(start_in_scene=True)
        total_dur = 0.0
        try:
            total_dur = float(video.duration.seconds)
        except Exception:
            total_dur = _probe_duration_sec(mp4_path)

        shots: list[dict[str, float]] = []
        for idx, (start_tc, end_tc) in enumerate(scene_list):
            s_sec = round(float(start_tc.seconds), 3)
            e_sec = round(float(end_tc.seconds), 3)
            dur = round(max(0.1, e_sec - s_sec), 3)
            shots.append({"index": idx, "start_sec": s_sec, "end_sec": e_sec, "duration_sec": dur})
            total_dur = max(total_dur, e_sec)
        return shots, round(total_dur, 3)

    shots, total_dur = _run_detect(27.0)
    if total_dur <= 0.0:
        total_dur = _probe_duration_sec(mp4_path) or 30.0
    if len(shots) < 3 and total_dur > 15.0:
        retry_shots, retry_dur = _run_detect(16.0)
        if len(retry_shots) > len(shots):
            shots = retry_shots
            total_dur = max(total_dur, retry_dur)

    if not shots:
        step = 2.5
        cur = 0.0
        idx = 0
        while cur < total_dur - 0.1:
            end = min(total_dur, cur + step)
            shots.append(
                {
                    "index": idx,
                    "start_sec": round(cur, 3),
                    "end_sec": round(end, 3),
                    "duration_sec": round(max(0.2, end - cur), 3),
                }
            )
            cur = end
            idx += 1

    return shots, round(total_dur, 3)


def analyze_reference_audio(mp4_path: Path) -> dict[str, Any]:
    """Extracts audio via FFmpeg and computes BPM, beat_times_sec, energy_curve, and breath_gaps."""
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        wav_path = Path(tf.name)

    try:
        res = ffmpeg_engine.run_ffmpeg(
            [
                "-i",
                str(mp4_path),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "22050",
                "-c:a",
                "pcm_s16le",
                str(wav_path),
            ]
        )
        if res.returncode != 0 or not wav_path.exists() or wav_path.stat().st_size < 4096:
            return {
                "bpm": 120.0,
                "beat_times_sec": [],
                "energy_curve": [],
                "breath_gaps": [],
            }

        sr, data = wavfile.read(str(wav_path))
        arr = data.astype(np.float64)
        mono = np.mean(arr, axis=1) if arr.ndim == 2 else arr
        if len(mono) < sr * 2:
            return {"bpm": 120.0, "beat_times_sec": [], "energy_curve": [], "breath_gaps": []}

        peak_amp = float(np.max(np.abs(mono))) + 1e-9
        norm = mono / peak_amp
        dur_sec = len(norm) / float(sr)

        # Energy curve at 0.25s steps for compact blueprint storage
        step_sec = 0.25
        step_samples = max(1, int(sr * step_sec))
        n_steps = len(norm) // step_samples
        if n_steps > 0:
            rms_250 = np.sqrt(
                np.mean(norm[: n_steps * step_samples].reshape(n_steps, step_samples) ** 2, axis=1)
            )
            max_e = float(np.max(rms_250)) + 1e-9
            energy_curve = [round(float(x / max_e), 3) for x in rms_250]
        else:
            energy_curve = []

        # Finer 50ms RMS for accurate breath gap detection (0.20s - 1.25s silence before surge)
        gap_hop_sec = 0.05
        gap_hop = max(1, int(sr * gap_hop_sec))
        n_gap_hops = len(norm) // gap_hop
        breath_gaps: list[dict[str, float]] = []
        if n_gap_hops > 25:
            gap_rms = np.sqrt(
                np.mean(norm[: n_gap_hops * gap_hop].reshape(n_gap_hops, gap_hop) ** 2, axis=1)
            )
            nonzero = gap_rms[gap_rms > 1e-4]
            med_rms = float(np.median(nonzero)) if len(nonzero) else float(np.median(gap_rms))
            med_rms = max(med_rms, 1e-4)
            low_mask = gap_rms < (0.28 * med_rms)

            i = int(round(0.5 / gap_hop_sec))
            end_limit = n_gap_hops - int(round(1.0 / gap_hop_sec))
            while i < end_limit:
                if not low_mask[i]:
                    i += 1
                    continue
                j = i
                while j < end_limit and low_mask[j]:
                    j += 1
                span_sec = (j - i) * gap_hop_sec
                if 0.20 <= span_sec <= 1.25:
                    lookahead_end = min(n_gap_hops, j + int(round(1.5 / gap_hop_sec)))
                    post_peak = (
                        float(np.max(gap_rms[j:lookahead_end])) if lookahead_end > j else 0.0
                    )
                    ratio = round(post_peak / med_rms, 2)
                    if ratio >= 1.30:
                        breath_gaps.append(
                            {
                                "start_sec": round(i * gap_hop_sec, 3),
                                "end_sec": round(j * gap_hop_sec, 3),
                                "duration_sec": round(span_sec, 3),
                                "pre_peak_ratio": ratio,
                            }
                        )
                i = j + 1

        # Percussive onset -> BPM & beat_times_sec
        sos = butter(3, [60.0, min(2200.0, sr * 0.45)], btype="bandpass", fs=sr, output="sos")
        perc = sosfilt(sos, norm)
        hop_sec = 0.01
        hop = max(1, int(sr * hop_sec))
        n_hops = len(perc) // hop
        bpm = 120.0
        beat_times_sec: list[float] = []
        if n_hops > 40:
            rms = np.sqrt(np.mean(perc[: n_hops * hop].reshape(n_hops, hop) ** 2, axis=1))
            onset = np.maximum(0.0, np.diff(rms, prepend=rms[0]))
            med = float(np.median(onset))
            p90 = float(np.percentile(onset, 90))
            prom = max(med * 2.2, p90 * 0.35, 1e-4)
            peaks, _ = find_peaks(onset, distance=max(1, int(0.18 / hop_sec)), prominence=prom)
            if len(peaks) >= 4:
                ac = np.correlate(onset - np.mean(onset), onset - np.mean(onset), mode="full")[
                    len(onset) - 1 :
                ]
                lag_min = int(round((60.0 / 155.0) / hop_sec))
                lag_max = min(len(ac) - 1, int(round((60.0 / 82.0) / hop_sec)))
                if lag_max > lag_min:
                    best_lag = lag_min + int(np.argmax(ac[lag_min : lag_max + 1]))
                    bpm = round(60.0 / (best_lag * hop_sec), 1)
                beat_times_sec = [round(float(p * hop_sec), 3) for p in peaks[:300]]
            else:
                step_b = 60.0 / bpm
                t = 0.0
                while t < dur_sec:
                    beat_times_sec.append(round(t, 3))
                    t += step_b
        return {
            "bpm": bpm,
            "beat_times_sec": beat_times_sec,
            "energy_curve": energy_curve,
            "breath_gaps": breath_gaps[:12],
        }
    except Exception as exc:
        _log.debug("Audio DNA analysis error on %s: %s", mp4_path, exc)
        return {"bpm": 120.0, "beat_times_sec": [], "energy_curve": [], "breath_gaps": []}
    finally:
        wav_path.unlink(missing_ok=True)


def _sample_shot_luminance_polarity(mp4_path: Path, mid_sec: float) -> RefPolarity:
    """Fast deterministic brightness check when Gemini video analysis isn't available."""
    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tf:
        jpg = Path(tf.name)
    try:
        res = ffmpeg_engine.run_ffmpeg(
            [
                "-ss",
                f"{max(0.0, mid_sec):.2f}",
                "-i",
                str(mp4_path),
                "-frames:v",
                "1",
                "-vf",
                "scale=160:-2",
                str(jpg),
            ]
        )
        if res.returncode == 0 and jpg.exists():
            with Image.open(jpg) as im:
                arr = np.asarray(im.convert("L"), dtype=np.float32)
            mean_l = float(np.mean(arr))
            std_l = float(np.std(arr))
            if std_l > 62.0 and mean_l > 65.0 and mean_l < 190.0:
                return "broll"
            if mean_l >= 145.0:
                return "light"
            if std_l < 24.0 and mean_l >= 70.0:
                return "accent"
            return "dark"
    except Exception:
        pass
    finally:
        jpg.unlink(missing_ok=True)
    return "dark"


def _prepare_gemini_video_payload(mp4_path: Path) -> bytes | None:
    """Compresses reference MP4 into a compact <=8MB 480p stream for Gemini inline_data."""
    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tf:
        small_mp4 = Path(tf.name)
    try:
        res = ffmpeg_engine.run_ffmpeg(
            [
                "-i",
                str(mp4_path),
                "-t",
                "75",
                "-vf",
                "scale=-2:480",
                "-r",
                "10",
                "-c:v",
                "libx264",
                "-crf",
                "30",
                "-preset",
                "veryfast",
                "-c:a",
                "aac",
                "-b:a",
                "64k",
                "-movflags",
                "+faststart",
                str(small_mp4),
            ]
        )
        if (
            res.returncode == 0
            and small_mp4.is_file()
            and small_mp4.stat().st_size <= 8 * 1024 * 1024
        ):
            return small_mp4.read_bytes()

        # Second pass for longer / busier videos
        res2 = ffmpeg_engine.run_ffmpeg(
            [
                "-i",
                str(mp4_path),
                "-t",
                "55",
                "-vf",
                "scale=-2:360",
                "-r",
                "8",
                "-c:v",
                "libx264",
                "-crf",
                "34",
                "-preset",
                "veryfast",
                "-c:a",
                "aac",
                "-b:a",
                "48k",
                str(small_mp4),
            ]
        )
        if (
            res2.returncode == 0
            and small_mp4.is_file()
            and small_mp4.stat().st_size <= 12 * 1024 * 1024
        ):
            return small_mp4.read_bytes()
    except Exception as exc:
        _log.debug("Video compression for Gemini failed: %s", exc)
    finally:
        small_mp4.unlink(missing_ok=True)
    return None


async def _analyze_with_gemini_video(
    mp4_path: Path,
    *,
    slug: str,
    shots: list[dict[str, float]],
    audio_info: dict[str, Any],
) -> tuple[dict[str, Any] | None, str]:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or os.getenv("KNOWLY_OFFLINE", "").strip().lower() in ("1", "true", "yes"):
        return None, "offline_or_no_key"

    video_bytes = _prepare_gemini_video_payload(mp4_path)
    if not video_bytes:
        return None, "video_compress_failed"

    b64_video = base64.b64encode(video_bytes).decode("ascii")
    shots_summary = shots[:35]
    avg_dur = round(sum(s["duration_sec"] for s in shots) / max(1, len(shots)), 3)

    prompt = (
        f"You are an Apple / Linear / Anthropic Senior Film Editor & Motion Director.\n"
        f"Analyze this Product Launch reference video (`{slug}`) together with its exact PySceneDetect cuts.\n"
        f"Stats: total_shots={len(shots)}, avg_shot_duration_sec={avg_dur}, bpm={audio_info.get('bpm')}, "
        f"breath_gaps={json.dumps(audio_info.get('breath_gaps', []), ensure_ascii=False)}.\n"
        f"Detected shots (first {len(shots_summary)} of {len(shots)}):\n"
        f"{json.dumps(shots_summary, ensure_ascii=False)}\n\n"
        f"Our Remotion engine ALREADY has these scene components:\n"
        f"KineticHookScene, RapidBrollMontageScene, SplitEditorialScene, FramedCinemaScene, "
        f"SwissAsymmetricScene, MaskedTypeScene, UiMorphStageScene, RapidKineticBeatsScene, "
        f"ContrastSplitScene, FluidAuraScene, BrandLockupScene.\n\n"
        f"Return STRICT JSON matching this exact structure:\n"
        f"{{\n"
        f'  "style_archetype": "dark_ui_hero | ultra_fast_kinetic | glassy_motion | hybrid_broll",\n'
        f'  "color_polarity_sequence": ["dark" | "light" | "accent" | "broll", ...],\n'
        f'  "shot_map": [\n'
        f"    {{\n"
        f'      "index": 0,\n'
        f'      "surface_polarity": "dark | light | accent | broll",\n'
        f'      "layout_variant": "centered | split_50_50 | swiss_asymmetric | framed_cinema | ui_zoom | giant_word_mask",\n'
        f'      "camera_motion": "short phrase e.g. push_in_1.35x | whip_pan_left | static_hold | orbit_tilt",\n'
        f'      "text_animation": "masked_rise | tracking_resolve | word_spotlight | opposing_split | beat_punch | vertical_stack",\n'
        f'      "transition_out": "hard_cut | whip_pan | zoom_through | shutter_wipe",\n'
        f'      "sfx_cue": "sub_impact | soft_whoosh | ui_click | riser | silence_drop",\n'
        f'      "notes": "short 4-8 word editing note"\n'
        f"    }}\n"
        f"  ],\n"
        f'  "signature_techniques": ["3 to 5 concrete editing tricks from this exact video"],\n'
        f'  "missing_in_remotion": ["2 to 4 concrete visual/motion techniques present in this reference that our listed Remotion scenes still lack"]\n'
        f"}}"
    )

    raw_models = [
        os.getenv("GEMINI_VIDEO_DNA_MODEL", "").strip(),
        "gemini-3.5-flash-lite",
        "gemini-3.8-flash",
        os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip(),
    ]
    models = list(dict.fromkeys(m for m in raw_models if m))

    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": "video/mp4", "data": b64_video}},
                ]
            }
        ],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.15,
        },
    }

    last_err = "unknown"
    async with httpx.AsyncClient(timeout=90.0) as client:
        for model in models:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            try:
                resp = await client.post(url, json=payload)
                if resp.status_code != 200:
                    last_err = f"{model}:http_{resp.status_code}"
                    _log.warning(
                        "Gemini video DNA %s returned HTTP %s: %s",
                        model,
                        resp.status_code,
                        resp.text[:220],
                    )
                    continue
                body = resp.json()
                parts = (
                    ((body.get("candidates") or [{}])[0].get("content") or {}).get("parts")
                ) or []
                text = "".join(str(p.get("text") or "") for p in parts).strip()
                m = re.search(r"\{.*\}", text, re.DOTALL)
                if not m:
                    last_err = f"{model}:no_json"
                    continue
                parsed = json.loads(m.group(0))
                if isinstance(parsed, dict):
                    return parsed, model
            except Exception as exc:
                last_err = f"{model}:{exc}"
                _log.warning("Gemini video DNA error on %s: %s", model, exc)
    return None, last_err


def _normalize_enum(val: Any, allowed: tuple[str, ...], default: str) -> str:
    s = str(val or "").strip().lower()
    if s in allowed:
        return s
    for cand in allowed:
        if cand in s or s in cand:
            return cand
    return default


def _build_math_fallback_shot_map(
    mp4_path: Path,
    shots: list[dict[str, float]],
    breath_gaps: list[dict[str, float]],
) -> tuple[list[ReferenceShotSpec], StyleArchetype, list[str]]:
    layouts: tuple[RefLayoutVariant, ...] = (
        "centered",
        "split_50_50",
        "framed_cinema",
        "ui_zoom",
        "swiss_asymmetric",
        "giant_word_mask",
    )
    anims: tuple[RefTextAnim, ...] = (
        "beat_punch",
        "masked_rise",
        "tracking_resolve",
        "opposing_split",
        "word_spotlight",
        "vertical_stack",
    )
    trans_pool: tuple[RefTransitionOut, ...] = ("hard_cut", "whip_pan", "shutter_wipe", "hard_cut")
    out_shots: list[ReferenceShotSpec] = []
    pol_seq: list[str] = []

    for idx, raw_s in enumerate(shots[:35]):
        mid = (raw_s["start_sec"] + raw_s["end_sec"]) * 0.5
        pol = _sample_shot_luminance_polarity(mp4_path, mid)
        pol_seq.append(pol)
        has_gap = any(abs(g["end_sec"] - raw_s["start_sec"]) <= 0.45 for g in breath_gaps)
        layout: RefLayoutVariant = layouts[idx % len(layouts)]
        if idx == 0:
            layout = "centered"
        elif raw_s["duration_sec"] >= 3.2:
            layout = "ui_zoom"
        elif pol == "broll":
            layout = "framed_cinema" if idx % 2 == 0 else "split_50_50"

        out_shots.append(
            ReferenceShotSpec(
                index=idx,
                start_sec=raw_s["start_sec"],
                end_sec=raw_s["end_sec"],
                duration_sec=raw_s["duration_sec"],
                surface_polarity=pol,
                layout_variant=layout,
                camera_motion="push_in_1.25x" if layout == "ui_zoom" else "subtle_push",
                text_animation=anims[idx % len(anims)],
                transition_out=trans_pool[idx % len(trans_pool)],
                sfx_cue="silence_drop"
                if has_gap
                else ("ui_click" if layout == "ui_zoom" else "sub_impact"),
                has_breath_gap_before=has_gap,
                notes="Math + luminance fallback classification",
            )
        )

    avg_dur = sum(s["duration_sec"] for s in shots) / max(1, len(shots))
    archetype: StyleArchetype = (
        "ultra_fast_kinetic"
        if avg_dur < 1.35
        else ("hybrid_broll" if pol_seq.count("broll") >= 2 else "dark_ui_hero")
    )
    return out_shots, archetype, pol_seq


async def analyze_reference_video(
    mp4_path: Path,
    *,
    blueprints_dir: Path = BLUEPRINTS_DIR,
    manifest_entry: dict[str, Any] | None = None,
    force: bool = False,
) -> ReferenceBlueprint:
    """Runs PySceneDetect + audio DSP + Gemini Flash Video DNA analysis for a single MP4."""
    slug = mp4_path.stem
    out_path = blueprints_dir / f"{slug}.json"
    if not force and out_path.is_file():
        try:
            return ReferenceBlueprint.model_validate_json(out_path.read_text(encoding="utf-8"))
        except Exception:
            pass

    blueprints_dir.mkdir(parents=True, exist_ok=True)
    shots, total_dur = detect_shots_pyscenedetect(mp4_path)
    audio_info = analyze_reference_audio(mp4_path)
    avg_shot = round(sum(s["duration_sec"] for s in shots) / max(1, len(shots)), 3)

    gem_data, model_or_err = await _analyze_with_gemini_video(
        mp4_path,
        slug=slug,
        shots=shots,
        audio_info=audio_info,
    )

    breath_models = [
        BreathGapEvent.model_validate(g) for g in (audio_info.get("breath_gaps") or [])
    ]

    if isinstance(gem_data, dict):
        archetype = _normalize_enum(
            gem_data.get("style_archetype"),
            ("dark_ui_hero", "ultra_fast_kinetic", "glassy_motion", "hybrid_broll"),
            "dark_ui_hero",
        )
        raw_shot_map = gem_data.get("shot_map") or []
        by_idx = {
            int(item["index"]): item
            for item in raw_shot_map
            if isinstance(item, dict) and str(item.get("index", "")).isdigit()
        }
        shot_models: list[ReferenceShotSpec] = []
        pol_seq: list[str] = []
        for idx, raw_s in enumerate(shots[:35]):
            g_item = by_idx.get(idx) or (
                raw_shot_map[idx]
                if idx < len(raw_shot_map) and isinstance(raw_shot_map[idx], dict)
                else {}
            )
            pol = _normalize_enum(
                g_item.get("surface_polarity"),
                ("dark", "light", "accent", "broll"),
                "dark" if idx % 2 == 0 else "light",
            )
            layout = _normalize_enum(
                g_item.get("layout_variant"),
                (
                    "centered",
                    "split_50_50",
                    "swiss_asymmetric",
                    "framed_cinema",
                    "ui_zoom",
                    "giant_word_mask",
                ),
                "centered" if idx in (0, len(shots[:35]) - 1) else "split_50_50",
            )
            anim = _normalize_enum(
                g_item.get("text_animation"),
                (
                    "masked_rise",
                    "tracking_resolve",
                    "word_spotlight",
                    "opposing_split",
                    "beat_punch",
                    "vertical_stack",
                ),
                "masked_rise",
            )
            trans = _normalize_enum(
                g_item.get("transition_out"),
                ("hard_cut", "whip_pan", "zoom_through", "shutter_wipe"),
                "hard_cut",
            )
            sfx = _normalize_enum(
                g_item.get("sfx_cue"),
                ("sub_impact", "soft_whoosh", "ui_click", "riser", "silence_drop"),
                "sub_impact",
            )
            has_gap = any(abs(bg.end_sec - raw_s["start_sec"]) <= 0.45 for bg in breath_models)
            pol_seq.append(pol)
            shot_models.append(
                ReferenceShotSpec(
                    index=idx,
                    start_sec=raw_s["start_sec"],
                    end_sec=raw_s["end_sec"],
                    duration_sec=raw_s["duration_sec"],
                    surface_polarity=pol,  # type: ignore[arg-type]
                    layout_variant=layout,  # type: ignore[arg-type]
                    camera_motion=str(g_item.get("camera_motion") or "push_in")[:60],
                    text_animation=anim,  # type: ignore[arg-type]
                    transition_out=trans,  # type: ignore[arg-type]
                    sfx_cue="silence_drop" if has_gap else sfx,  # type: ignore[arg-type]
                    has_breath_gap_before=has_gap,
                    notes=str(g_item.get("notes") or "")[:120],
                )
            )
        gem_pol = [
            _normalize_enum(p, ("dark", "light", "accent", "broll"), "dark")
            for p in (gem_data.get("color_polarity_sequence") or [])
            if str(p).strip()
        ]
        sigs = [
            str(s).strip() for s in (gem_data.get("signature_techniques") or []) if str(s).strip()
        ][:6]
        missing = [
            str(s).strip() for s in (gem_data.get("missing_in_remotion") or []) if str(s).strip()
        ][:6]
        analyzed_by = f"gemini:{model_or_err}"
    else:
        shot_models, archetype, pol_seq = _build_math_fallback_shot_map(
            mp4_path, shots, audio_info.get("breath_gaps") or []
        )
        gem_pol = pol_seq
        sigs = [
            f"Средняя длительность кадра {avg_shot:.2f}с ({len(shots)} склеек) под {audio_info.get('bpm')} BPM",
            f"Обнаружено {len(breath_models)} пауз дыхания (breath gaps) перед пиками энергии",
            "Контрастное чередование тёмных/светлых/медиа планов на битовых склейках",
        ]
        missing = [
            "3D-параллакс изогнутых UI-слоёв со скользящим бликом стекла",
            "Динамический z-depth split с перекрывающимся курсором и док-меню",
        ]
        analyzed_by = f"math_fallback:{model_or_err}"

    bp = ReferenceBlueprint(
        slug=slug,
        source_title=str((manifest_entry or {}).get("title") or slug),
        source_url=str((manifest_entry or {}).get("source_url") or ""),
        duration_sec=total_dur,
        style_archetype=archetype,  # type: ignore[arg-type]
        avg_shot_duration_sec=avg_shot,
        bpm=float(audio_info.get("bpm") or 120.0),
        beat_times_sec=list(audio_info.get("beat_times_sec") or []),
        energy_curve=list(audio_info.get("energy_curve") or []),
        breath_gaps=breath_models,
        color_polarity_sequence=gem_pol or pol_seq,
        shot_map=shot_models,
        signature_techniques=sigs,
        missing_in_remotion=missing,
        analyzed_by=analyzed_by,
        updated_at=time.time(),
    )
    out_path.write_text(bp.model_dump_json(indent=2), encoding="utf-8")
    return bp


def generate_gap_report(
    blueprints_dir: Path = BLUEPRINTS_DIR,
    output_path: Path = GAP_REPORT_PATH,
) -> Path:
    """Generates references/gap_report.md summarizing blueprints and missing Remotion techniques."""
    bps: list[ReferenceBlueprint] = []
    if blueprints_dir.is_dir():
        for p in sorted(blueprints_dir.glob("*.json")):
            try:
                bps.append(ReferenceBlueprint.model_validate_json(p.read_text(encoding="utf-8")))
            except Exception:
                continue

    lines: list[str] = [
        "# Reference DNA — Gap Report (`references/blueprints/` vs `remotion_studio/`)",
        "",
        f"Проанализировано эталонов: **{len(bps)}**",
        "",
    ]
    if bps:
        lines.extend(
            [
                "## Сводка эталонов",
                "",
                "| Эталон | Архетип | Длительность | Кадры | Ср. шот | BPM | Breath Gaps | Анализатор |",
                "|---|---|---:|---:|---:|---:|---:|---|",
            ]
        )
        for bp in bps:
            lines.append(
                f"| `{bp.slug}` | `{bp.style_archetype}` | {bp.duration_sec:.1f}s | {len(bp.shot_map)} | "
                f"{bp.avg_shot_duration_sec:.2f}s | {bp.bpm:.1f} | {len(bp.breath_gaps)} | `{bp.analyzed_by}` |"
            )
        lines.append("")

        lines.append("## Ключевые приёмы по эталонам (`signature_techniques`)")
        lines.append("")
        for bp in bps:
            lines.append(f"### `{bp.slug}` (`{bp.style_archetype}`)")
            for tech in bp.signature_techniques:
                lines.append(f"- {tech}")
            if bp.missing_in_remotion:
                lines.append(
                    "- **Чего не хватает в Remotion:** " + "; ".join(bp.missing_in_remotion)
                )
            lines.append("")

        all_missing: list[str] = []
        seen_low: set[str] = set()
        for bp in bps:
            for item in bp.missing_in_remotion:
                key = re.sub(r"\s+", " ", item.strip().lower())
                if key and key not in seen_low:
                    seen_low.add(key)
                    all_missing.append(item.strip())

        lines.append("## Что стоит достроить в `remotion_studio/` (Consolidated Gap List)")
        lines.append("")
        for idx, item in enumerate(all_missing[:14], 1):
            lines.append(f"{idx}. {item}")
        lines.append("")
    else:
        lines.append(
            "Эталонные чертежи пока не найдены. Запустите `reference_fetcher` и `reference_analyzer`."
        )
        lines.append("")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines), encoding="utf-8")
    return output_path


async def analyze_all_references(
    *,
    raw_dir: Path = RAW_DIR,
    blueprints_dir: Path = BLUEPRINTS_DIR,
    gap_report_path: Path = GAP_REPORT_PATH,
    force: bool = False,
    target_slug: str | None = None,
) -> dict[str, Any]:
    _load_env_file()
    manifest_path = raw_dir / "manifest.json"
    manifest: dict[str, dict[str, Any]] = {}
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest = {}

    mp4s = sorted(raw_dir.glob("*.mp4")) if raw_dir.is_dir() else []
    if target_slug:
        mp4s = [p for p in mp4s if p.stem == target_slug]

    results: list[dict[str, Any]] = []
    for mp4 in mp4s:
        bp = await analyze_reference_video(
            mp4,
            blueprints_dir=blueprints_dir,
            manifest_entry=manifest.get(mp4.stem),
            force=force,
        )
        results.append(
            {
                "slug": bp.slug,
                "style_archetype": bp.style_archetype,
                "duration_sec": bp.duration_sec,
                "shots": len(bp.shot_map),
                "avg_shot_duration_sec": bp.avg_shot_duration_sec,
                "bpm": bp.bpm,
                "breath_gaps": len(bp.breath_gaps),
                "analyzed_by": bp.analyzed_by,
            }
        )

    report = generate_gap_report(blueprints_dir=blueprints_dir, output_path=gap_report_path)
    return {
        "analyzed_count": len(results),
        "blueprints": results,
        "gap_report_path": str(report),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Analyze reference MP4 videos into JSON DNA blueprints."
    )
    parser.add_argument(
        "--force", action="store_true", help="Re-analyze even if blueprint JSON exists."
    )
    parser.add_argument("--slug", default="", help="Only analyze one reference slug.")
    args = parser.parse_args()
    out = asyncio.run(analyze_all_references(force=args.force, target_slug=args.slug or None))
    print(json.dumps(out, ensure_ascii=False, indent=2))
