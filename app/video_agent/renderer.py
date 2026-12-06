"""app/video_agent/renderer.py - Bundled Remotion stills, Motion QA, Vision QA & safe MP4 render."""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import numpy as np
from dotenv import load_dotenv
from PIL import Image, ImageDraw, ImageFont

from app import ffmpeg_engine
from app.video_agent.schemas import (
    BespokeRenderManifest,
    VideoTimelineSpec,
    VisionQaReport,
    tighten_headline,
)
from app.video_agent.spec_lock import (
    LockedVideoSpec,
    assert_props_match_locked_spec,
    composition_id_for_spec,
    locked_spec_for_aspect,
)

load_dotenv()

_log = logging.getLogger("knowly.video_agent.renderer")

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
REMOTION_STUDIO_DIR = REPO_ROOT / "remotion_studio"
REMOTION_BUNDLE_DIR = REMOTION_STUDIO_DIR / "build_bundle"


def _remotion_base_cmd() -> list[str]:
    win_bin = REMOTION_STUDIO_DIR / "node_modules" / ".bin" / "remotion.cmd"
    if os.name == "nt" and win_bin.is_file():
        return [str(win_bin)]
    unix_bin = REMOTION_STUDIO_DIR / "node_modules" / ".bin" / "remotion"
    if unix_bin.is_file():
        return [str(unix_bin)]
    npx = shutil.which("npx") or "npx"
    return [npx, "remotion"]


def find_ffprobe_bin() -> str | None:
    """Locates ffprobe from KNOWLY_FFPROBE_BIN, PATH, or Remotion's bundled compositor."""
    existing = ffmpeg_engine.get_ffprobe_bin()
    if existing:
        return existing
    comp_root = REMOTION_STUDIO_DIR / "node_modules" / "@remotion"
    if comp_root.is_dir():
        for exe in comp_root.rglob("ffprobe*"):
            if exe.is_file() and exe.suffix.lower() in (".exe", ""):
                return str(exe)
    return None


def _composition_id(spec: VideoTimelineSpec) -> str:
    return composition_id_for_spec(spec.width, spec.height, spec.aspectRatio)


def write_props_json(spec: VideoTimelineSpec, props_path: Path | None = None) -> Path:
    props_dir = REMOTION_STUDIO_DIR / "props"
    props_dir.mkdir(parents=True, exist_ok=True)
    target = props_path or (props_dir / f"{spec.jobId}.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(spec.model_dump_json(indent=2), encoding="utf-8")
    return target


def _run_remotion_cmd(
    args: list[str], *, timeout: float = 300.0
) -> subprocess.CompletedProcess[str]:
    cmd = [*_remotion_base_cmd(), *args]
    proc = subprocess.run(
        cmd,
        cwd=str(REMOTION_STUDIO_DIR),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if proc.returncode != 0:
        tail = "\n".join((proc.stderr or proc.stdout or "").splitlines()[-25:])
        raise RuntimeError(f"Remotion command failed ({proc.returncode}): {tail}")
    return proc


def bundle_remotion_project(bundle_dir: Path | None = None) -> str:
    """Builds Remotion bundle once per render job so repeated still/render calls skip webpack startup."""
    target = bundle_dir or REMOTION_BUNDLE_DIR
    try:
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        _run_remotion_cmd(
            ["bundle", "src/index.ts", str(target.resolve())],
            timeout=180.0,
        )
        if (target / "index.html").is_file():
            return str(target.resolve())
    except Exception as exc:
        _log.warning("Remotion pre-bundle failed, falling back to src/index.ts: %s", exc)
    return "src/index.ts"


def _compute_scene_starts(spec: VideoTimelineSpec) -> list[int]:
    starts: list[int] = []
    cur = 0
    n = len(spec.scenes)
    for idx, sc in enumerate(spec.scenes):
        starts.append(cur)
        is_cut = sc.transitionType in ("cut", "hard_cut", "zoom_cut") or idx == n - 1
        trans = 0 if is_cut else sc.transitionDurationInFrames
        cur += max(1, sc.durationInFrames - trans)
    return starts


def _scene_probe_frames(spec: VideoTimelineSpec) -> list[tuple[int, str, int]]:
    """Selects up to 12 representative checkpoints across all scenes & multi-phase choreography."""
    starts = _compute_scene_starts(spec)
    raw_points: list[tuple[str, int]] = []
    for idx, sc in enumerate(spec.scenes):
        s_start = starts[idx]
        short_type = sc.type.replace("Scene", "")
        mode = sc.surfaceMode
        if sc.type == "Continuous3DUiWorld":
            raw_points.append((f"3D UI Enter [{mode}]", s_start + int(sc.durationInFrames * 0.12)))
            raw_points.append(
                (
                    f"3D UI Prompt [{mode}]",
                    s_start
                    + max(42, min(int(sc.durationInFrames * 0.44), sc.typingEndFrameOffset + 2)),
                )
            )
            raw_points.append((f"3D UI Result [{mode}]", s_start + int(sc.durationInFrames * 0.78)))
        elif sc.type in ("UiMorphStageScene", "wireframe_split_ui"):
            raw_points.append(
                (f"{short_type} zoom [{mode}]", s_start + int(sc.durationInFrames * 0.34))
            )
            raw_points.append(
                (f"{short_type} out [{mode}]", s_start + int(sc.durationInFrames * 0.78))
            )
        elif sc.type == "staccato_stutter":
            seg = max(8, sc.durationInFrames // 3)
            raw_points.append(("Staccato #1 [black]", s_start + max(2, seg // 2)))
            raw_points.append(("Staccato #2 [white]", s_start + seg + max(2, seg // 2)))
            raw_points.append(("Staccato #3 [accent]", s_start + 2 * seg + max(2, seg // 2)))
        elif sc.type == "ContrastSplitScene":
            raw_points.append(
                (f"Curtain Before [{mode}]", s_start + max(4, int(sc.durationInFrames * 0.22)))
            )
            raw_points.append(
                (f"Curtain After [{mode}]", s_start + max(8, int(sc.durationInFrames * 0.78)))
            )
        elif (
            sc.type in ("RapidBrollMontageScene", "subsecond_macro_montage")
            and len(sc.montageClips) >= 2
        ):
            lbl_prefix = "Macro" if sc.type == "subsecond_macro_montage" else "Montage"
            raw_points.append(
                (
                    f"{lbl_prefix} #1 [media]",
                    s_start + max(4, int(sc.montageClips[0].durationInFrames * 0.5)),
                )
            )
            raw_points.append(
                (
                    f"{lbl_prefix} #2 [media]",
                    s_start
                    + sc.montageClips[0].durationInFrames
                    + max(4, int(sc.montageClips[1].durationInFrames * 0.5)),
                )
            )
        elif sc.type == "RapidKineticBeatsScene" and len(sc.rapidBeats) >= 2:
            b0 = sc.rapidBeats[0]
            b1 = sc.rapidBeats[1]
            raw_points.append(
                (f"RapidBeat #1 [{b0.surfaceMode}]", s_start + int(b0.durationInFrames * 0.55))
            )
            raw_points.append(
                (
                    f"RapidBeat #2 [{b1.surfaceMode}]",
                    s_start + b0.durationInFrames + int(b1.durationInFrames * 0.55),
                )
            )
            if len(sc.rapidBeats) >= 3:
                b2 = sc.rapidBeats[2]
                off2 = b0.durationInFrames + b1.durationInFrames + int(b2.durationInFrames * 0.55)
                raw_points.append((f"RapidBeat #3 [{b2.surfaceMode}]", s_start + off2))
        else:
            raw_points.append(
                (f"{short_type} [{mode}]", s_start + max(6, int(sc.durationInFrames * 0.52)))
            )

    selected = raw_points[:12]
    return [(i + 1, f"{i + 1:02d}: {lbl}", frm) for i, (lbl, frm) in enumerate(selected)]


def _image_mean_diff(img_a: Path, img_b: Path) -> float:
    with Image.open(img_a) as im_a, Image.open(img_b) as im_b:
        arr_a = np.asarray(im_a.convert("L").resize((180, 180)), dtype=np.float32)
        arr_b = np.asarray(im_b.convert("L").resize((180, 180)), dtype=np.float32)
    full_diff = float(np.mean(np.abs(arr_a - arr_b)))
    # Central 60% width x 50% height region catches portrait WordKickSwap / SlotMachine motion
    center_diff = float(np.mean(np.abs(arr_a[45:135, 36:144] - arr_b[45:135, 36:144])))
    # Tight central typography strip (60% width x ~24% height) catches bold short phrases
    tight_center_diff = float(np.mean(np.abs(arr_a[68:112, 36:144] - arr_b[68:112, 36:144])))
    return max(full_diff, center_diff, tight_center_diff)


def run_motion_qa(
    spec: VideoTimelineSpec,
    props_path: Path,
    work_dir: Path,
    *,
    entry_point: str = "src/index.ts",
    min_delta: float = 1.2,
) -> tuple[VideoTimelineSpec, dict[str, Any]]:
    """Verifies live animation at 20%/55%/85% checkpoints of long scenes and auto-boosts static shots."""
    work_dir.mkdir(parents=True, exist_ok=True)
    starts = _compute_scene_starts(spec)
    comp_id = _composition_id(spec)

    # Check representative key scenes (hook, ui showcase, contrast/lockup) to keep overhead low
    check_indices: list[int] = []
    for idx, sc in enumerate(spec.scenes):
        if sc.type in (
            "Continuous3DUiWorld",
            "AppleKineticTypeScene",
            "FullBleedMotionBrollScene",
            "UiMorphStageScene",
            "wireframe_split_ui",
            "staccato_stutter",
            "subsecond_macro_montage",
            "ContrastSplitScene",
            "SplitEditorialScene",
            "FramedCinemaScene",
            "SwissAsymmetricScene",
            "FluidAuraScene",
            "BrandLockupScene",
            "KineticHookScene",
        ):
            check_indices.append(idx)
    if not check_indices and spec.scenes:
        check_indices = [0]

    checked: list[dict[str, Any]] = []
    boosted: list[str] = []
    changed = False

    for idx in check_indices[:4]:
        sc = spec.scenes[idx]
        s_start = starts[idx]
        dur = max(12, sc.durationInFrames)
        f20 = s_start + int(dur * 0.20)
        f55 = s_start + int(dur * 0.55)
        f85 = s_start + int(dur * 0.85)

        p20 = (work_dir / f"mqa_{sc.id}_20.png").resolve()
        p55 = (work_dir / f"mqa_{sc.id}_55.png").resolve()
        p85 = (work_dir / f"mqa_{sc.id}_85.png").resolve()
        try:
            for frm, out_p in ((f20, p20), (f55, p55), (f85, p85)):
                _run_remotion_cmd(
                    [
                        "still",
                        entry_point,
                        comp_id,
                        str(out_p),
                        f"--frame={frm}",
                        f"--props={props_path.resolve()}",
                        "--concurrency=2",
                    ],
                    timeout=120.0,
                )
            d1 = _image_mean_diff(p20, p55)
            d2 = _image_mean_diff(p55, p85)
            max_d = max(d1, d2)
            is_static = min(d1, d2) < min_delta and max_d < (min_delta * 1.5)
            checked.append(
                {
                    "scene_id": sc.id,
                    "delta_20_55": round(d1, 2),
                    "delta_55_85": round(d2, 2),
                    "static": is_static,
                }
            )
            if is_static:
                sc.cameraBoost = min(1.85, round(float(sc.cameraBoost) + 0.4, 2))
                boosted.append(sc.id)
                changed = True
        except Exception as exc:
            _log.debug("Motion QA check skipped for %s: %s", sc.id, exc)

    if changed:
        write_props_json(spec, props_path)

    report = {
        "passed": len(boosted) == 0,
        "checked_scenes": checked,
        "boosted_scenes": boosted,
    }
    return spec, report


def _load_label_font(size: int = 20) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    for cand in (
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if Path(cand).is_file():
            try:
                return ImageFont.truetype(cand, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def _stitch_contact_sheet(
    cell_items: list[tuple[str, Path]],
    output_png: Path,
    *,
    is_vertical: bool = False,
) -> Path:
    cols = 4 if len(cell_items) > 9 else 3
    rows = max(1, (len(cell_items) + cols - 1) // cols)
    cell_w = 340 if is_vertical else 460
    cell_h = 590 if is_vertical else 260
    header_h = 32
    gap = 16

    sheet_w = cols * cell_w + (cols + 1) * gap
    sheet_h = rows * (cell_h + header_h) + (rows + 1) * gap
    sheet = Image.new("RGB", (sheet_w, sheet_h), (12, 13, 18))
    draw = ImageDraw.Draw(sheet)
    font = _load_label_font(18)

    for idx, (label, img_path) in enumerate(cell_items):
        r, c = divmod(idx, cols)
        x0 = gap + c * (cell_w + gap)
        y0 = gap + r * (cell_h + header_h + gap)
        draw.text((x0 + 4, y0 + 5), label[:52], fill=(235, 238, 245), font=font)
        with Image.open(img_path) as raw_im:
            im = raw_im.convert("RGB").resize((cell_w, cell_h), Image.Resampling.LANCZOS)
            sheet.paste(im, (x0, y0 + header_h))
        draw.rectangle(
            [x0 - 1, y0 + header_h - 1, x0 + cell_w, y0 + header_h + cell_h], outline=(55, 62, 78)
        )

    output_png.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(output_png, format="PNG")
    return output_png


def render_probe_contact_sheet(
    spec: VideoTimelineSpec,
    props_path: Path,
    work_dir: Path,
    *,
    entry_point: str = "src/index.ts",
) -> Path:
    """Captures up to 12 representative stills via `remotion still` and stitches probe_sheet.png."""
    work_dir.mkdir(parents=True, exist_ok=True)
    comp_id = _composition_id(spec)
    midpoints = _scene_probe_frames(spec)

    cells: list[tuple[str, Path]] = []
    for idx, label, frame_num in midpoints:
        still_path = (work_dir / f"probe_scene_{idx:02d}.png").resolve()
        _run_remotion_cmd(
            [
                "still",
                entry_point,
                comp_id,
                str(still_path),
                f"--frame={frame_num}",
                f"--props={props_path.resolve()}",
                "--concurrency=2",
            ],
            timeout=180.0,
        )
        cells.append((label, still_path))

    sheet_path = (work_dir / "probe_sheet.png").resolve()
    return _stitch_contact_sheet(cells, sheet_path, is_vertical=(spec.aspectRatio == "9:16"))


async def _evaluate_probe_with_vision(
    sheet_png: Path,
    spec: VideoTimelineSpec,
) -> VisionQaReport:
    has_vision_key = bool(os.getenv("GEMINI_API_KEY") or os.getenv("OPENROUTER_API_KEY"))
    if os.getenv("KNOWLY_OFFLINE") == "1" or not has_vision_key:
        return VisionQaReport(passed=True, summary="Vision QA skipped (offline/no key).")

    try:
        from app.ai_router import get_ai_router

        mime = "image/jpeg" if sheet_png.suffix.lower() in (".jpg", ".jpeg") else "image/png"
        prompt = (
            "Inspect this Product Launch probe_sheet.png contact sheet (up to 12 frames across a launch video).\n"
            "Check strictly for:\n"
            "1. Blank/broken frames or overlapping ghost text from transitions;\n"
            "2. Clipped/cut-off typography inside the video frames (ignore the small dark header bar above each cell);\n"
            "3. Contrast variety (Light / Dark / Accent / real Media alternation vs boring single tone);\n"
            f"4. Language consistency ({spec.language}): NO random English UI badges in Russian video;\n"
            f"Current scene headlines: {[s.headline for s in spec.scenes]}.\n"
            'Return strict single-line JSON (summary <= 15 words): {"passed": true|false, "summary": "...", '
            '"issues": [{"scene_index": 1, "issue": "...", "fix_action": "shorten_text", "shorter_headline": "..."}]}'
        )
        data, meta = await get_ai_router().vision_json(
            sheet_png.read_bytes(),
            prompt,
            mime_type=mime,
            system_prompt="You are a meticulous Motion Design & Apple Keynote QA Director. Output single-line compact JSON only, no markdown fences.",
            max_tokens=4096,
            timeout_sec=25.0,
        )
        if data is None:
            reason = str(meta.get("reason") or "unavailable")[:60]
            return VisionQaReport(passed=True, summary=f"Vision QA skipped ({reason}).")
        return VisionQaReport.model_validate(data)
    except Exception as exc:
        _log.warning("Vision QA request failed, proceeding safely: %s", exc)
        return VisionQaReport(passed=True, summary=f"Vision QA fallback pass: {exc}")


async def run_vision_qa_loop(
    spec: VideoTimelineSpec,
    props_path: Path,
    work_dir: Path,
    *,
    max_iterations: int = 2,
    entry_point: str = "src/index.ts",
) -> tuple[VideoTimelineSpec, Path, VisionQaReport, int]:
    """Renders probe_sheet.png, runs Gemini Flash Vision QA, and auto-fixes defects up to 2x."""
    current_spec = spec
    last_report = VisionQaReport(passed=True)
    sheet_path = work_dir / "probe_sheet.png"
    iterations = 0

    for it in range(1, max_iterations + 1):
        iterations = it
        sheet_path = render_probe_contact_sheet(
            current_spec, props_path, work_dir, entry_point=entry_point
        )
        report = await _evaluate_probe_with_vision(sheet_path, current_spec)
        last_report = report
        if report.passed or not report.issues:
            break

        changed = False
        for issue in report.issues:
            s_idx = int(issue.scene_index) - 1
            if 0 <= s_idx < len(current_spec.scenes):
                sc = current_spec.scenes[s_idx]
                if issue.shorter_headline:
                    sc.headline = tighten_headline(issue.shorter_headline, max_words=5)
                    changed = True
                elif len(sc.headline.split()) > 4:
                    sc.headline = tighten_headline(sc.headline, max_words=4)
                    changed = True
                if sc.subline and len(sc.subline.split()) > 6:
                    sc.subline = tighten_headline(sc.subline, max_words=6)
                    changed = True
        if not changed:
            break
        write_props_json(current_spec, props_path)

    return current_spec, sheet_path, last_report, iterations


def probe_mp4_with_ffprobe(mp4_path: Path) -> dict[str, Any]:
    """Probes rendered MP4 streams via ffprobe (or ffmpeg_engine fallback)."""
    ffprobe_bin = find_ffprobe_bin()
    if ffprobe_bin:
        proc = subprocess.run(
            [
                ffprobe_bin,
                "-v",
                "error",
                "-show_format",
                "-show_streams",
                "-of",
                "json",
                str(mp4_path),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30.0,
        )
        if proc.returncode == 0:
            data = json.loads(proc.stdout or "{}")
            fmt = data.get("format") or {}
            streams = data.get("streams") or []
            v_st = next((s for s in streams if s.get("codec_type") == "video"), {})
            a_st = next((s for s in streams if s.get("codec_type") == "audio"), {})
            r_rate = str(v_st.get("r_frame_rate") or "30/1")
            fps_val = 30.0
            if "/" in r_rate:
                n_s, d_s = r_rate.split("/", 1)
                if float(d_s or 1) > 0:
                    fps_val = round(float(n_s) / float(d_s), 2)
            return {
                "duration_sec": round(float(fmt.get("duration") or 0.0), 3),
                "width": int(v_st.get("width") or 0),
                "height": int(v_st.get("height") or 0),
                "fps": fps_val,
                "vcodec": str(v_st.get("codec_name") or ""),
                "pix_fmt": str(v_st.get("pix_fmt") or ""),
                "has_audio": bool(a_st),
                "acodec": str(a_st.get("codec_name") or ""),
                "file_size_bytes": mp4_path.stat().st_size,
            }

    info = ffmpeg_engine.probe_media(mp4_path)
    return {
        "duration_sec": round(info.duration_ms / 1000.0, 3),
        "width": info.width,
        "height": info.height,
        "fps": info.fps or 30.0,
        "vcodec": info.vcodec,
        "pix_fmt": "yuv420p",
        "has_audio": info.has_audio,
        "acodec": info.acodec,
        "file_size_bytes": info.file_size_bytes,
    }


def render_final_mp4(
    spec: VideoTimelineSpec,
    props_path: Path,
    output_mp4: Path,
    *,
    locked_spec: LockedVideoSpec | None = None,
    entry_point: str = "src/index.ts",
) -> dict[str, Any]:
    """Executes LockedVideoSpec assertion & Windows-safe Remotion render (--concurrency=2, h264, yuv420p)."""
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    comp_id = _composition_id(spec)
    eff_lock = locked_spec or locked_spec_for_aspect(
        spec.aspectRatio, fps=spec.fps, reason="render_guard"
    )
    assert_props_match_locked_spec(props_path, eff_lock, composition_id=comp_id)

    _run_remotion_cmd(
        [
            "render",
            entry_point,
            comp_id,
            str(output_mp4.resolve()),
            f"--props={props_path.resolve()}",
            "--concurrency=2",
            "--codec=h264",
            "--pixel-format=yuv420p",
            "--crf=18",
        ],
        timeout=600.0,
    )
    if not output_mp4.is_file() or output_mp4.stat().st_size == 0:
        raise RuntimeError(f"Remotion produced empty output: {output_mp4}")
    return probe_mp4_with_ffprobe(output_mp4)


def bundle_bespoke_entry(entry_rel: str, bundle_dir: Path) -> str:
    """Bundles a generated src/generated/<job_id>/index.ts once for fast stills & MP4 render."""
    try:
        if bundle_dir.exists():
            shutil.rmtree(bundle_dir, ignore_errors=True)
        _run_remotion_cmd(
            ["bundle", entry_rel, f"--out-dir={bundle_dir.resolve()}"],
            timeout=180.0,
        )
        if (bundle_dir / "index.html").is_file():
            return str(bundle_dir.resolve())
    except Exception as exc:
        _log.warning(
            "Bespoke pre-bundle failed (%s), falling back to %s: %s", bundle_dir, entry_rel, exc
        )
    return entry_rel


def _render_stills_batch(
    serve_url: str,
    comp_id: str,
    jobs: list[tuple[int, Path]],
    *,
    timeout: float = 240.0,
) -> bool:
    """Renders multiple stills inside a single Chromium instance via scripts/batch_stills.mjs."""
    batch_script = REMOTION_STUDIO_DIR / "scripts" / "batch_stills.mjs"
    if not jobs or not batch_script.is_file():
        return False
    serve_path = Path(serve_url)
    if not serve_path.is_dir() or not (serve_path / "index.html").is_file():
        return False

    job_file = jobs[0][1].parent / "_batch_stills_job.json"
    try:
        payload = {
            "serveUrl": str(serve_path.resolve()),
            "compositionId": comp_id,
            "frames": [{"frame": int(frm), "output": str(out_p.resolve())} for frm, out_p in jobs],
        }
        job_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        proc = subprocess.run(
            ["node", str(batch_script.resolve()), str(job_file.resolve())],
            cwd=str(REMOTION_STUDIO_DIR),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        if proc.returncode != 0:
            _log.warning(
                "batch_stills.mjs returned %d, falling back to sequential stills: %s",
                proc.returncode,
                (proc.stderr or proc.stdout or "")[-400:],
            )
            return False
        if all(out_p.is_file() and out_p.stat().st_size > 0 for _, out_p in jobs):
            tail_line = (
                (proc.stdout or "").strip().splitlines()[-1]
                if (proc.stdout or "").strip()
                else f"{len(jobs)} frames"
            )
            _log.info("Batch stills succeeded: %s", tail_line)
            return True
        return False
    except Exception as exc:
        _log.warning("batch_stills.mjs failed, falling back to sequential stills: %s", exc)
        return False
    finally:
        job_file.unlink(missing_ok=True)


_SHORT_PRIMITIVE_LABELS: dict[str, str] = {
    "ZDepthSlamIn": "Slam",
    "MetricCounterPunch": "Metric",
    "KineticBrollOverlay": "B-Roll",
    "WordKickSwap": "KickSwap",
    "SlotMachineWordRoll": "SlotRoll",
    "InlineObjectPop": "InlinePop",
    "PunchLockupFinale": "Finale",
    "LogoLockupFinale": "LogoFinale",
    "ProductFrameTilt": "ProductUI",
    "StaccatoBeatFlash": "Staccato",
    "ZDepthFlyThrough": "FlyThru",
    "KineticEchoStack": "EchoStack",
    "MaskedWipeInvert": "WipeInvert",
    "TrackingSnapResolve": "Tracking",
}


def render_bespoke_probe_sheet(
    manifest: BespokeRenderManifest,
    work_dir: Path,
    *,
    entry_point: str,
    min_delta: float = 1.2,
) -> tuple[Path, dict[str, Any]]:
    """Captures 2 frames/scene (entry & peak), checks Motion QA delta, and stitches probe_sheet.png."""
    work_dir.mkdir(parents=True, exist_ok=True)
    comp_id = manifest.composition_id or "BespokeLaunch"
    cells: list[tuple[str, Path]] = []
    checked: list[dict[str, Any]] = []
    static_scenes: list[int] = []
    frame_pairs: list[tuple[int, Any, int, Path, int, Path]] = []
    batch_jobs: list[tuple[int, Path]] = []

    for idx, sc in enumerate(manifest.storyboard.scenes, start=1):
        s_start = int(sc.start_frame)
        dur = max(18, int(sc.duration_frames))
        if sc.kinetic_primitive in ("PunchLockupFinale", "LogoLockupFinale"):
            gap_f = int((sc.kinetic_payload or {}).get("breath_gap_frames") or 9)
            f_entry = min(manifest.total_frames - 2, s_start + max(4, gap_f + 2))
        elif sc.kinetic_primitive in ("ZDepthSlamIn", "TrackingSnapResolve", "MetricCounterPunch"):
            f_entry = min(manifest.total_frames - 2, s_start + 3)
        else:
            f_entry = min(manifest.total_frames - 2, s_start + max(4, int(dur * 0.16)))
        f_peak = min(manifest.total_frames - 1, s_start + max(10, int(dur * 0.65)))

        p_entry = (work_dir / f"bespoke_s{idx:02d}_entry.png").resolve()
        p_peak = (work_dir / f"bespoke_s{idx:02d}_peak.png").resolve()
        frame_pairs.append((idx, sc, f_entry, p_entry, f_peak, p_peak))
        batch_jobs.append((f_entry, p_entry))
        batch_jobs.append((f_peak, p_peak))

    batch_ok = _render_stills_batch(entry_point, comp_id, batch_jobs)
    if not batch_ok:
        _log.warning("Falling back to sequential remotion still for %d frames", len(batch_jobs))
        for frm, out_p in batch_jobs:
            _run_remotion_cmd(
                [
                    "still",
                    entry_point,
                    comp_id,
                    str(out_p),
                    f"--frame={frm}",
                    "--concurrency=2",
                ],
                timeout=180.0,
            )

    for idx, sc, _fe, p_entry, _fp, p_peak in frame_pairs:
        delta = _image_mean_diff(p_entry, p_peak)
        is_static = delta < min_delta
        if is_static:
            static_scenes.append(idx)
        checked.append(
            {
                "scene_index": idx,
                "scene_id": sc.id,
                "title": sc.title,
                "delta_entry_peak": round(delta, 2),
                "static": is_static,
            }
        )
        raw_prim = str(sc.kinetic_primitive or sc.layout_archetype or "")
        prim_tag = _SHORT_PRIMITIVE_LABELS.get(raw_prim, raw_prim[:12])
        cells.append((f"S{idx:02d} Entry [{sc.surface_mode}]", p_entry))
        cells.append((f"S{idx:02d} Peak ({prim_tag})", p_peak))

    sheet_path = (work_dir / "probe_sheet.png").resolve()
    _stitch_contact_sheet(cells, sheet_path, is_vertical=(manifest.aspect_ratio == "9:16"))
    motion_report = {
        "passed": len(static_scenes) == 0,
        "checked_scenes": checked,
        "static_scenes": static_scenes,
    }
    return sheet_path, motion_report


async def _evaluate_bespoke_probe_with_vision(
    sheet_png: Path,
    manifest: BespokeRenderManifest,
) -> VisionQaReport:
    has_vision_key = bool(
        os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("OPENROUTER_API_KEY", "").strip()
    )
    if os.getenv("KNOWLY_OFFLINE") == "1" or not has_vision_key:
        return VisionQaReport(passed=True, summary="Vision QA skipped (offline/no key).")

    try:
        from app.ai_router import get_ai_router

        mime = "image/jpeg" if sheet_png.suffix.lower() in (".jpg", ".jpeg") else "image/png"
        headlines = [f"S{i + 1}: {s.headline}" for i, s in enumerate(manifest.storyboard.scenes)]
        prompt = (
            "Inspect this Kinetic Product Launch `probe_sheet.png` (2 frames per scene: Entry and Peak).\n"
            f"Topic: {manifest.storyboard.topic_summary}. Visual world: {manifest.storyboard.visual_world}.\n"
            f"Scenes: {headlines}.\n"
            "IMPORTANT RULES FOR EVALUATION:\n"
            "- IGNORE the small dark metadata header bar above each cell (e.g. 'S01 Entry [dark]', 'S02 Peak (Metric)').\n"
            "- Do NOT flag intentional Entry-frame kinetic animation states as bugs (e.g. motion blur during slam-in, mid-count numbers like '12.0%' on Entry before '99.8%' on Peak, or pre-pop Entry frames before the badge appears).\n"
            "Set passed=false ONLY for genuine blocking visual defects INSIDE the rendered video frames:\n"
            "1. Cut-off, clipped-off-screen, unreadable, glued-together (missing spaces), or overlapping text on Peak frames;\n"
            "2. Pitch-black/blank/frozen Peak frames or stock video template artifacts (empty rounded rectangles, lower-thirds, title plates, watermarks);\n"
            "3. Unreadable low contrast between typography/accent ink and background/video;\n"
            "4. Duplicate B-Roll footage or severe domain mismatch.\n"
            'Return compact single-line JSON: {"passed": true|false, "summary": "<=15 words", '
            '"issues": [{"scene_index": 1, "issue": "specific visual fix needed", "fix_action": "patch_tsx"}]}'
        )
        data, meta = await get_ai_router().vision_json(
            sheet_png.read_bytes(),
            prompt,
            mime_type=mime,
            max_tokens=1536,
            timeout_sec=22.0,
        )
        if data is None:
            reason = str(meta.get("reason") or "unavailable")[:60]
            return VisionQaReport(passed=True, summary=f"Vision QA skipped ({reason}).")
        return VisionQaReport.model_validate(data)
    except Exception as exc:
        _log.warning("Bespoke Vision QA fallback pass: %s", exc)
        return VisionQaReport(passed=True, summary=f"Vision QA fallback pass: {exc}")


async def run_bespoke_vision_qa_loop(
    manifest: BespokeRenderManifest,
    work_dir: Path,
    *,
    entry_point: str,
    max_iterations: int = 2,
) -> tuple[Path, VisionQaReport, dict[str, Any], int, str]:
    """Runs Motion QA + Gemini Flash Vision QA on probe_sheet.png and patches failing SceneXX.tsx files."""
    from app.video_agent import scene_coder

    current_entry = entry_point
    job_dir = Path(manifest.generated_dir)
    bundle_dir = REMOTION_STUDIO_DIR / f"build_bundle_{manifest.job_id}"

    sheet_path = work_dir / "probe_sheet.png"
    last_vision = VisionQaReport(passed=True)
    last_motion: dict[str, Any] = {"passed": True, "checked_scenes": [], "static_scenes": []}
    iterations = 0

    for it in range(1, max_iterations + 1):
        iterations = it
        sheet_path, last_motion = render_bespoke_probe_sheet(
            manifest, work_dir, entry_point=current_entry
        )
        last_vision = await _evaluate_bespoke_probe_with_vision(sheet_path, manifest)
        _log.info(
            "Bespoke Vision QA iter=%d passed=%s issues=%d summary=%r",
            it,
            last_vision.passed,
            len(last_vision.issues),
            last_vision.summary,
        )

        patch_targets: dict[int, tuple[str, str]] = {}
        for s_idx in last_motion.get("static_scenes") or []:
            patch_targets[int(s_idx)] = (
                "Motion QA detected near-static frames between Entry and Peak.",
                "",
            )
        if not last_vision.passed:
            for issue in last_vision.issues:
                s_idx = int(issue.scene_index)
                if 1 <= s_idx <= len(manifest.storyboard.scenes):
                    prev_txt, prev_short = patch_targets.get(s_idx, ("", ""))
                    patch_targets[s_idx] = (
                        (prev_txt + " " + issue.issue).strip(),
                        prev_short or str(issue.shorter_headline or "").strip(),
                    )

        if not patch_targets or it >= max_iterations:
            break

        any_patched = False
        for s_idx, (instr, shorter_hl) in patch_targets.items():
            sc_obj = manifest.storyboard.scenes[s_idx - 1]
            if sc_obj.kinetic_primitive:
                rep_broll = None
                low_instr = instr.lower()
                if (
                    sc_obj.broll_query
                    and sc_obj.broll_asset is not None
                    and os.getenv("KNOWLY_OFFLINE") != "1"
                    and any(
                        k in low_instr
                        for k in (
                            "template",
                            "mismatch",
                            "irrelevant",
                            "broken frame",
                            "шаблон",
                            "не в тему",
                        )
                    )
                ):
                    try:
                        from app.video_agent.broll_harvester import (
                            _domain_fallback_pool,
                            hunt_broll_for_query,
                        )
                        from app.video_agent.schemas import BrollAssetSpec

                        pub_dir = REMOTION_STUDIO_DIR / "public"
                        used_files = {a.media_file for a in manifest.broll_assets if a.media_file}
                        used_files.add(sc_obj.broll_asset.media_file)
                        alt_q = _domain_fallback_pool(manifest.storyboard.topic_summary)[s_idx % 2]
                        hit = await hunt_broll_for_query(
                            alt_q,
                            public_dir=pub_dir,
                            aspect_ratio=manifest.aspect_ratio,
                            exclude_files=used_files,
                            product_domain=manifest.storyboard.topic_summary,
                            scene_headline=sc_obj.headline,
                            video_only=True,
                        )
                        if hit and hit.get("mediaFile"):
                            job_broll_rel = f"broll/{manifest.job_id}/slot_{s_idx:02d}_fix.mp4"
                            dst = pub_dir / job_broll_rel
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(pub_dir / hit["mediaFile"], dst)
                            rep_broll = BrollAssetSpec(
                                slot_id=f"slot_{s_idx:02d}",
                                query=alt_q,
                                media_file=job_broll_rel,
                                width=manifest.width,
                                height=manifest.height,
                                source=str(hit.get("source") or "pixabay_video"),
                            )
                    except Exception:
                        rep_broll = None

                ok = await scene_coder.apply_deterministic_kinetic_qa_fix(
                    job_dir,
                    s_idx,
                    instr,
                    manifest.storyboard,
                    shorter_headline=shorter_hl,
                    music_file=manifest.music_file,
                    replacement_broll=rep_broll,
                )
            else:
                ok = await scene_coder.patch_scene_tsx(
                    job_dir,
                    s_idx,
                    instr,
                    manifest.storyboard,
                    music_file=manifest.music_file,
                )
            if ok:
                any_patched = True
        if not any_patched:
            break
        current_entry = bundle_bespoke_entry(manifest.entry_point, bundle_dir)

    return sheet_path, last_vision, last_motion, iterations, current_entry


def render_bespoke_final_mp4(
    manifest: BespokeRenderManifest,
    output_mp4: Path,
    *,
    entry_point: str,
) -> dict[str, Any]:
    """Renders generated BespokeLaunch composition to Windows-safe H.264 MP4 and probes streams."""
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    comp_id = manifest.composition_id or "BespokeLaunch"
    _run_remotion_cmd(
        [
            "render",
            entry_point,
            comp_id,
            str(output_mp4.resolve()),
            "--concurrency=2",
            "--codec=h264",
            "--pixel-format=yuv420p",
            "--crf=18",
        ],
        timeout=600.0,
    )
    if not output_mp4.is_file() or output_mp4.stat().st_size == 0:
        raise RuntimeError(f"Remotion bespoke render produced empty output: {output_mp4}")
    return probe_mp4_with_ffprobe(output_mp4)
