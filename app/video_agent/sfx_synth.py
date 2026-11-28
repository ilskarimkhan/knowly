"""app/video_agent/sfx_synth.py - Procedural numpy/scipy SFX and launch music synthesizer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, sosfilt

SAMPLE_RATE = 44100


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


def _peak_frame(signal_data: np.ndarray, fps: int = 30) -> int:
    mono = np.mean(np.abs(signal_data), axis=1) if signal_data.ndim == 2 else np.abs(signal_data)
    win = max(1, int(SAMPLE_RATE * 0.008))
    kernel = np.ones(win, dtype=np.float64) / win
    env = np.convolve(mono, kernel, mode="same")
    idx = int(np.argmax(env))
    return int(round((idx / SAMPLE_RATE) * fps))


def _pink_noise(n_samples: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    white = rng.standard_normal(n_samples)
    sos = butter(3, [140.0, 5200.0], btype="bandpass", fs=SAMPLE_RATE, output="sos")
    pink = sosfilt(sos, white)
    peak = np.max(np.abs(pink)) + 1e-9
    return pink / peak


def generate_sfx_catalog(sfx_dir: Path, fps: int = 30) -> dict[str, dict[str, Any]]:
    """Synthesizes clean procedural SFX WAVs and computes exact amplitude peak frame offsets."""
    sfx_dir.mkdir(parents=True, exist_ok=True)
    catalog: dict[str, dict[str, Any]] = {}

    # 1. sub_impact.wav (110Hz -> 35Hz pitch drop + soft tanh saturator + 12ms attack)
    dur_sub = 1.15
    t = np.linspace(0.0, dur_sub, int(SAMPLE_RATE * dur_sub), endpoint=False)
    freq = 35.0 + 75.0 * np.exp(-t * 16.0)
    phase = 2.0 * np.pi * np.cumsum(freq) / SAMPLE_RATE
    attack = np.minimum(1.0, t / 0.010)
    decay = np.exp(-t * 3.8)
    transient = _pink_noise(len(t), 101) * np.exp(-t * 42.0) * 0.35
    sub_mono = np.tanh((np.sin(phase) * 1.35 * attack * decay + transient) * 1.1) * 0.88
    sub_stereo = _mono_to_stereo(sub_mono, width_delay_samples=18)
    _write_stereo_wav(sfx_dir / "sub_impact.wav", sub_stereo)
    catalog["sub_impact"] = {
        "file": "sfx/sub_impact.wav",
        "peak_offset_frames": _peak_frame(sub_stereo, fps=fps),
        "duration_sec": dur_sub,
    }

    # 2. air_whoosh.wav (filtered pink noise swell peaking around ~42% for cut alignment)
    dur_whoosh = 0.55
    t_w = np.linspace(0.0, dur_whoosh, int(SAMPLE_RATE * dur_whoosh), endpoint=False)
    raw_noise = _pink_noise(len(t_w), 202)
    sos_low = butter(2, 1600.0, btype="lowpass", fs=SAMPLE_RATE, output="sos")
    sos_high = butter(2, [350.0, 3800.0], btype="bandpass", fs=SAMPLE_RATE, output="sos")
    low_band = sosfilt(sos_low, raw_noise)
    high_band = sosfilt(sos_high, raw_noise)
    center = 0.23
    env_w = np.exp(-((t_w - center) ** 2) / (2.0 * 0.075**2))
    blend = np.clip(t_w / dur_whoosh, 0.0, 1.0)
    whoosh_mono = ((1.0 - blend) * low_band + blend * high_band) * env_w * 0.65
    fade_edge = np.minimum(1.0, np.minimum(t_w / 0.03, (dur_whoosh - t_w) / 0.05))
    whoosh_mono *= fade_edge
    whoosh_stereo = _mono_to_stereo(whoosh_mono, width_delay_samples=44)
    _write_stereo_wav(sfx_dir / "air_whoosh.wav", whoosh_stereo)
    catalog["air_whoosh"] = {
        "file": "sfx/air_whoosh.wav",
        "peak_offset_frames": _peak_frame(whoosh_stereo, fps=fps),
        "duration_sec": dur_whoosh,
    }

    # 3. ui_click.wav (crisp 5ms tactile click)
    dur_click = 0.07
    t_c = np.linspace(0.0, dur_click, int(SAMPLE_RATE * dur_click), endpoint=False)
    click_tone = np.sin(2.0 * np.pi * 1650.0 * t_c) * np.exp(-t_c * 240.0)
    click_thump = np.sin(2.0 * np.pi * 420.0 * t_c) * np.exp(-t_c * 140.0) * 0.7
    click_mono = (click_tone * 0.55 + click_thump) * np.minimum(1.0, t_c / 0.001)
    click_stereo = _mono_to_stereo(click_mono)
    _write_stereo_wav(sfx_dir / "ui_click.wav", click_stereo)
    catalog["ui_click"] = {
        "file": "sfx/ui_click.wav",
        "peak_offset_frames": _peak_frame(click_stereo, fps=fps),
        "duration_sec": dur_click,
    }

    # 4. key_tick.wav (soft 4ms mechanical key tick)
    dur_key = 0.045
    t_k = np.linspace(0.0, dur_key, int(SAMPLE_RATE * dur_key), endpoint=False)
    key_mono = (
        np.sin(2.0 * np.pi * 2200.0 * t_k) * np.exp(-t_k * 310.0) * 0.35
        + np.sin(2.0 * np.pi * 580.0 * t_k) * np.exp(-t_k * 180.0) * 0.45
    ) * np.minimum(1.0, t_k / 0.0008)
    key_stereo = _mono_to_stereo(key_mono)
    _write_stereo_wav(sfx_dir / "key_tick.wav", key_stereo)
    catalog["key_tick"] = {
        "file": "sfx/key_tick.wav",
        "peak_offset_frames": _peak_frame(key_stereo, fps=fps),
        "duration_sec": dur_key,
    }

    # 5. riser.wav (1.8s smooth rising sweep peaking at tail for drop alignment)
    dur_riser = 1.80
    t_r = np.linspace(0.0, dur_riser, int(SAMPLE_RATE * dur_riser), endpoint=False)
    norm_r = t_r / dur_riser
    noise_r = _pink_noise(len(t_r), 505)
    sos_r = butter(2, [400.0, 4800.0], btype="bandpass", fs=SAMPLE_RATE, output="sos")
    swept_noise = sosfilt(sos_r, noise_r)
    rise_freq = 110.0 + 330.0 * (norm_r**2.2)
    rise_phase = 2.0 * np.pi * np.cumsum(rise_freq) / SAMPLE_RATE
    env_r = (norm_r**2.4) * np.clip((dur_riser - t_r) / 0.025, 0.0, 1.0)
    riser_mono = (swept_noise * 0.52 + np.sin(rise_phase) * 0.32) * env_r * 0.78
    riser_stereo = _mono_to_stereo(riser_mono, width_delay_samples=35)
    _write_stereo_wav(sfx_dir / "riser.wav", riser_stereo)
    catalog["riser"] = {
        "file": "sfx/riser.wav",
        "peak_offset_frames": _peak_frame(riser_stereo, fps=fps),
        "duration_sec": dur_riser,
    }

    # 6. glass_chime.wav (warm minimal Apple-style harmonic chime for BrandLockupScene)
    dur_chime = 2.20
    t_g = np.linspace(0.0, dur_chime, int(SAMPLE_RATE * dur_chime), endpoint=False)
    atk_g = np.minimum(1.0, t_g / 0.015)
    partials = (
        np.sin(2.0 * np.pi * 523.25 * t_g) * np.exp(-t_g * 1.9) * 0.45
        + np.sin(2.0 * np.pi * 783.99 * t_g) * np.exp(-t_g * 2.3) * 0.30
        + np.sin(2.0 * np.pi * 1046.50 * t_g) * np.exp(-t_g * 2.9) * 0.22
        + np.sin(2.0 * np.pi * 1567.98 * t_g) * np.exp(-t_g * 4.2) * 0.10
    )
    chime_mono = partials * atk_g * 0.72
    chime_stereo = _mono_to_stereo(chime_mono, width_delay_samples=65)
    _write_stereo_wav(sfx_dir / "glass_chime.wav", chime_stereo)
    catalog["glass_chime"] = {
        "file": "sfx/glass_chime.wav",
        "peak_offset_frames": _peak_frame(chime_stereo, fps=fps),
        "duration_sec": dur_chime,
    }

    return catalog


def ensure_default_music_track(
    music_dir: Path,
    *,
    filename: str = "minimal_launch_pulse.wav",
    duration_sec: float = 44.0,
    bpm: float = 120.0,
) -> Path:
    """Generates a clean minimalist Apple/Linear electronic launch pulse WAV if missing."""
    music_dir.mkdir(parents=True, exist_ok=True)
    target = music_dir / filename
    if target.is_file() and target.stat().st_size > 100_000:
        return target

    n = int(SAMPLE_RATE * duration_sec)
    t = np.linspace(0.0, duration_sec, n, endpoint=False)
    beat_sec = 60.0 / bpm
    drop_sec = 16.0 * beat_sec  # 8.0s main drop at 120 BPM

    # Atmospheric low-passed chord pad (Cm9 -> Abmaj7 -> Fm9 -> Gm7 cycling every 8 beats)
    chords = [
        (130.81, 155.56, 196.00, 293.66),
        (103.83, 155.56, 196.00, 261.63),
        (87.31, 130.81, 174.61, 233.08),
        (98.00, 146.83, 196.00, 293.66),
    ]
    pad_l = np.zeros(n, dtype=np.float64)
    pad_r = np.zeros(n, dtype=np.float64)
    bar_beats = 4.0
    for idx in range(int(duration_sec / (beat_sec * bar_beats)) + 1):
        start_s = idx * bar_beats * beat_sec
        end_s = min(duration_sec, (idx + 1) * bar_beats * beat_sec)
        s0, s1 = int(start_s * SAMPLE_RATE), int(end_s * SAMPLE_RATE)
        if s1 <= s0:
            continue
        seg_t = t[s0:s1] - start_s
        chord = chords[idx % len(chords)]
        seg_wave = np.zeros_like(seg_t)
        for fi, freq in enumerate(chord):
            detune = 1.0 + (0.0025 if fi % 2 == 0 else -0.002)
            seg_wave += np.sin(2.0 * np.pi * freq * detune * seg_t) * 0.22
        env_bar = np.minimum(1.0, seg_t / 0.18) * np.minimum(1.0, (end_s - start_s - seg_t) / 0.22)
        pad_l[s0:s1] += seg_wave * env_bar
        pad_r[s0:s1] += seg_wave * env_bar * 0.96

    sos_pad = butter(2, 950.0, btype="lowpass", fs=SAMPLE_RATE, output="sos")
    pad_l = sosfilt(sos_pad, pad_l) * 0.42
    pad_r = sosfilt(sos_pad, pad_r) * 0.42

    # Crisp kick pulse & sub bass locked on quarter beats + drop boost
    beat_phase = np.mod(t, beat_sec)
    kick_freq = 44.0 + 78.0 * np.exp(-beat_phase * 28.0)
    kick_env = np.exp(-beat_phase * 9.5) * np.minimum(1.0, beat_phase / 0.004)
    drop_gain = np.where(t >= drop_sec, 1.0, 0.58)
    kick = np.sin(2.0 * np.pi * kick_freq * beat_phase) * kick_env * 0.48 * drop_gain

    # Soft eighth-note pluck & air hat after drop
    eighth_sec = beat_sec * 0.5
    eighth_phase = np.mod(t, eighth_sec)
    hat_noise = _pink_noise(n, 707)
    sos_hat = butter(2, 5800.0, btype="highpass", fs=SAMPLE_RATE, output="sos")
    hat = (
        sosfilt(sos_hat, hat_noise)
        * np.exp(-eighth_phase * 45.0)
        * 0.08
        * np.where(t >= drop_sec, 1.0, 0.35)
    )

    # Plucky arpeggio on eighth notes (gives clean beat energy jump after drop)
    arp_notes = [261.63, 392.00, 311.13, 523.25, 392.00, 466.16, 311.13, 392.00]
    arp_idx = np.floor(t / eighth_sec).astype(int) % len(arp_notes)
    arp_freq = np.array(arp_notes)[arp_idx]
    arp_env = np.exp(-eighth_phase * 11.0) * np.minimum(1.0, eighth_phase / 0.005)
    arp = (
        np.sin(2.0 * np.pi * arp_freq * eighth_phase)
        * arp_env
        * 0.14
        * np.where(t >= drop_sec, 1.15, 0.4)
    )

    master_fade = np.minimum(1.0, t / 0.25) * np.minimum(1.0, (duration_sec - t) / 1.8)
    left = np.tanh((pad_l + kick + hat + arp) * 0.85) * master_fade * 0.82
    right = np.tanh((pad_r + kick + hat * 0.92 + arp * 1.04) * 0.85) * master_fade * 0.82
    stereo = np.stack([left, right], axis=1)
    return _write_stereo_wav(target, stereo)
