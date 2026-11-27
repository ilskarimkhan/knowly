"""app/video_audio_assets.py - Procedural royalty-free BGM and SFX synthesizer using NumPy."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

_MOOD_PROFILES: dict[str, dict[str, object]] = {
    "calm_academic": {
        "chords_hz": [
            (220.0, 261.63, 329.63),  # Am
            (174.61, 220.0, 261.63),  # F
            (130.81, 196.0, 261.63),  # C
            (196.0, 246.94, 293.66),  # G
        ],
        "pulse_hz": 0.8,
        "warmth": 0.22,
        "pulse_depth": 0.14,
    },
    "minimal_focus": {
        "chords_hz": [
            (196.0, 293.66, 392.0),  # G5
            (164.81, 246.94, 329.63),  # Em
            (146.83, 220.0, 293.66),  # Dm
            (174.61, 261.63, 349.23),  # F5
        ],
        "pulse_hz": 0.65,
        "warmth": 0.12,
        "pulse_depth": 0.08,
    },
    "upbeat_tech": {
        "chords_hz": [
            (261.63, 329.63, 392.0),  # C
            (220.0, 261.63, 329.63),  # Am
            (174.61, 220.0, 261.63),  # F
            (196.0, 246.94, 293.66),  # G
        ],
        "pulse_hz": 2.0,
        "warmth": 0.30,
        "pulse_depth": 0.32,
    },
    "cinematic_story": {
        "chords_hz": [
            (146.83, 174.61, 220.0),  # Dm
            (116.54, 174.61, 233.08),  # Bb
            (130.81, 196.0, 261.63),  # C
            (146.83, 220.0, 277.18),  # D-ish lift
        ],
        "pulse_hz": 0.5,
        "warmth": 0.36,
        "pulse_depth": 0.16,
    },
    "energetic_promo": {
        "chords_hz": [
            (293.66, 349.23, 440.0),  # Dm
            (233.08, 293.66, 349.23),  # Bb
            (261.63, 329.63, 392.0),  # C
            (329.63, 392.0, 493.88),  # Em
        ],
        "pulse_hz": 2.5,
        "warmth": 0.38,
        "pulse_depth": 0.38,
    },
}


def _write_stereo_wav(path: Path, stereo: np.ndarray, sample_rate: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(stereo, -0.95, 0.95)
    pcm = (clipped * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return path


def generate_procedural_bgm_wav(
    output_path: str | Path,
    *,
    mood: str = "calm_academic",
    duration_sec: float = 16.0,
    sample_rate: int = 44100,
) -> Path:
    """Synthesizes a seamless stereo ambient/electronic music loop for background ducking."""
    out = Path(output_path)
    profile = _MOOD_PROFILES.get(str(mood or "").strip().lower(), _MOOD_PROFILES["calm_academic"])
    chords: list[tuple[float, float, float]] = profile["chords_hz"]  # type: ignore[assignment]
    pulse_hz = float(profile["pulse_hz"])  # type: ignore[arg-type]
    warmth = float(profile["warmth"])  # type: ignore[arg-type]
    pulse_depth = float(profile["pulse_depth"])  # type: ignore[arg-type]

    dur = max(4.0, float(duration_sec))
    sr = max(16000, int(sample_rate))
    n_samples = int(round(dur * sr))
    t = np.linspace(0.0, dur, n_samples, endpoint=False, dtype=np.float64)

    n_chords = len(chords)
    chord_len = dur / n_chords
    left = np.zeros(n_samples, dtype=np.float64)
    right = np.zeros(n_samples, dtype=np.float64)

    for idx, freqs in enumerate(chords):
        start_s = idx * chord_len
        end_s = (idx + 1) * chord_len
        start_i = int(round(start_s * sr))
        end_i = n_samples if idx == n_chords - 1 else int(round(end_s * sr))
        if end_i <= start_i:
            continue

        seg_t = t[start_i:end_i]
        seg_len = end_i - start_i
        fade_len = min(seg_len // 4, int(0.18 * sr))
        env = np.ones(seg_len, dtype=np.float64)
        if fade_len > 1:
            ramp = np.linspace(0.0, 1.0, fade_len)
            env[:fade_len] *= ramp
            env[-fade_len:] *= ramp[::-1]

        sig_l = np.zeros(seg_len, dtype=np.float64)
        sig_r = np.zeros(seg_len, dtype=np.float64)
        for n_i, f in enumerate(freqs):
            detune = 1.0 + (0.0025 if n_i % 2 == 0 else -0.0025)
            osc_l = np.sin(2.0 * np.pi * f * seg_t)
            osc_r = np.sin(2.0 * np.pi * (f * detune) * seg_t)
            if warmth > 0:
                osc_l += warmth * 0.35 * np.sin(4.0 * np.pi * f * seg_t)
                osc_r += warmth * 0.35 * np.sin(4.0 * np.pi * (f * detune) * seg_t)
            sig_l += osc_l
            sig_r += osc_r

        # Sub-bass root support
        root = freqs[0] * 0.5
        bass = 0.45 * np.sin(2.0 * np.pi * root * seg_t)
        left[start_i:end_i] += (sig_l / len(freqs) + bass) * env
        right[start_i:end_i] += (sig_r / len(freqs) + bass) * env

    # Rhythmic/ambient breathing envelope aligned to integer loop cycles
    cycles = max(1, round(dur * pulse_hz))
    mod = 1.0 - pulse_depth * 0.5 * (1.0 - np.cos(2.0 * np.pi * cycles * (t / dur)))
    left *= mod
    right *= mod

    # Seamless boundary fade
    loop_fade = min(n_samples // 10, int(0.35 * sr))
    if loop_fade > 1:
        ramp = np.linspace(0.0, 1.0, loop_fade)
        left[:loop_fade] *= ramp
        right[:loop_fade] *= ramp
        left[-loop_fade:] *= ramp[::-1]
        right[-loop_fade:] *= ramp[::-1]

    stereo = np.stack([left, right], axis=1)
    peak = float(np.max(np.abs(stereo))) or 1.0
    stereo = stereo * (0.28 / peak)
    return _write_stereo_wav(out, stereo, sr)


def generate_transition_sfx_wav(
    output_path: str | Path,
    *,
    kind: str = "soft_whoosh",
    duration_sec: float = 0.35,
    sample_rate: int = 44100,
) -> Path:
    """Synthesizes a short soft chime/whoosh transition SFX as stereo WAV."""
    out = Path(output_path)
    dur = max(0.15, min(1.5, float(duration_sec)))
    sr = max(16000, int(sample_rate))
    n_samples = int(round(dur * sr))
    t = np.linspace(0.0, dur, n_samples, endpoint=False, dtype=np.float64)
    env = np.sin(np.pi * t / dur) ** 1.6

    if kind == "chime":
        l_sig = (np.sin(2.0 * np.pi * 660.0 * t) + 0.5 * np.sin(2.0 * np.pi * 990.0 * t)) * np.exp(
            -5.0 * t
        )
        r_sig = (np.sin(2.0 * np.pi * 663.0 * t) + 0.5 * np.sin(2.0 * np.pi * 994.0 * t)) * np.exp(
            -5.0 * t
        )
    else:  # soft_whoosh
        freq = 160.0 + 420.0 * (t / dur)
        phase = 2.0 * np.pi * np.cumsum(freq) / sr
        l_sig = np.sin(phase) * env
        r_sig = np.sin(phase + 0.35) * env

    stereo = np.stack([l_sig, r_sig], axis=1)
    peak = float(np.max(np.abs(stereo))) or 1.0
    stereo = stereo * (0.22 / peak)
    return _write_stereo_wav(out, stereo, sr)
