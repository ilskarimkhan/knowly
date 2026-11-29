"""app/video_agent/pipeline.py - End-to-end adaptive Product Launch Video orchestration."""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Any

from app import artifact_store, session_context
from app.video_agent.asset_manifest import prepare_asset_manifest
from app.video_agent.audio_engine import analyze_beat_map, synthesize_voiceover_track
from app.video_agent.audio_vault import VAULT_DIR, ensure_vault_music_catalog, load_vault_index
from app.video_agent.copywriter import generate_launch_copy_deck, infer_product_domain
from app.video_agent.creative_matrix import (
    choose_creative_direction,
    load_generation_memory,
    record_generation_memory,
)
from app.video_agent.director import build_timeline_spec
from app.video_agent.font_manager import ensure_font_pair_local
from app.video_agent.intake import build_creative_plan
from app.video_agent.preproduction import validate_and_enforce_preproduction
from app.video_agent.renderer import (
    REMOTION_STUDIO_DIR,
    bundle_remotion_project,
    render_final_mp4,
    run_motion_qa,
    run_vision_qa_loop,
    write_props_json,
)
from app.video_agent.schemas import (
    BeatMapSpec,
    CreativeBrief,
    CreativePlan,
    RenderOutputReport,
    VideoTimelineSpec,
    audit_spec_anti_slop,
)
from app.video_agent.spec_lock import locked_spec_for_aspect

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
    memory_path: Path | None = None,
    reference_blueprint_slug: str | None = None,
    on_status: Any = None,
) -> tuple[RenderOutputReport, VideoTimelineSpec, bytes]:
    """Orchestrates CreativeMatrix + Copywriter + Gemini Audio QA + Sharp B-Roll + Motion/Vision QA."""
    eff_job = job_id or f"launch_{uuid.uuid4().hex[:10]}"
    eff_plan = plan or build_creative_plan(brief)
    locked_spec = locked_spec_for_aspect(brief.aspect_ratio, fps=30, reason="pipeline_lock")

    public_dir = REMOTION_STUDIO_DIR / "public"
    fonts_dir = public_dir / "fonts"
    vo_dir = public_dir / "voiceover"
    work_dir = REMOTION_STUDIO_DIR / "out" / eff_job
    work_dir.mkdir(parents=True, exist_ok=True)

    # Read available approved music catalog + recent generation memory so we never clone!
    vault_idx = load_vault_index(VAULT_DIR)
    music_entries = dict(vault_idx.get("music") or {})
    if len(music_entries) < 2:
        music_entries = await ensure_vault_music_catalog(vault_dir=VAULT_DIR, fps=locked_spec.fps)

    direction = choose_creative_direction(
        brief,
        available_music_entries=music_entries,
        memory_path=memory_path,
    )
    from app.video_agent.creative_matrix import (
        choose_reference_blueprint,
        load_reference_blueprints,
    )

    all_bps = load_reference_blueprints()
    chosen_bp = None
    if reference_blueprint_slug:
        chosen_bp = next((b for b in all_bps if b.slug == reference_blueprint_slug), None)
    if chosen_bp is None and all_bps:
        chosen_bp = choose_reference_blueprint(
            brief,
            direction,
            blueprints=all_bps,
            memory_path=memory_path,
        )

    history = load_generation_memory(memory_path)
    last_music_list = (
        [str(history[-1].get("music_file"))] if history and history[-1].get("music_file") else []
    )

    await _notify(
        on_status,
        f"🎨 Мир **{direction.visual_world}** · дуга **{direction.story_arc}** · шрифт `{direction.font_pair}`...",
    )
    copy_deck = await generate_launch_copy_deck(brief)
    font_families, font_faces = await ensure_font_pair_local(direction.font_pair, fonts_dir)

    product_domain = infer_product_domain(brief)
    bp_archetype = str(getattr(chosen_bp, "style_archetype", "dark_ui_hero") or "dark_ui_hero")
    broll_mode = (
        "motion_video_only"
        if bp_archetype in ("hybrid_broll", "ultra_fast_kinetic")
        else "pure_3d_motion"
    )
    if broll_mode == "motion_video_only":
        broll_queries = [
            "developer coding dark laptop screen",
            "hands typing mechanical keyboard studio",
            "digital interface glowing light waves",
        ]
    else:
        broll_queries = []
    scene_headlines = (
        {
            broll_queries[0]: copy_deck.broll_1_headline,
            broll_queries[1]: copy_deck.broll_2_headline,
            broll_queries[2]: copy_deck.masked_type_word,
        }
        if broll_queries
        else {}
    )

    await _notify(
        on_status,
        "🎵 Синхронизирую 99Sounds SFX / музыку из сейфа и проверяю 3D-ассеты...",
    )
    manifest = await prepare_asset_manifest(
        broll_queries,
        public_dir=public_dir,
        broll_mode=broll_mode,  # type: ignore[arg-type]
        aspect_ratio=locked_spec.aspect_ratio,
        visual_preset=direction.preset_compat,
        visual_world=direction.visual_world,
        preferred_music_file=direction.music_file,
        exclude_music_files=last_music_list,
        visual_world_mood=str(direction.world_meta.get("mood_prompt") or ""),
        fps=locked_spec.fps,
        product_domain=product_domain,
        scene_headlines=scene_headlines,
    )
    audio_info = dict(manifest.audio or {})
    sfx_catalog = dict(audio_info.get("sfx") or {})
    music_rel = str(audio_info.get("music_file") or direction.music_file)
    raw_bm = audio_info.get("beat_map")
    beat_map = (
        BeatMapSpec.model_validate(raw_bm)
        if isinstance(raw_bm, dict)
        else analyze_beat_map(public_dir / music_rel, fps=locked_spec.fps)
    )
    broll_map = dict(manifest.broll_by_query or {})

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

    spec = await build_timeline_spec(
        brief,
        eff_plan,
        beat_map=beat_map,
        sfx_catalog=sfx_catalog,
        broll_map=broll_map,
        copy_deck=copy_deck,
        direction=direction,
        reference_blueprint=chosen_bp,
        memory_path=memory_path,
        font_pair_id=direction.font_pair,
        font_families=font_families,
        font_faces=font_faces,
        job_id=eff_job,
        music_file=music_rel,
        voiceover_file=voiceover_rel,
        fps=locked_spec.fps,
    )
    spec, pre_warnings = validate_and_enforce_preproduction(spec, video_only_broll=True)
    if pre_warnings:
        _log.info("Preproduction adjusted/flagged: %s", pre_warnings[:6])
    anti_slop_issues = audit_spec_anti_slop(spec)
    props_path = write_props_json(spec)

    await _notify(on_status, "📦 Собираю Remotion-бандл и прогоняю Motion + Vision QA...")
    entry_point = bundle_remotion_project()
    spec, motion_qa_report = run_motion_qa(spec, props_path, work_dir, entry_point=entry_point)
    spec, sheet_path, qa_report, qa_iters = await run_vision_qa_loop(
        spec, props_path, work_dir, max_iterations=2, entry_point=entry_point
    )

    await _notify(on_status, "🎬 Рендерю финальный MP4 через Remotion (H.264, CRF 18)...")
    final_mp4 = output_mp4 or (REMOTION_STUDIO_DIR / "out" / f"{eff_job}.mp4")
    probe_stats = render_final_mp4(
        spec,
        props_path,
        final_mp4,
        locked_spec=locked_spec,
        entry_point=entry_point,
    )
    mp4_bytes = final_mp4.read_bytes()

    # Record into generation_memory.json AFTER successful render
    record_generation_memory(
        {
            "job_id": eff_job,
            "visual_world": spec.visualWorld,
            "story_arc": spec.storyArc,
            "reference_blueprint_id": spec.referenceBlueprintId,
            "font_pair": spec.fontPairId,
            "music_file": spec.musicFile,
            "scene_sequence": [s.type for s in spec.scenes],
        },
        memory_path=memory_path,
    )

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
        motion_qa_report=motion_qa_report,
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
                "pipeline": "remotion_product_launch_v4",
                "visual_world": spec.visualWorld,
                "story_arc": spec.storyArc,
                "pacing_profile": spec.pacingProfile,
                "preset": spec.visualPreset,
                "font_pair": spec.fontPairId,
                "aspect_ratio": spec.aspectRatio,
                "duration_sec": report.duration_sec,
                "width": report.width,
                "height": report.height,
            },
            summary=f"Product Launch видео ({spec.visualWorld} · {spec.storyArc}, {spec.aspectRatio}, {report.duration_sec:.1f}с)",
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
