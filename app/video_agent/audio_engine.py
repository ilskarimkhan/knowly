"""app/video_agent/audio_engine.py - Music discovery, scipy Beat Map analysis, beat-snap & VO."""

from __future__ import annotations

import logging
import math
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, find_peaks, sosfilt

from app import ffmpeg_engine
from app.video_agent.schemas import BeatMapSpec, BespokeAudioCue, SfxEventSpec, VideoTimelineSpec
from app.video_agent.sfx_synth import SAMPLE_RATE, ensure_default_music_track

_log = logging.getLogger("knowly.video_agent.audio_engine")

_AUDIO_EXTS = (".mp3", ".wav", ".m4a", ".aac", ".ogg")


def discover_music_track(music_dir: Path) -> Path:
    """Returns a user-supplied track from music_dir if present, else generates multi-section launch score."""
    music_dir.mkdir(parents=True, exist_ok=True)
    default_name = "modern_launch_score.wav"
    candidates = sorted(
        p
        for p in music_dir.iterdir()
        if p.is_file()
        and p.suffix.lower() in _AUDIO_EXTS
        and p.name not in ("minimal_launch_pulse.wav", "modern_launch_score.wav")
    )
    if candidates:
        return candidates[0]
    return ensure_default_music_track(music_dir, filename=default_name)


def _load_mono_44k(audio_path: Path) -> tuple[np.ndarray, int]:
    """Loads WAV directly or decodes MP3/M4A via FFmpeg into a 44.1kHz mono float array."""
    suffix = audio_path.suffix.lower()
    if suffix == ".wav":
        sr, data = wavfile.read(str(audio_path))
        arr = data.astype(np.float64)
        if arr.ndim == 2:
            arr = np.mean(arr, axis=1)
        max_val = float(np.max(np.abs(arr))) or 1.0
        return arr / max_val, int(sr)

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp_wav = Path(tmp.name)
    try:
        ffmpeg_engine.run_ffmpeg(
            ["-i", str(audio_path), "-ac", "1", "-ar", str(SAMPLE_RATE), str(tmp_wav)]
        )
        sr, data = wavfile.read(str(tmp_wav))
        arr = data.astype(np.float64)
        max_val = float(np.max(np.abs(arr))) or 1.0
        return arr / max_val, int(sr)
    finally:
        tmp_wav.unlink(missing_ok=True)


def analyze_beat_map(audio_path: Path, fps: int = 30) -> BeatMapSpec:
    """Computes BPM, rhythmic beatFrames[], and main dropFrame using scipy signal processing."""
    mono, sr = _load_mono_44k(audio_path)
    duration_sec = len(mono) / max(1, sr)

    # Low-pass energy envelope emphasizing kick/sub bass (<= 180Hz) for clean beat detection
    nyq = sr * 0.5
    cutoff = min(180.0, nyq * 0.8)
    sos = butter(2, cutoff, btype="lowpass", fs=sr, output="sos")
    low_band = sosfilt(sos, mono)

    hop_sec = 0.01  # 100 Hz envelope frame rate
    hop_samples = max(1, int(sr * hop_sec))
    n_hops = len(low_band) // hop_samples
    if n_hops < 20:
        step = max(1, int(round(0.5 * fps)))
        return BeatMapSpec(
            bpm=120.0,
            beatFrames=list(range(0, max(fps * 30, step), step)),
            dropFrame=8 * fps,
        )

    trimmed = low_band[: n_hops * hop_samples].reshape(n_hops, hop_samples)
    low_rms = np.sqrt(np.mean(trimmed**2, axis=1))
    full_trimmed = mono[: n_hops * hop_samples].reshape(n_hops, hop_samples)
    full_rms = np.sqrt(np.mean(full_trimmed**2, axis=1))

    # Onset strength = positive first-order difference of bass energy
    onset = np.maximum(0.0, np.diff(low_rms, prepend=low_rms[0]))

    # Autocorrelation BPM estimation across 85..160 BPM
    env_rate = 1.0 / hop_sec
    ac = np.correlate(onset - np.mean(onset), onset - np.mean(onset), mode="full")[n_hops - 1 :]
    min_lag = int(round((60.0 / 160.0) * env_rate))
    max_lag = int(round((60.0 / 85.0) * env_rate))
    bpm = 120.0
    if max_lag > min_lag and max_lag < len(ac):
        best_lag = min_lag + int(np.argmax(ac[min_lag : max_lag + 1]))
        bpm = round(60.0 * env_rate / max(1, best_lag), 1)
        if bpm < 90.0:
            bpm = round(bpm * 2.0, 1)
        elif bpm > 155.0:
            bpm = round(bpm * 0.5, 1)

    min_beat_dist = max(1, int(round((60.0 / max(bpm, 80.0)) * env_rate * 0.78)))
    prom = float(np.percentile(onset, 72)) * 0.45
    peaks, _ = find_peaks(onset, distance=min_beat_dist, prominence=max(prom, 1e-5))

    beat_frames = sorted(
        {int(round((p * hop_sec) * fps)) for p in peaks if 0 <= p * hop_sec <= duration_sec}
    )
    if not beat_frames or beat_frames[0] > fps:
        beat_period_frames = (60.0 / bpm) * fps
        beat_frames = [
            int(round(k * beat_period_frames))
            for k in range(int(duration_sec * fps / max(1.0, beat_period_frames)) + 1)
        ]

    # Detect main drop: largest sustained 2s RMS energy jump in the first half (4s..16s)
    win_hops = int(round(2.0 * env_rate))
    drop_frame = int(round(8.0 * fps))
    if n_hops > win_hops * 3:
        best_ratio = 0.0
        search_start = int(round(3.5 * env_rate))
        search_end = min(n_hops - win_hops, int(round(16.0 * env_rate)))
        for idx in range(max(win_hops, search_start), max(search_start + 1, search_end)):
            prev_e = float(np.mean(full_rms[idx - win_hops : idx])) + 1e-6
            next_e = float(np.mean(full_rms[idx : idx + win_hops]))
            ratio = next_e / prev_e
            if ratio > best_ratio:
                best_ratio = ratio
                raw_drop_frame = int(round((idx * hop_sec) * fps))
                if beat_frames:
                    drop_frame = min(beat_frames, key=lambda bf: abs(bf - raw_drop_frame))
                else:
                    drop_frame = raw_drop_frame

    return BeatMapSpec(bpm=float(bpm), beatFrames=beat_frames, dropFrame=max(fps * 3, drop_frame))


def _nearest_beat(target: int, beat_frames: list[int], min_val: int, max_val: int) -> int:
    candidates = [b for b in beat_frames if min_val <= b <= max_val]
    if not candidates:
        return max(min_val, min(target, max_val))
    return min(candidates, key=lambda b: abs(b - target))


def snap_timeline_to_beats(
    spec: VideoTimelineSpec,
    beat_map: BeatMapSpec,
    sfx_catalog: dict[str, dict[str, Any]],
) -> VideoTimelineSpec:
    """Snaps scene cut points to beatFrames and aligns SFX amplitude peaks cleanly onto hits."""
    fps = spec.fps
    beat_frames = beat_map.beatFrames or [
        int(round(k * (60.0 / max(80.0, beat_map.bpm)) * fps)) for k in range(120)
    ]
    spec.beatMap = beat_map

    if not spec.scenes:
        return spec

    # 1. Snap cumulative timeline cuts onto musical beats while respecting zero-dead-pause rhythms
    n_scenes = len(spec.scenes)
    prev_end_effective = 0
    for idx, scene in enumerate(spec.scenes):
        is_cut = scene.transitionType in ("cut", "hard_cut", "zoom_cut") or idx == n_scenes - 1
        trans = 0 if is_cut else scene.transitionDurationInFrames

        if scene.type == "RapidKineticBeatsScene" and scene.rapidBeats:
            rapid_sum = sum(rb.durationInFrames for rb in scene.rapidBeats)
            min_dur = max(60, rapid_sum - 12)
        elif scene.type == "staccato_stutter":
            min_dur = 27
        elif scene.type == "BrandLockupScene":
            min_dur = 3 * fps
        elif scene.type in ("UiMorphStageScene", "wireframe_split_ui"):
            min_dur = int(round(3.8 * fps))
        else:
            min_dur = int(round(1.6 * fps))

        desired_dur = (
            min(39, max(27, scene.durationInFrames))
            if scene.type == "staccato_stutter"
            else max(min_dur, scene.durationInFrames)
        )
        if idx < n_scenes - 1:
            ideal_cut = prev_end_effective + desired_dur - trans
            if (
                idx + 1 < n_scenes
                and spec.scenes[idx + 1].type in ("FluidAuraScene", "AbstractRevealScene")
                and abs(ideal_cut - beat_map.dropFrame) <= int(2.5 * fps)
            ):
                ideal_cut = beat_map.dropFrame
            snapped_cut = _nearest_beat(
                ideal_cut,
                beat_frames,
                min_val=prev_end_effective + min_dur - trans,
                max_val=prev_end_effective + desired_dur + int(0.8 * fps) - trans,
            )
            scene.durationInFrames = max(min_dur, snapped_cut - prev_end_effective + trans)
            prev_end_effective = snapped_cut
        else:
            snapped_end = _nearest_beat(
                prev_end_effective + desired_dur,
                beat_frames,
                min_val=prev_end_effective + min_dur,
                max_val=prev_end_effective + desired_dur + int(1.0 * fps),
            )
            scene.durationInFrames = max(min_dur, snapped_end - prev_end_effective)

    # 2. Compute exact scene start frames matching TransitionSeries overlap
    starts: list[int] = []
    cur = 0
    for idx, scene in enumerate(spec.scenes):
        starts.append(cur)
        is_cut = scene.transitionType in ("cut", "hard_cut", "zoom_cut") or idx == n_scenes - 1
        trans = 0 if is_cut else scene.transitionDurationInFrames
        cur += max(1, scene.durationInFrames - trans)

    # 3. Build studio SFX layers (impact, whoosh, click, riser, chime, shutter - rotating pool variations)
    sfx_events: list[SfxEventSpec] = []
    cue_aliases = {
        "sub_impact": ("sub_impact", "impact"),
        "air_whoosh": ("whoosh_soft", "whoosh", "air_whoosh", "soft_whoosh"),
        "soft_whoosh": ("whoosh_soft", "whoosh", "air_whoosh", "soft_whoosh"),
        "ui_click": ("ui_click", "click", "hit_punch"),
        "hit_punch": ("ui_click", "hit_punch", "click"),
        "key_tick": ("ui_click", "click"),
        "riser": ("riser",),
        "chime": ("shimmer_outro", "chime", "glass_chime"),
        "shimmer_outro": ("shimmer_outro", "chime", "glass_chime"),
        "shutter": ("ui_click", "shutter", "click"),
    }
    var_counters: dict[str, int] = {}

    def _lookup_sfx(name: str) -> dict[str, Any] | None:
        for alias in cue_aliases.get(name, (name,)):
            if alias in sfx_catalog and sfx_catalog[alias]:
                return sfx_catalog[alias]
        return None

    def _add_sfx(name: str, target_hit_frame: int, volume: float) -> None:
        meta = _lookup_sfx(name)
        if not meta:
            return
        variations = meta.get("variations")
        chosen_file = str(meta["file"])
        peak_off = int(meta.get("peak_offset_frames", 0))
        if isinstance(variations, list) and variations:
            idx_v = var_counters.get(name, 0) % len(variations)
            var_counters[name] = idx_v + 1
            v_item = variations[idx_v]
            if isinstance(v_item, dict) and v_item.get("file"):
                chosen_file = str(v_item["file"])
                peak_off = int(v_item.get("peak_offset_frames", peak_off))
        start_f = max(0, int(target_hit_frame) - peak_off)
        sfx_events.append(
            SfxEventSpec(
                id=f"{name}_{len(sfx_events)}_{target_hit_frame}",
                file=chosen_file,
                startFrame=start_f,
                volume=volume,
                peakOffsetFrames=peak_off,
            )
        )

    _add_sfx("sub_impact", 2, 0.72)

    for idx, scene in enumerate(spec.scenes):
        sc_start = starts[idx]
        prev_trans = spec.scenes[idx - 1].transitionType if idx > 0 else "hard_cut"
        if idx > 0 and prev_trans in ("whip_pan", "shutter_wipe", "wipe", "slide", "zoom_cut"):
            _add_sfx("air_whoosh", sc_start, 0.42)
        elif idx > 0 and scene.type in ("ContrastSplitScene", "BrandLockupScene"):
            _add_sfx("sub_impact", sc_start, 0.68)

        if (
            scene.type in ("RapidBrollMontageScene", "subsecond_macro_montage")
            and scene.montageClips
        ):
            mc_cur = sc_start
            for m_i, mc in enumerate(scene.montageClips):
                if m_i > 0:
                    _add_sfx(
                        "shutter" if scene.type == "subsecond_macro_montage" else "air_whoosh",
                        mc_cur,
                        0.40,
                    )
                mc_cur += mc.durationInFrames

        if scene.type == "staccato_stutter":
            seg = max(9, scene.durationInFrames // 3)
            _add_sfx("shutter", sc_start, 0.52)
            _add_sfx("sub_impact", sc_start + seg, 0.68)
            _add_sfx("sub_impact", sc_start + seg * 2, 0.78)

        if scene.type in ("FluidAuraScene", "AbstractRevealScene", "MaskedTypeScene"):
            riser_meta = _lookup_sfx("riser")
            riser_dur = float((riser_meta or {}).get("duration_sec") or 1.8)
            if riser_meta and sc_start > int(riser_dur * fps * 0.7):
                _add_sfx("riser", max(8, sc_start - 2), 0.44)
            _add_sfx("sub_impact", sc_start, 0.76)

        if scene.type in ("UiMorphStageScene", "Continuous3DUiWorld"):
            type_start = sc_start + int(0.9 * fps)
            click_off = int(getattr(scene, "clickFrameOffset", int(scene.durationInFrames * 0.45)))
            tick_step = max(5, int(round(0.28 * fps)))
            for t_idx in range(4):
                tick_f = type_start + t_idx * tick_step
                if tick_f < sc_start + click_off - 6:
                    _add_sfx("ui_click", tick_f, 0.36)
            _add_sfx("ui_click", sc_start + min(click_off, scene.durationInFrames - 20), 0.56)
            _add_sfx("shimmer_outro", sc_start + int(scene.durationInFrames * 0.72), 0.48)

        if scene.type == "wireframe_split_ui":
            _add_sfx("shutter", sc_start + 13, 0.34)
            type_start = sc_start + 16
            tick_step = max(4, int(round(0.26 * fps)))
            for t_idx in range(3):
                _add_sfx("ui_click", type_start + t_idx * tick_step, 0.24)
            _add_sfx("ui_click", sc_start + int(scene.durationInFrames * 0.48), 0.46)

        if scene.type == "RapidKineticBeatsScene" and scene.rapidBeats:
            rb_cursor = sc_start
            for b_i, rb in enumerate(scene.rapidBeats):
                _add_sfx(
                    "sub_impact" if b_i == 0 else "ui_click", rb_cursor, 0.54 if b_i == 0 else 0.32
                )
                rb_cursor += rb.durationInFrames

        if scene.type == "BentoFeatureGridScene":
            n_cards = max(2, min(4, len(scene.bentoItems) or 3))
            step_f = max(4, int(round(0.28 * fps)))
            for c_idx in range(n_cards):
                _add_sfx("ui_click", sc_start + int(0.25 * fps) + c_idx * step_f, 0.32)

    for gap in spec.breathGaps:
        _add_sfx(
            "ui_click",
            gap.startFrame + 3,
            0.54,
        )
        _add_sfx("sub_impact", gap.endFrame, 0.82)

    if spec.scenes and spec.scenes[-1].type == "BrandLockupScene":
        _add_sfx("shimmer_outro", starts[-1] + 4, 0.54)

    spec.musicVolume = 0.45
    spec.sfxEvents = sorted(sfx_events, key=lambda e: e.startFrame)
    return spec


def compute_bar_frames(
    beat_frames: list[int],
    bpm: float,
    *,
    fps: int = 30,
    total_frames: int = 900,
) -> list[int]:
    """Returns 4-beat bar boundary frames aligned to detected beats."""
    clean_beats = sorted({int(b) for b in beat_frames if b >= 0})
    if len(clean_beats) >= 8:
        bars = [clean_beats[i] for i in range(0, len(clean_beats), 4)]
        if bars and bars[0] > 0:
            bars.insert(0, 0)
        return bars
    beat_step = (60.0 / max(90.0, min(145.0, bpm or 120.0))) * fps
    bar_step = beat_step * 4.0
    return [int(round(k * bar_step)) for k in range(int(total_frames / max(1.0, bar_step)) + 2)]


BESPOKE_SFX_VOLUMES: dict[str, float] = {
    "soft_whoosh": 0.28,
    "clean_sub": 0.42,
    "ui_click": 0.35,
    "gentle_rise": 0.30,
}


def plan_bespoke_audio_mix(
    scene_starts: list[int],
    scene_durations: list[int],
    preferred_cues: list[str],
    sfx_catalog: dict[str, dict[str, Any]],
    *,
    fps: int = 30,
    hero_scene_index: int = 2,
    breath_gap_start_frame: int = 0,
    breath_gap_end_frame: int = 0,
) -> list[BespokeAudioCue]:
    """Schedules clean peak-aligned SFX on 50-60% of key scene cuts (max 1 SFX per cut)."""
    aliases = {
        "soft_whoosh": ("soft_whoosh", "whoosh_soft", "whoosh"),
        "clean_sub": ("clean_sub", "sub_impact", "impact"),
        "ui_click": ("ui_click", "click"),
        "gentle_rise": ("gentle_rise", "riser"),
    }
    var_idx: dict[str, int] = {}

    def _pick_cue(kind: str) -> tuple[str, int, float] | None:
        for key in aliases.get(kind, (kind,)):
            meta = sfx_catalog.get(key)
            if not isinstance(meta, dict):
                continue
            vars_list = meta.get("variations")
            if isinstance(vars_list, list) and vars_list:
                idx = var_idx.get(kind, 0) % len(vars_list)
                var_idx[kind] = idx + 1
                item = vars_list[idx]
                if isinstance(item, dict) and item.get("file"):
                    return (
                        str(item["file"]),
                        int(item.get("peak_offset_frames") or 0),
                        float(item.get("duration_sec") or 1.2),
                    )
            if meta.get("file"):
                return (
                    str(meta["file"]),
                    int(meta.get("peak_offset_frames") or 0),
                    float(meta.get("duration_sec") or 1.2),
                )
        return None

    cues: list[BespokeAudioCue] = []
    n_scenes = len(scene_starts)
    if n_scenes == 0:
        return cues

    # Keep active cut SFX strictly around 50-60% of scene transitions (max 1 per cut)
    target_cuts = max(2, min(n_scenes, round(n_scenes * 0.56)))
    chosen_cuts: set[int] = {0, min(hero_scene_index, n_scenes - 1), n_scenes - 1}
    for i in range(1, n_scenes - 1):
        if len(chosen_cuts) >= target_cuts:
            break
        pref = preferred_cues[i] if i < len(preferred_cues) else "none"
        if pref != "none" and (i - 1 not in chosen_cuts or i == hero_scene_index):
            chosen_cuts.add(i)
    for i in range(1, n_scenes - 1):
        if len(chosen_cuts) >= target_cuts:
            break
        chosen_cuts.add(i)

    for idx in sorted(chosen_cuts):
        start_f = scene_starts[idx]
        pref = preferred_cues[idx] if idx < len(preferred_cues) else "none"
        if idx == 0:
            kind = "clean_sub"
        elif idx == hero_scene_index:
            kind = "clean_sub"
        elif idx == n_scenes - 1:
            kind = "clean_sub" if pref in ("none", "clean_sub") else pref
        else:
            kind = (
                pref
                if pref in BESPOKE_SFX_VOLUMES
                else ("soft_whoosh" if idx % 2 == 1 else "ui_click")
            )

        picked = _pick_cue(kind)
        if not picked:
            continue
        file_rel, peak_off, dur_sec = picked
        event_f = start_f if idx > 0 else 2
        from_f = max(0, event_f - peak_off)
        dur_f = max(12, min(int(round(dur_sec * fps)) + 4, 75))
        cues.append(
            BespokeAudioCue(
                id=f"sfx_{idx}_{kind}",
                cue_type=kind,
                file=file_rel,
                event_frame=event_f,
                peak_offset_frames=peak_off,
                from_frame=from_f,
                duration_frames=dur_f,
                volume=BESPOKE_SFX_VOLUMES.get(kind, 0.32),
            )
        )

    # Optional gentle riser leading into hero breath gap
    if breath_gap_start_frame > int(1.2 * fps):
        riser = _pick_cue("gentle_rise")
        if riser:
            file_rel, peak_off, dur_sec = riser
            dur_f = max(24, min(int(round(dur_sec * fps)), 54))
            event_f = max(8, breath_gap_start_frame - 2)
            from_f = max(0, event_f - peak_off if peak_off > 6 else event_f - int(dur_f * 0.8))
            cues.append(
                BespokeAudioCue(
                    id="sfx_hero_gentle_rise",
                    cue_type="gentle_rise",
                    file=file_rel,
                    event_frame=event_f,
                    peak_offset_frames=peak_off,
                    from_frame=from_f,
                    duration_frames=dur_f,
                    volume=BESPOKE_SFX_VOLUMES["gentle_rise"],
                )
            )

    return sorted(cues, key=lambda c: c.from_frame)


async def _transcribe_groq_whisper_words(
    wav_path: Path, language: str = "ru"
) -> list[dict[str, Any]]:
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    if not groq_key or os.getenv("KNOWLY_OFFLINE") == "1":
        return []
    url = "https://api.groq.com/openai/v1/audio/transcriptions"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(45.0, connect=8.0)) as client:
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {groq_key}"},
                data={
                    "model": os.getenv("GROQ_STT_MODEL", "whisper-large-v3-turbo"),
                    "response_format": "verbose_json",
                    "timestamp_granularities[]": "word",
                    "language": language,
                },
                files={"file": (wav_path.name, wav_path.read_bytes(), "audio/wav")},
            )
            resp.raise_for_status()
            return list(resp.json().get("words") or [])
    except Exception as exc:
        _log.debug("Groq Whisper timestamps skipped: %s", exc)
        return []


async def synthesize_voiceover_track(
    scenes_narration: list[str],
    *,
    voiceover_dir: Path,
    language: str = "ru",
    job_id: str = "",
) -> dict[str, Any] | None:
    """Optional edge-tts voiceover with FFmpeg silence trim + optional Groq Whisper word sync."""
    script = " ... ".join(s.strip() for s in scenes_narration if s.strip()).strip()
    if not script:
        return None
    from app.voice_tts import synthesize_speech_with_timings

    voiceover_dir.mkdir(parents=True, exist_ok=True)
    raw_mp3 = voiceover_dir / f"{job_id or uuid.uuid4().hex[:8]}_raw.mp3"
    clean_wav = voiceover_dir / f"{job_id or uuid.uuid4().hex[:8]}.wav"

    res = await synthesize_speech_with_timings(
        text=script,
        output_path=raw_mp3,
        language="kk" if language == "kk" else ("en" if language == "en" else "ru"),
        rate="+4%",
    )
    if not raw_mp3.is_file() or raw_mp3.stat().st_size == 0:
        return None

    # Trim dead leading/trailing silence and convert to stereo 44.1kHz WAV
    ffmpeg_engine.run_ffmpeg(
        [
            "-i",
            str(raw_mp3),
            "-af",
            "silenceremove=start_periods=1:start_duration=0.05:start_threshold=-45dB,"
            "areverse,silenceremove=start_periods=1:start_duration=0.08:start_threshold=-45dB,areverse",
            "-ac",
            "2",
            "-ar",
            str(SAMPLE_RATE),
            str(clean_wav),
        ]
    )
    raw_mp3.unlink(missing_ok=True)
    probe = ffmpeg_engine.probe_media(clean_wav)
    whisper_words = await _transcribe_groq_whisper_words(clean_wav, language=language)
    return {
        "file": f"voiceover/{clean_wav.name}",
        "duration_ms": probe.duration_ms,
        "word_count": len(res.word_timings),
        "whisper_words": whisper_words,
    }


def compute_beat_count(duration_sec: float, bpm: float) -> int:
    return max(1, int(math.floor(duration_sec * (bpm / 60.0))))


def plan_kinetic_audio_events(
    storyboard: Any,
    sfx_catalog: dict[str, dict[str, Any]],
    *,
    fps: int = 30,
) -> list[BespokeAudioCue]:
    """Audio-Text Event Lock: schedules peak-aligned micro-SFX onto every kinetic text motion event."""
    aliases = {
        "soft_whoosh": ("soft_whoosh", "whoosh_soft", "whoosh"),
        "clean_sub": ("clean_sub", "sub_impact", "impact"),
        "ui_click": ("ui_click", "click", "ui_tap", "hit_punch", "pop"),
        "ui_tap": ("ui_click", "click"),
        "pop": ("ui_click", "click"),
        "gentle_rise": ("gentle_rise", "riser"),
    }
    var_idx: dict[str, int] = {}

    def _pick(kind: str) -> tuple[str, str, int, float] | None:
        canonical = (
            "ui_click"
            if kind in ("ui_click", "ui_tap", "pop", "tick", "click")
            else (
                "clean_sub"
                if kind in ("clean_sub", "sub_impact", "impact")
                else ("gentle_rise" if kind in ("gentle_rise", "riser") else "soft_whoosh")
            )
        )
        for key in aliases.get(kind, (canonical,)):
            meta = sfx_catalog.get(key)
            if not isinstance(meta, dict):
                continue
            vars_list = meta.get("variations")
            if isinstance(vars_list, list) and vars_list:
                idx = var_idx.get(canonical, 0) % len(vars_list)
                var_idx[canonical] = idx + 1
                item = vars_list[idx]
                if isinstance(item, dict) and item.get("file"):
                    return (
                        canonical,
                        str(item["file"]),
                        int(item.get("peak_offset_frames") or 0),
                        float(item.get("duration_sec") or 0.6),
                    )
            if meta.get("file"):
                return (
                    canonical,
                    str(meta["file"]),
                    int(meta.get("peak_offset_frames") or 0),
                    float(meta.get("duration_sec") or 0.6),
                )
        return None

    cues: list[BespokeAudioCue] = []
    last_frame_by_kind: dict[str, int] = {}
    scenes = list(getattr(storyboard, "scenes", []) or [])

    for sc_idx, sc in enumerate(scenes):
        sc_start = int(getattr(sc, "start_frame", 0) or 0)
        sc_events = list(getattr(sc, "sfx_events", []) or [])
        if not sc_events:
            # Synthesize default text event based on kinetic_primitive
            prim = str(getattr(sc, "kinetic_primitive", "") or "")
            if prim in ("ZDepthSlamIn", "ZDepthFlyThrough"):
                sc_events = [{"frame_offset": 0, "sfx_type": "clean_sub", "volume": 0.45}]
            elif prim in ("WordKickSwap", "MaskedWipeInvert"):
                sc_events = [
                    {
                        "frame_offset": max(12, int(sc.duration_frames * 0.45)),
                        "sfx_type": "soft_whoosh",
                        "volume": 0.25,
                    }
                ]
            elif prim == "PunchLockupFinale":
                gap_off = max(
                    6, int(getattr(storyboard, "breath_gap_end_frame", sc_start + 9)) - sc_start
                )
                sc_events = [{"frame_offset": gap_off, "sfx_type": "clean_sub", "volume": 0.45}]
            elif prim == "InlineObjectPop":
                sc_events = [
                    {
                        "frame_offset": max(10, int(sc.duration_frames * 0.38)),
                        "sfx_type": "ui_click",
                        "volume": 0.35,
                    }
                ]

        for ev_idx, ev in enumerate(sc_events):
            if not isinstance(ev, dict):
                continue
            off = int(ev.get("frame_offset") or ev.get("frame") or 0)
            raw_kind = str(ev.get("sfx_type") or "ui_click")
            picked = _pick(raw_kind)
            if not picked:
                continue
            canonical, file_rel, peak_off, dur_sec = picked
            event_f = max(0, sc_start + off)
            prev_f = last_frame_by_kind.get(canonical, -100)
            if abs(event_f - prev_f) < 4:
                continue
            last_frame_by_kind[canonical] = event_f

            from_f = max(0, event_f - peak_off)
            dur_f = max(8, min(int(round(dur_sec * fps)) + 4, 60))
            default_vol = (
                0.45
                if canonical == "clean_sub"
                else (
                    0.25
                    if canonical == "soft_whoosh"
                    else (0.30 if canonical == "gentle_rise" else 0.32)
                )
            )
            vol = float(ev.get("volume") or default_vol)
            vol = max(0.15, min(0.45, vol))

            cues.append(
                BespokeAudioCue(
                    id=f"ksfx_{sc_idx}_{ev_idx}_{canonical}",
                    cue_type=canonical,
                    file=file_rel,
                    event_frame=event_f,
                    peak_offset_frames=peak_off,
                    from_frame=from_f,
                    duration_frames=dur_f,
                    volume=vol,
                )
            )

    return sorted(cues, key=lambda c: c.from_frame)
