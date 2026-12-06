"""app/ffmpeg_engine.py - Deterministic FFmpeg wrapper for probing, motion clips, mixing, and QA."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

_log = logging.getLogger("knowly.ffmpeg_engine")

_VALID_MOTIONS = ("static", "ken_burns_in", "ken_burns_out", "pan_left", "pan_right")


class FFmpegError(RuntimeError):
    """Raised when FFmpeg/FFprobe discovery, execution, or probing fails."""


@dataclass
class MediaProbeInfo:
    path: str
    duration_ms: int = 0
    file_size_bytes: int = 0
    has_video: bool = False
    has_audio: bool = False
    width: int = 0
    height: int = 0
    fps: float = 0.0
    vcodec: str = ""
    acodec: str = ""
    sample_rate: int = 0
    channels: int = 0


def get_ffmpeg_bin() -> str:
    """Returns a usable FFmpeg executable path from env, PATH, or imageio-ffmpeg."""
    env_bin = os.getenv("KNOWLY_FFMPEG_BIN", "").strip()
    if env_bin and Path(env_bin).is_file():
        return env_bin

    path_bin = shutil.which("ffmpeg")
    if path_bin:
        return path_bin

    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).is_file():
            return exe
    except Exception as exc:
        raise FFmpegError(f"FFmpeg binary not found and imageio-ffmpeg unavailable: {exc}") from exc

    raise FFmpegError("FFmpeg binary not found in KNOWLY_FFMPEG_BIN, PATH, or imageio-ffmpeg")


def get_ffprobe_bin() -> str | None:
    """Returns ffprobe executable path if configured or present on PATH, else None."""
    env_bin = os.getenv("KNOWLY_FFPROBE_BIN", "").strip()
    if env_bin and Path(env_bin).is_file():
        return env_bin
    return shutil.which("ffprobe")


def escape_ffmpeg_filter_path(path: str | Path) -> str:
    """Escapes file paths for FFmpeg filter options (notably Windows drive colons)."""
    posix = Path(path).resolve().as_posix()
    return posix.replace("\\", "/").replace(":", r"\:").replace("'", r"\'")


def run_ffmpeg(args: list[str], *, timeout: float = 180.0) -> subprocess.CompletedProcess[str]:
    """Executes FFmpeg with deterministic flags and detailed tail diagnostics on failure."""
    cmd = [get_ffmpeg_bin(), "-y", "-hide_banner", "-loglevel", "error", *args]
    proc = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if proc.returncode != 0:
        stderr_lines = [ln for ln in (proc.stderr or "").splitlines() if ln.strip()]
        tail = "\n".join(stderr_lines[-20:]) or f"exit code {proc.returncode}"
        raise FFmpegError(f"FFmpeg command failed ({proc.returncode}): {tail}")
    return proc


def _parse_fps(raw_rate: str) -> float:
    text = str(raw_rate or "").strip()
    if not text or text == "0/0":
        return 0.0
    if "/" in text:
        num_s, den_s = text.split("/", 1)
        try:
            den = float(den_s)
            return round(float(num_s) / den, 3) if den > 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return round(float(text), 3)
    except ValueError:
        return 0.0


def _probe_with_ffprobe(ffprobe_bin: str, target: Path) -> MediaProbeInfo:
    cmd = [
        ffprobe_bin,
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        str(target),
    ]
    proc = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30.0,
    )
    if proc.returncode != 0:
        raise FFmpegError(f"ffprobe failed for {target}: {proc.stderr.strip()}")

    data = json.loads(proc.stdout or "{}")
    fmt = data.get("format") or {}
    streams = data.get("streams") or []

    duration_sec = 0.0
    try:
        duration_sec = float(fmt.get("duration") or 0.0)
    except (TypeError, ValueError):
        duration_sec = 0.0

    info = MediaProbeInfo(
        path=str(target),
        duration_ms=max(0, int(round(duration_sec * 1000.0))),
        file_size_bytes=target.stat().st_size,
    )
    for st in streams:
        codec_type = st.get("codec_type")
        if codec_type == "video" and not info.has_video:
            info.has_video = True
            info.width = int(st.get("width") or 0)
            info.height = int(st.get("height") or 0)
            info.vcodec = str(st.get("codec_name") or "")
            info.fps = _parse_fps(st.get("r_frame_rate") or st.get("avg_frame_rate") or "")
        elif codec_type == "audio" and not info.has_audio:
            info.has_audio = True
            info.acodec = str(st.get("codec_name") or "")
            info.sample_rate = int(st.get("sample_rate") or 0)
            info.channels = int(st.get("channels") or 0)
    return info


def _probe_with_ffmpeg_stderr(ffmpeg_bin: str, target: Path) -> MediaProbeInfo:
    proc = subprocess.run(
        [ffmpeg_bin, "-hide_banner", "-i", str(target)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30.0,
    )
    stderr = proc.stderr or ""
    info = MediaProbeInfo(path=str(target), file_size_bytes=target.stat().st_size)

    dur_match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
    if dur_match:
        h = int(dur_match.group(1))
        m = int(dur_match.group(2))
        s = float(dur_match.group(3))
        info.duration_ms = max(0, int(round((h * 3600 + m * 60 + s) * 1000.0)))

    for line in stderr.splitlines():
        if "Stream #" not in line:
            continue
        if "Video:" in line and not info.has_video:
            info.has_video = True
            vc_m = re.search(r"Video:\s*([^\s,(]+)", line)
            if vc_m:
                info.vcodec = vc_m.group(1).strip()
            dim_m = re.search(r",\s*(\d{2,5})x(\d{2,5})\b", line)
            if dim_m:
                info.width = int(dim_m.group(1))
                info.height = int(dim_m.group(2))
            fps_m = re.search(r"(\d+(?:\.\d+)?)\s*(?:fps|tbr)\b", line)
            if fps_m:
                info.fps = round(float(fps_m.group(1)), 3)
        elif "Audio:" in line and not info.has_audio:
            info.has_audio = True
            ac_m = re.search(r"Audio:\s*([^\s,(]+)", line)
            if ac_m:
                info.acodec = ac_m.group(1).strip()
            sr_m = re.search(r"(\d+)\s*Hz\b", line)
            if sr_m:
                info.sample_rate = int(sr_m.group(1))
            low_line = line.lower()
            if "stereo" in low_line:
                info.channels = 2
            elif "mono" in low_line:
                info.channels = 1
            else:
                ch_m = re.search(r",\s*(\d+)\s*channels\b", low_line)
                if ch_m:
                    info.channels = int(ch_m.group(1))

    if not info.has_video and not info.has_audio and info.duration_ms == 0:
        raise FFmpegError(f"Could not inspect media file {target}: {stderr.strip()}")
    return info


def probe_media(path: str | Path) -> MediaProbeInfo:
    """Probes video/audio metadata using ffprobe (if installed) or ffmpeg -i stderr."""
    target = Path(path)
    if not target.is_file() or target.stat().st_size <= 0:
        raise FFmpegError(f"Media file does not exist or is empty: {target}")

    ffprobe_bin = get_ffprobe_bin()
    if ffprobe_bin:
        return _probe_with_ffprobe(ffprobe_bin, target)
    return _probe_with_ffmpeg_stderr(get_ffmpeg_bin(), target)


def probe_audio_duration_ms(audio_bytes: bytes, suffix: str = ".mp3") -> int:
    """Measures exact duration in ms of in-memory audio bytes via temporary probe."""
    if not audio_bytes:
        return 0
    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as fh:
            fh.write(audio_bytes)
            tmp_path = fh.name
        return probe_media(tmp_path).duration_ms
    finally:
        if tmp_path and Path(tmp_path).exists():
            try:
                Path(tmp_path).unlink()
            except OSError:
                pass


def _audio_codec_args(output_path: Path, sample_rate: int = 44100) -> list[str]:
    ext = output_path.suffix.lower()
    if ext == ".wav":
        return ["-ar", str(sample_rate), "-ac", "2", "-c:a", "pcm_s16le"]
    if ext == ".mp3":
        return ["-ar", str(sample_rate), "-ac", "2", "-c:a", "libmp3lame", "-b:a", "192k"]
    return ["-ar", str(sample_rate), "-ac", "2", "-c:a", "aac", "-b:a", "192k"]


def generate_silence_audio(
    output_path: str | Path,
    duration_ms: int,
    *,
    sample_rate: int = 44100,
) -> MediaProbeInfo:
    """Creates a stereo silent audio file of duration_ms."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    dur_sec = max(0.05, float(duration_ms) / 1000.0)
    run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=channel_layout=stereo:sample_rate={int(sample_rate)}",
            "-t",
            f"{dur_sec:.3f}",
            *_audio_codec_args(out, sample_rate=sample_rate),
            str(out),
        ]
    )
    return probe_media(out)


def concat_audio_with_pauses(
    segments: list[tuple[str | Path, int]],
    output_path: str | Path,
    *,
    sample_rate: int = 44100,
) -> MediaProbeInfo:
    """Concatenates audio files inserting trailing silence of pause_ms after each segment."""
    if not segments:
        raise FFmpegError("concat_audio_with_pauses requires at least one audio segment")

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    args: list[str] = []
    filter_parts: list[str] = []
    concat_labels: list[str] = []

    for idx, (seg_path, pause_ms) in enumerate(segments):
        p = Path(seg_path)
        if not p.is_file() or p.stat().st_size <= 0:
            raise FFmpegError(f"Audio segment missing or empty: {p}")
        args.extend(["-i", str(p)])
        pause_sec = max(0.0, float(pause_ms) / 1000.0)
        label = f"[a{idx}]"
        if pause_sec > 0.0:
            filter_parts.append(
                f"[{idx}:a]aformat=sample_fmts=fltp:sample_rates={int(sample_rate)}:channel_layouts=stereo,"
                f"apad=pad_dur={pause_sec:.3f}{label}"
            )
        else:
            filter_parts.append(
                f"[{idx}:a]aformat=sample_fmts=fltp:sample_rates={int(sample_rate)}:channel_layouts=stereo{label}"
            )
        concat_labels.append(label)

    filter_parts.append(f"{''.join(concat_labels)}concat=n={len(concat_labels)}:v=0:a=1[aout]")
    filter_complex = ";".join(filter_parts)

    run_ffmpeg(
        [
            *args,
            "-filter_complex",
            filter_complex,
            "-map",
            "[aout]",
            *_audio_codec_args(out, sample_rate=sample_rate),
            str(out),
        ]
    )
    return probe_media(out)


def render_image_motion_clip(
    image_path: str | Path,
    output_path: str | Path,
    *,
    duration_sec: float,
    width: int = 1920,
    height: int = 1080,
    fps: int = 30,
    motion: str = "ken_burns_in",
) -> MediaProbeInfo:
    """Renders a still image into an H.264 clip with smooth Ken Burns zoom or pan."""
    src = Path(image_path)
    if not src.is_file() or src.stat().st_size <= 0:
        raise FFmpegError(f"Image file missing or empty: {src}")

    eff_motion = str(motion or "ken_burns_in").strip().lower()
    if eff_motion not in _VALID_MOTIONS:
        eff_motion = "ken_burns_in"

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    dur = max(0.25, float(duration_sec))
    w = max(64, int(width))
    h = max(64, int(height))
    r = max(12, int(fps))
    total_frames = max(2, int(round(dur * r)))

    if eff_motion == "static":
        vf = (
            f"scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},setsar=1,format=yuv420p"
        )
        run_ffmpeg(
            [
                "-loop",
                "1",
                "-i",
                str(src),
                "-t",
                f"{dur:.3f}",
                "-vf",
                vf,
                "-r",
                str(r),
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "20",
                "-pix_fmt",
                "yuv420p",
                "-an",
                str(out),
            ]
        )
        return probe_media(out)

    # Pre-scale to 2x canvas to avoid zoompan rounding jitter on slow motion.
    up_w, up_h = w * 2, h * 2
    denom = max(1, total_frames - 1)
    if eff_motion == "ken_burns_in":
        z_expr = "min(zoom+0.0012,1.15)"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    elif eff_motion == "ken_burns_out":
        z_expr = "if(lte(on,1),1.15,max(1.00,zoom-0.0012))"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    elif eff_motion == "pan_left":
        z_expr = "1.12"
        x_expr = f"(iw-iw/zoom)*(1-on/{denom})"
        y_expr = "ih/2-(ih/zoom/2)"
    else:  # pan_right
        z_expr = "1.12"
        x_expr = f"(iw-iw/zoom)*(on/{denom})"
        y_expr = "ih/2-(ih/zoom/2)"

    vf = (
        f"scale={up_w}:{up_h}:force_original_aspect_ratio=increase,"
        f"crop={up_w}:{up_h},"
        f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d={total_frames}:fps={r}:s={w}x{h},"
        f"setsar=1,format=yuv420p"
    )
    run_ffmpeg(
        [
            "-i",
            str(src),
            "-t",
            f"{dur:.3f}",
            "-vf",
            vf,
            "-r",
            str(r),
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(out),
        ]
    )
    return probe_media(out)


def concat_video_clips(
    clip_paths: list[str | Path],
    output_path: str | Path,
    *,
    crossfade_sec: float = 0.0,
    width: int = 1920,
    height: int = 1080,
    fps: int = 30,
) -> MediaProbeInfo:
    """Normalizes resolutions/FPS across clips and concatenates them (with optional crossfade)."""
    if not clip_paths:
        raise FFmpegError("concat_video_clips requires at least one clip")

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    w = max(64, int(width))
    h = max(64, int(height))
    r = max(12, int(fps))

    probes = [probe_media(p) for p in clip_paths]
    args: list[str] = []
    norm_parts: list[str] = []
    for idx, p in enumerate(clip_paths):
        args.extend(["-i", str(p)])
        norm_parts.append(
            f"[{idx}:v]scale={w}:{h}:force_original_aspect_ratio=decrease,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={r},format=yuv420p,setpts=PTS-STARTPTS[v{idx}]"
        )

    eff_fade = max(0.0, float(crossfade_sec))
    if len(probes) > 1 and eff_fade > 0.0:
        min_dur_sec = min(max(0.1, pr.duration_ms / 1000.0) for pr in probes)
        eff_fade = min(eff_fade, min_dur_sec * 0.4)

    if len(probes) == 1:
        filter_complex = f"{norm_parts[0]};[v0]copy[vout]"
    elif eff_fade <= 0.02:
        labels = "".join(f"[v{i}]" for i in range(len(probes)))
        filter_complex = ";".join(norm_parts) + f";{labels}concat=n={len(probes)}:v=1:a=0[vout]"
    else:
        xfade_parts = list(norm_parts)
        prev_label = "[v0]"
        cum_dur = max(0.2, probes[0].duration_ms / 1000.0)
        for i in range(1, len(probes)):
            offset = max(0.05, cum_dur - eff_fade)
            out_label = "[vout]" if i == len(probes) - 1 else f"[vx{i}]"
            xfade_parts.append(
                f"{prev_label}[v{i}]xfade=transition=fade:duration={eff_fade:.3f}:offset={offset:.3f}{out_label}"
            )
            prev_label = out_label
            cum_dur = offset + max(0.2, probes[i].duration_ms / 1000.0)
        filter_complex = ";".join(xfade_parts)

    run_ffmpeg(
        [
            *args,
            "-filter_complex",
            filter_complex,
            "-map",
            "[vout]",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(out),
        ]
    )
    return probe_media(out)


def mix_audio_with_bgm(
    narration_path: str | Path,
    output_path: str | Path,
    *,
    bgm_path: str | Path | None = None,
    bgm_volume: float = 0.14,
    ducking: bool = True,
    fade_out_sec: float = 1.2,
) -> MediaProbeInfo:
    """Mixes narration track with optional looped background music and sidechain ducking."""
    narr = Path(narration_path)
    narr_info = probe_media(narr)
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    if not bgm_path:
        run_ffmpeg(
            [
                "-i",
                str(narr),
                *_audio_codec_args(out, sample_rate=44100),
                str(out),
            ]
        )
        return probe_media(out)

    bgm = Path(bgm_path)
    if not bgm.is_file() or bgm.stat().st_size <= 0:
        raise FFmpegError(f"BGM file missing or empty: {bgm}")

    dur_sec = max(0.5, narr_info.duration_ms / 1000.0)
    eff_vol = max(0.01, min(1.0, float(bgm_volume)))
    eff_fade = min(max(0.0, float(fade_out_sec)), dur_sec * 0.45)
    fade_start = max(0.0, dur_sec - eff_fade)

    bgm_chain = (
        f"[1:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
        f"atrim=0:{dur_sec:.3f},asetpts=PTS-STARTPTS,volume={eff_vol:.3f}"
    )
    if eff_fade > 0.05:
        bgm_chain += f",afade=t=out:st={fade_start:.3f}:d={eff_fade:.3f}"
    bgm_chain += "[bgm_pre]"

    if ducking:
        filter_complex = (
            "[0:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,asplit=2[narr_sc][narr_mix];"
            f"{bgm_chain};"
            "[bgm_pre][narr_sc]sidechaincompress=threshold=0.03:ratio=6:attack=30:release=350[bgm_duck];"
            "[narr_mix][bgm_duck]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]"
        )
    else:
        filter_complex = (
            "[0:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[narr_mix];"
            f"{bgm_chain};"
            "[narr_mix][bgm_pre]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]"
        )

    run_ffmpeg(
        [
            "-i",
            str(narr),
            "-stream_loop",
            "-1",
            "-i",
            str(bgm),
            "-filter_complex",
            filter_complex,
            "-map",
            "[aout]",
            *_audio_codec_args(out, sample_rate=44100),
            str(out),
        ]
    )
    return probe_media(out)


def mux_video_audio_subtitles(
    video_path: str | Path,
    audio_path: str | Path,
    output_path: str | Path,
    *,
    subtitles_ass_path: str | Path | None = None,
    crf: int = 21,
    preset: str = "medium",
    max_size_mb: float | None = None,
) -> MediaProbeInfo:
    """Muxes video and audio tracks and optionally burns styled ASS subtitles into frames."""
    vid = Path(video_path)
    aud = Path(audio_path)
    probe_media(vid)
    probe_media(aud)

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    base_inputs = ["-i", str(vid), "-i", str(aud), "-map", "0:v:0", "-map", "1:a:0"]
    vf_args: list[str] = []
    if subtitles_ass_path is not None:
        ass_path = Path(subtitles_ass_path)
        if not ass_path.is_file() or ass_path.stat().st_size <= 0:
            raise FFmpegError(f"ASS subtitle file missing or empty: {ass_path}")
        vf_args = ["-vf", f"ass='{escape_ffmpeg_filter_path(ass_path)}'"]

    run_ffmpeg(
        [
            *base_inputs,
            *vf_args,
            "-c:v",
            "libx264",
            "-preset",
            preset,
            "-crf",
            str(int(crf)),
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-movflags",
            "+faststart",
            "-shortest",
            str(out),
        ]
    )

    info = probe_media(out)
    if max_size_mb and max_size_mb > 0 and info.file_size_bytes > int(max_size_mb * 1024 * 1024):
        dur_sec = max(1.0, info.duration_ms / 1000.0)
        target_bytes = int(max_size_mb * 0.92 * 1024 * 1024)
        total_bps = int((target_bytes * 8) / dur_sec)
        audio_bps = 96_000
        video_bps = max(150_000, total_bps - audio_bps)

        tmp_out = out.with_name(f".reencode_{out.name}")
        run_ffmpeg(
            [
                *base_inputs,
                *vf_args,
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-b:v",
                str(video_bps),
                "-maxrate",
                str(int(video_bps * 1.2)),
                "-bufsize",
                str(int(video_bps * 2)),
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "96k",
                "-movflags",
                "+faststart",
                "-shortest",
                str(tmp_out),
            ]
        )
        tmp_out.replace(out)
        info = probe_media(out)

    return info


def validate_video_qa(
    video_path: str | Path,
    *,
    expected_min_duration_ms: int = 500,
    require_audio: bool = True,
    expected_width: int | None = None,
    expected_height: int | None = None,
) -> dict[str, Any]:
    """Runs deterministic QA checks on the rendered MP4 output."""
    issues: list[str] = []
    try:
        probe = probe_media(video_path)
    except Exception as exc:
        return {"passed": False, "issues": [str(exc)], "probe": None}

    if probe.file_size_bytes <= 0:
        issues.append("Output file size is zero")
    if not probe.has_video:
        issues.append("Missing video stream")
    if require_audio and not probe.has_audio:
        issues.append("Missing required audio stream")
    if probe.duration_ms < int(expected_min_duration_ms):
        issues.append(
            f"Duration {probe.duration_ms}ms is shorter than expected {expected_min_duration_ms}ms"
        )
    if expected_width is not None and probe.width != int(expected_width):
        issues.append(f"Expected width {expected_width}, got {probe.width}")
    if expected_height is not None and probe.height != int(expected_height):
        issues.append(f"Expected height {expected_height}, got {probe.height}")

    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "probe": asdict(probe),
    }
