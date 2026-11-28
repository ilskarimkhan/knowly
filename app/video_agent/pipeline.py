"""app/video_agent/pipeline.py - Full end-to-end Product Launch Video orchestration."""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Any

from app import artifact_store, session_context
from app.video_agent.asset_hunter import hunt_broll_asset, prepare_studio_audio
from app.video_agent.audio_engine import analyze_beat_map, synthesize_voiceover_track
from app.video_agent.copywriter import generate_launch_copy_deck
from app.video_agent.director import build_timeline_spec
from app.video_agent.font_manager import ensure_font_pair_local, select_font_pair
from app.video_agent.intake import build_creative_plan
from app.video_agent.renderer import (
    REMOTION_STUDIO_DIR,
    render_final_mp4,
    run_vision_qa_loop,
    write_props_json,
)
from app.video_agent.schemas import (
    CreativeBrief,
    CreativePlan,
    RenderOutputReport,
    VideoTimelineSpec,
    audit_spec_anti_slop,
)

_log = logging.getLogger("knowly.video_agent.pipeline")


async def _notify(on_status: Any, text: str) -> None:
    if not on_status:
        return
    try:
        res = on_status(text)
        if hasattr(res, "__await__"):
            await res
    except Exception:
        pass


async def render_product_launch_video(
    brief: CreativeBrief,
    *,
    plan: CreativePlan | None = None,
    user_id: str = "default_user",
    job_id: str = "",
    output_mp4: Path | None = None,
    on_status: Any = None,
) -> tuple[RenderOutputReport, VideoTimelineSpec, bytes]:
    """Orchestrates Fonts + Copywriter + Audio/SFX + B-Roll Hunter + Vision QA + Remotion render."""
    eff_job = job_id or f"launch_{uuid.uuid4().hex[:10]}"
    eff_plan = plan or build_creative_plan(brief)

    public_dir = REMOTION_STUDIO_DIR / "public"
    fonts_dir = public_dir / "fonts"
    vo_dir = public_dir / "voiceover"
    work_dir = REMOTION_STUDIO_DIR / "out" / eff_job
    work_dir.mkdir(parents=True, exist_ok=True)

    await _notify(on_status, "✍️ Пишу чистый копирайт и подбираю кириллическую шрифтовую пару...")
    copy_deck = await generate_launch_copy_deck(brief)
    font_pair_id = select_font_pair(brief)
    font_families, font_faces = await ensure_font_pair_local(font_pair_id, fonts_dir)

    await _notify(on_status, "🎵 Подбираю студийные SFX / музыку и строю Beat Map...")
    sfx_catalog, music_path = await prepare_studio_audio(public_dir, fps=30)
    music_rel = music_path.relative_to(public_dir).as_posix()
    beat_map = analyze_beat_map(music_path, fps=30)

    voiceover_rel: str | None = None
    if brief.audio_mode == "with_voiceover":
        await _notify(on_status, "🎙 Синтезирую дикторскую озвучку и настраиваю ducking...")
        lines = [
            copy_deck.hook_headline,
            copy_deck.broll_1_headline,
            copy_deck.reveal_headline,
            copy_deck.ui_headline,
            copy_deck.contrast_headline,
            copy_deck.product_name,
        ]
        vo_info = await synthesize_voiceover_track(
            lines, voiceover_dir=vo_dir, language=brief.language, job_id=eff_job
        )
        if vo_info:
            voiceover_rel = vo_info["file"]

    await _notify(on_status, "🎞 Охочусь за B-Roll футажами и фото через Vision-фильтр...")
    broll_queries: list[str] = [copy_deck.broll_1_query, copy_deck.broll_2_query]
    for sc in eff_plan.scenes:
        if sc.broll_query and sc.broll_query not in broll_queries:
            broll_queries.append(sc.broll_query)

    broll_map: dict[str, dict[str, str] | None] = {}
    used_broll_files: set[str] = set()
    fallback_queries = [
        "abstract glass light refraction studio",
        "modern workspace minimalist desk warm light",
    ]
    for q in broll_queries[:3]:
        res = await hunt_broll_asset(
            q,
            public_dir=public_dir,
            aspect_ratio=brief.aspect_ratio,
            exclude_files=used_broll_files,
        )
        if not res:
            for fq in fallback_queries:
                res = await hunt_broll_asset(
                    fq,
                    public_dir=public_dir,
                    aspect_ratio=brief.aspect_ratio,
                    exclude_files=used_broll_files,
                )
                if res:
                    break
        broll_map[q] = res
        if res and res.get("mediaFile"):
            used_broll_files.add(res["mediaFile"])

    spec = await build_timeline_spec(
        brief,
        eff_plan,
        beat_map=beat_map,
        sfx_catalog=sfx_catalog,
        broll_map=broll_map,
        copy_deck=copy_deck,
        font_pair_id=font_pair_id,
        font_families=font_families,
        font_faces=font_faces,
        job_id=eff_job,
        music_file=music_rel,
        voiceover_file=voiceover_rel,
        fps=30,
    )
    anti_slop_issues = audit_spec_anti_slop(spec)
    props_path = write_props_json(spec)

    await _notify(
        on_status, "👁 Снимаю 12-кадровый Contact Sheet и проверяю через Gemini Vision QA..."
    )
    spec, sheet_path, qa_report, qa_iters = await run_vision_qa_loop(
        spec, props_path, work_dir, max_iterations=2
    )

    await _notify(on_status, "🎬 Рендерю финальный MP4 через Remotion (H.264, CRF 18)...")
    final_mp4 = output_mp4 or (REMOTION_STUDIO_DIR / "out" / f"{eff_job}.mp4")
    probe_stats = render_final_mp4(spec, props_path, final_mp4)
    mp4_bytes = final_mp4.read_bytes()

    report = RenderOutputReport(
        job_id=eff_job,
        mp4_path=str(final_mp4.resolve()),
        props_path=str(props_path.resolve()),
        probe_sheet_path=str(sheet_path.resolve()) if sheet_path.is_file() else None,
        duration_sec=float(probe_stats.get("duration_sec") or 0.0),
        width=int(probe_stats.get("width") or spec.width),
        height=int(probe_stats.get("height") or spec.height),
        fps=float(probe_stats.get("fps") or spec.fps),
        vcodec=str(probe_stats.get("vcodec") or "h264"),
        pix_fmt=str(probe_stats.get("pix_fmt") or "yuv420p"),
        has_audio=bool(probe_stats.get("has_audio", True)),
        acodec=str(probe_stats.get("acodec") or ""),
        file_size_bytes=len(mp4_bytes),
        qa_iterations=qa_iters,
        qa_report=qa_report.model_dump(),
        anti_slop_issues=anti_slop_issues,
    )

    try:
        art = artifact_store.create_artifact(
            user_id=user_id,
            artifact_type="video",
            title=f"{spec.productName or 'Product'} Launch Video",
            topic=brief.one_line_pitch or spec.productName,
            prompt=brief.one_line_pitch or spec.productName,
            format="mp4",
            file_bytes=mp4_bytes,
            file_ext=".mp4",
            spec=spec.model_dump(mode="json"),
            metadata={
                "pipeline": "remotion_product_launch_v2",
                "preset": spec.visualPreset,
                "font_pair": spec.fontPairId,
                "aspect_ratio": spec.aspectRatio,
                "duration_sec": report.duration_sec,
                "width": report.width,
                "height": report.height,
            },
            summary=f"Product Launch видео ({spec.aspectRatio}, {report.duration_sec:.1f}с, шрифт {spec.fontPairId})",
        )
        session_context.record_versioned_artifact(
            user_id=user_id,
            artifact_id=art.artifact_id,
            artifact_type="video",
            title=art.title,
            topic=art.topic,
        )
    except Exception as exc:
        _log.debug("ArtifactStore persistence skipped: %s", exc)

    return report, spec, mp4_bytes
