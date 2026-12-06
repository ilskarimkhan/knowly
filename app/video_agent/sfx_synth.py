"""app/video_agent/sfx_synth.py - Low-hiss studio SFX & multi-section launch score synthesizer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, sosfilt

SAMPLE_RATE = 44100


def normalize_audio_dbfs(audio: np.ndarray, target_dbfs: float) -> np.ndarray:
    """RMS-normalizes audio to target_dbfs with soft peak protection so no distortion occurs."""
    arr = np.asarray(audio, dtype=np.float64)
    rms = float(np.sqrt(np.mean(arr**2)))
    if rms < 1e-8:
        return arr
    target_rms = 10.0 ** (target_dbfs / 20.0)
    gain = min(target_rms / rms, 0.92 / (float(np.max(np.abs(arr))) + 1e-9))
    scaled = np.tanh(arr * gain * 0.98) * 0.96
    return scaled


def _write_stereo_wav(path: Path, stereo: np.ndarray) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(stereo, -0.98, 0.98)
    pcm16 = (clipped * 32767.0).astype(np.int16)
    wavfile.write(str(path), SAMPLE_RATE, pcm16)
    return path


def _mono_to_stereo(mono: np.ndarray, width_delay_samples: int = 0) -> np.ndarray:
    if width_delay_samples > 0 and len(mono) > width_delay_samples:
        right = np.concatenate([np.zeros(width_delay_samples), mono[:-width_delay_samples]])
    else:
        right = mono
    return np.stack([mono, right], axis=1)


def compute_peak_offset_frames(signal_data: np.ndarray, fps: int = 30) -> int:
    mono = np.mean(np.abs(signal_data), axis=1) if signal_data.ndim == 2 else np.abs(signal_data)
    win = max(1, int(SAMPLE_RATE * 0.008))
    kernel = np.ones(win, dtype=np.float64) / win
    env = np.convolve(mono, kernel, mode="same")
    idx = int(np.argmax(env))
    return int(round((idx / SAMPLE_RATE) * fps))


def _warm_filtered_noise(n_samples: int, seed: int, cutoff_hz: float = 1200.0) -> np.ndarray:
    """Generates silky dark brown/low-passed noise with ZERO harsh high-frequency hiss."""
    rng = np.random.default_rng(seed)
    white = rng.standard_normal(n_samples)
    # Integrate for -6dB/oct brown tilt, remove DC, then apply 4th-order Butterworth lowpass
    brown = np.cumsum(white)
    brown -= np.linspace(brown[0], brown[-1], len(brown))
    sos = butter(4, [90.0, cutoff_hz], btype="bandpass", fs=SAMPLE_RATE, output="sos")
    filtered = sosfilt(sos, brown)
    peak = float(np.max(np.abs(filtered))) + 1e-9
    return filtered / peak


def generate_sfx_catalog(sfx_dir: Path, fps: int = 30) -> dict[str, dict[str, Any]]:
    """Synthesizes studio-grade, zero-hiss SFX WAVs normalized to -6 dBFS with exact peak frames."""
    sfx_dir.mkdir(parents=True, exist_ok=True)
    catalog: dict[str, dict[str, Any]] = {}

    # 1. sub_impact.wav (deep warm sub drop 105Hz -> 34Hz + subtle warm body transient)
    dur_sub = 1.15
    t = np.linspace(0.0, dur_sub, int(SAMPLE_RATE * dur_sub), endpoint=False)
    freq = 34.0 + 71.0 * np.exp(-t * 17.0)
    phase = 2.0 * np.pi * np.cumsum(freq) / SAMPLE_RATE
    attack = np.minimum(1.0, t / 0.012)
    decay = np.exp(-t * 3.6)
    warm_thump = _warm_filtered_noise(len(t), 101, cutoff_hz=450.0) * np.exp(-t * 34.0) * 0.25
    sub_mono = np.sin(phase) * attack * decay + warm_thump
    sub_stereo = normalize_audio_dbfs(_mono_to_stereo(sub_mono, width_delay_samples=16), -6.0)
    _write_stereo_wav(sfx_dir / "sub_impact.wav", sub_stereo)
    catalog["sub_impact"] = {
        "file": "sfx/sub_impact.wav",
        "peak_offset_frames": compute_peak_offset_frames(sub_stereo, fps=fps),
        "duration_sec": dur_sub,
    }

    # 2. air_whoosh.wav (silky dark < 1.35kHz air sweep — ZERO white-noise hiss)
    dur_whoosh = 0.52
    t_w = np.linspace(0.0, dur_whoosh, int(SAMPLE_RATE * dur_whoosh), endpoint=False)
    brown_air = _warm_filtered_noise(len(t_w), 202, cutoff_hz=1350.0)
    # Add warm resonant sub-air sweep (160Hz -> 420Hz -> 180Hz)
    env_w = np.sin(np.pi * np.clip(t_w / dur_whoosh, 0.0, 1.0)) ** 1.7
    res_freq = 160.0 + 240.0 * env_w
    res_phase = 2.0 * np.pi * np.cumsum(res_freq) / SAMPLE_RATE
    whoosh_mono = (brown_air * 0.72 + np.sin(res_phase) * 0.28) * env_w
    sos_smooth = butter(4, 1500.0, btype="lowpass", fs=SAMPLE_RATE, output="sos")
    whoosh_mono = sosfilt(sos_smooth, whoosh_mono)
    whoosh_stereo = normalize_audio_dbfs(_mono_to_stereo(whoosh_mono, width_delay_samples=38), -7.0)
    _write_stereo_wav(sfx_dir / "air_whoosh.wav", whoosh_stereo)
    catalog["air_whoosh"] = {
        "file": "sfx/air_whoosh.wav",
        "peak_offset_frames": compute_peak_offset_frames(whoosh_stereo, fps=fps),
        "duration_sec": dur_whoosh,
    }

    # 3. ui_click.wav (warm tactile wood/glass switch click)
    dur_click = 0.06
    t_c = np.linspace(0.0, dur_click, int(SAMPLE_RATE * dur_click), endpoint=False)
    click_mono = (
        np.sin(2.0 * np.pi * 1180.0 * t_c) * np.exp(-t_c * 240.0) * 0.45
        + np.sin(2.0 * np.pi * 360.0 * t_c) * np.exp(-t_c * 145.0) * 0.75
    ) * np.minimum(1.0, t_c / 0.0012)
    click_stereo = normalize_audio_dbfs(_mono_to_stereo(click_mono), -7.5)
    _write_stereo_wav(sfx_dir / "ui_click.wav", click_stereo)
    catalog["ui_click"] = {
        "file": "sfx/ui_click.wav",
        "peak_offset_frames": compute_peak_offset_frames(click_stereo, fps=fps),
        "duration_sec": dur_click,
    }

    # 4. key_tick.wav (soft mechanical damped key tap)
    dur_key = 0.04
    t_k = np.linspace(0.0, dur_key, int(SAMPLE_RATE * dur_key), endpoint=False)
    key_mono = (
        np.sin(2.0 * np.pi * 1420.0 * t_k) * np.exp(-t_k * 290.0) * 0.35
        + np.sin(2.0 * np.pi * 440.0 * t_k) * np.exp(-t_k * 180.0) * 0.55
    ) * np.minimum(1.0, t_k / 0.001)
    key_stereo = normalize_audio_dbfs(_mono_to_stereo(key_mono), -9.0)
    _write_stereo_wav(sfx_dir / "key_tick.wav", key_stereo)
    catalog["key_tick"] = {
        "file": "sfx/key_tick.wav",
        "peak_offset_frames": compute_peak_offset_frames(key_stereo, fps=fps),
        "duration_sec": dur_key,
    }

    # 5. riser.wav (1.6s warm <1.6kHz analog filter swell before drop)
    dur_riser = 1.60
    t_r = np.linspace(0.0, dur_riser, int(SAMPLE_RATE * dur_riser), endpoint=False)
    norm_r = t_r / dur_riser
    warm_r = _warm_filtered_noise(len(t_r), 505, cutoff_hz=1550.0)
    rise_freq = 95.0 + 260.0 * (norm_r**2.4)
    rise_phase = 2.0 * np.pi * np.cumsum(rise_freq) / SAMPLE_RATE
    env_r = (norm_r**2.5) * np.clip((dur_riser - t_r) / 0.03, 0.0, 1.0)
    riser_mono = (warm_r * 0.55 + np.sin(rise_phase) * 0.45) * env_r
    riser_stereo = normalize_audio_dbfs(_mono_to_stereo(riser_mono, width_delay_samples=32), -7.0)
    _write_stereo_wav(sfx_dir / "riser.wav", riser_stereo)
    catalog["riser"] = {
        "file": "sfx/riser.wav",
        "peak_offset_frames": compute_peak_offset_frames(riser_stereo, fps=fps),
        "duration_sec": dur_riser,
    }

    # 6. glass_chime.wav (warm harmonic Cmaj9 shimmer for BrandLockupScene)
    dur_chime = 2.40
    t_g = np.linspace(0.0, dur_chime, int(SAMPLE_RATE * dur_chime), endpoint=False)
    atk_g = np.minimum(1.0, t_g / 0.018)
    partials = (
        np.sin(2.0 * np.pi * 392.00 * t_g) * np.exp(-t_g * 1.7) * 0.42
        + np.sin(2.0 * np.pi * 523.25 * t_g) * np.exp(-t_g * 2.0) * 0.34
        + np.sin(2.0 * np.pi * 783.99 * t_g) * np.exp(-t_g * 2.5) * 0.22
        + np.sin(2.0 * np.pi * 987.77 * t_g) * np.exp(-t_g * 3.1) * 0.14
    )
    chime_mono = partials * atk_g
    chime_stereo = normalize_audio_dbfs(_mono_to_stereo(chime_mono, width_delay_samples=62), -6.5)
    _write_stereo_wav(sfx_dir / "glass_chime.wav", chime_stereo)
    catalog["glass_chime"] = {
        "file": "sfx/glass_chime.wav",
        "peak_offset_frames": compute_peak_offset_frames(chime_stereo, fps=fps),
        "duration_sec": dur_chime,
    }

    return catalog


def ensure_default_music_track(
    music_dir: Path,
    *,
    filename: str = "modern_launch_score.wav",
    duration_sec: float = 42.0,
    bpm: float = 120.0,
) -> Path:
    """Synthesizes a rich multi-section Apple/Linear launch score with tension break & drop (-14 dBFS)."""
    music_dir.mkdir(parents=True, exist_ok=True)
    target = music_dir / filename
    if target.is_file() and target.stat().st_size > 200_000:
        return target

    n = int(SAMPLE_RATE * duration_sec)
    t = np.linspace(0.0, duration_sec, n, endpoint=False)
    beat_sec = 60.0 / bpm
    drop_sec = 16.0 * beat_sec  # 8.0s drop after 1-beat breath break (7.0-8.0s)

    # Rich 4-chord progression (Fm9 -> DbMaj9 -> AbMaj7 -> Eb6/9)
    chords = [
        (174.61, 207.65, 261.63, 311.13, 392.00),
        (138.59, 174.61, 207.65, 261.63, 311.13),
        (103.83, 155.56, 207.65, 261.63, 392.00),
        (155.56, 196.00, 233.08, 261.63, 349.23),
    ]
    pad_l = np.zeros(n, dtype=np.float64)
    pad_r = np.zeros(n, dtype=np.float64)
    bar_sec = 4.0 * beat_sec
    for bar in range(int(duration_sec / bar_sec) + 1):
        s_t = bar * bar_sec
        e_t = min(duration_sec, (bar + 1) * bar_sec)
        s0, s1 = int(s_t * SAMPLE_RATE), int(e_t * SAMPLE_RATE)
        if s1 <= s0:
            continue
        seg = t[s0:s1] - s_t
        chord = chords[bar % len(chords)]
        w_l = np.zeros_like(seg)
        w_r = np.zeros_like(seg)
        for idx_f, freq in enumerate(chord):
            # Warm Rhodes-style bell attack + fundamental body
            body = np.sin(2.0 * np.pi * freq * 1.0015 * seg) + 0.18 * np.sin(
                4.0 * np.pi * freq * seg
            ) * np.exp(-seg * 3.5)
            body_r = np.sin(2.0 * np.pi * freq * 0.9985 * seg) + 0.18 * np.sin(
                4.0 * np.pi * freq * seg
            ) * np.exp(-seg * 3.5)
            w_l += body * (0.20 if idx_f < 3 else 0.12)
            w_r += body_r * (0.20 if idx_f < 3 else 0.12)
        bar_env = np.minimum(1.0, seg / 0.08) * np.minimum(1.0, (e_t - s_t - seg) / 0.15)
        # Sidechain pumping gently to quarter beats after drop
        sc_pump = 1.0 - 0.35 * np.exp(-np.mod(t[s0:s1], beat_sec) * 7.5) * (t[s0:s1] >= drop_sec)
        pad_l[s0:s1] += w_l * bar_env * sc_pump
        pad_r[s0:s1] += w_r * bar_env * sc_pump

    sos_pad = butter(3, 1250.0, btype="lowpass", fs=SAMPLE_RATE, output="sos")
    pad_l = sosfilt(sos_pad, pad_l)
    pad_r = sosfilt(sos_pad, pad_r)

    # Pre-drop breath window (7.0s..8.0s pulls drums back before big entrance at 8.0s)
    in_breath = (t >= 7.0) & (t < drop_sec)
    groove_active = np.where(in_breath, 0.08, np.where(t >= drop_sec, 1.0, 0.42))

    # Deep sub kick on quarter beats
    beat_phase = np.mod(t, beat_sec)
    kick_f = 42.0 + 76.0 * np.exp(-beat_phase * 28.0)
    kick = (
        np.sin(2.0 * np.pi * kick_f * beat_phase)
        * np.exp(-beat_phase * 9.0)
        * np.minimum(1.0, beat_phase / 0.004)
        * 0.52
        * groove_active
    )

    # Warm wood rim + soft low-passed shaker on off-beats after drop
    half_beat = beat_sec * 0.5
    off_phase = np.mod(t - half_beat * 0.5, half_beat)
    shaker = (
        _warm_filtered_noise(n, 777, cutoff_hz=3200.0)
        * np.exp(-off_phase * 38.0)
        * 0.09
        * np.where(t >= drop_sec, 1.0, 0.0)
    )

    # Subtle pulsing octave bassline synced with chord root (bars 2+ after drop)
    bar_idx_arr = np.floor(t / bar_sec).astype(int) % len(chords)
    roots = np.array([chords[i][0] * 0.5 for i in bar_idx_arr])
    eighth_phase = np.mod(t, half_beat)
    bass_pulse = (
        np.sin(2.0 * np.pi * roots * t)
        * np.exp(-eighth_phase * 6.5)
        * 0.34
        * np.where(t >= drop_sec, 1.0, 0.25)
    )

    # Gentle warm melody sparkle in Section D (20s..36s)
    mel_notes = [523.25, 622.25, 783.99, 698.46, 622.25, 523.25, 466.16, 392.00]
    mel_idx = np.floor(t / beat_sec).astype(int) % len(mel_notes)
    mel_f = np.array(mel_notes)[mel_idx]
    mel_env = np.minimum(1.0, beat_phase / 0.02) * np.exp(-beat_phase * 4.2)
    mel_gain = np.where((t >= 20.0) & (t < 37.0), 0.11, 0.0)
    melody = np.sin(2.0 * np.pi * mel_f * beat_phase) * mel_env * mel_gain

    master_fade = np.minimum(1.0, t / 0.30) * np.minimum(1.0, (duration_sec - t) / 2.2)
    left = (pad_l * 0.52 + kick + shaker + bass_pulse + melody) * master_fade
    right = (pad_r * 0.52 + kick + shaker * 0.92 + bass_pulse + melody * 1.04) * master_fade
    stereo = normalize_audio_dbfs(np.stack([left, right], axis=1), -14.0)
    return _write_stereo_wav(target, stereo)
