"""app/video_agent/pipeline.py - 4-Stage Free-Form Director + Bespoke TSX Codegen Product Launch pipeline."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import uuid
from pathlib import Path
from typing import Any, Literal
from weakref import WeakKeyDictionary

from app import artifact_store, session_context
from app.video_agent.audio_engine import (
    analyze_beat_map,
    compute_bar_frames,
    plan_kinetic_audio_events,
    synthesize_voiceover_track,
)
from app.video_agent.audio_vault import (
    VAULT_DIR,
    ensure_vault_music_catalog,
    load_vault_index,
    sync_audio_to_remotion_public,
)
from app.video_agent.broll_harvester import harvest_real_broll_for_job
from app.video_agent.creative_matrix import (
    choose_creative_direction,
    choose_reference_blueprint,
    load_generation_memory,
    load_reference_blueprints,
    record_generation_memory,
)
from app.video_agent.director import plan_freeform_storyboard
from app.video_agent.font_manager import ensure_font_pair_local
from app.video_agent.intake import build_creative_plan
from app.video_agent.renderer import (
    REMOTION_STUDIO_DIR,
    bundle_bespoke_entry,
    render_bespoke_final_mp4,
    run_bespoke_vision_qa_loop,
)
from app.video_agent.scene_coder import generate_bespoke_job_code
from app.video_agent.schemas import (
    BeatMapSpec,
    BespokeRenderManifest,
    CreativeBrief,
    CreativePlan,
    FreeformStoryboard,
    RenderOutputReport,
    TimelineSceneSpec,
    VideoTimelineSpec,
)
from app.video_agent.spec_lock import locked_spec_for_aspect

_log = logging.getLogger("knowly.video_agent.pipeline")

_RENDER_SEMAPHORES: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    WeakKeyDictionary()
)


def _get_render_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _RENDER_SEMAPHORES.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(1)
        _RENDER_SEMAPHORES[loop] = sem
    return sem


async def _notify(on_status: Any, text: str) -> None:
    if not on_status:
        return
    try:
        res = on_status(text)
        if hasattr(res, "__await__"):
            await res
    except Exception:
        pass


def _timeline_summary_from_manifest(
    brief: CreativeBrief,
    storyboard: FreeformStoryboard,
    *,
    music_file: str,
    width: int,
    height: int,
    fps: int,
    font_families: dict[str, str],
    font_faces: list[Any],
    visual_preset: str,
) -> VideoTimelineSpec:
    """Builds a summary VideoTimelineSpec for reporting/artifact metadata compatibility."""
    summary_scenes: list[TimelineSceneSpec] = []
    for sc in storyboard.scenes:
        broll_file = sc.broll_asset.media_file if sc.broll_asset else None
        summary_scenes.append(
            TimelineSceneSpec(
                id=sc.id,
                type="AppleKineticTypeScene" if not broll_file else "FullBleedMotionBrollScene",
                durationInFrames=max(22, sc.duration_frames),
                surfaceMode=sc.surface_mode,
                headline=sc.headline,
                accentWord=sc.accent_word,
                subline=sc.subline,
                mediaType="video" if broll_file else "none",
                mediaFile=broll_file,
                brollFile=broll_file,
                brollQuery=sc.broll_query,
            )
        )
    has_broll = any(bool(sc.broll_asset) for sc in storyboard.scenes)
    return VideoTimelineSpec(
        jobId=storyboard.job_id,
        fps=fps,
        width=width,
        height=height,
        aspectRatio=brief.aspect_ratio,
        visualWorld=storyboard.visual_world,
        storyArc="manifesto_fast",
        pacingProfile="balanced_keynote",
        visualPreset=visual_preset,  # type: ignore[arg-type]
        brollMode="motion_video_only" if has_broll else "motion_video_only",
        productName=brief.topic_title or brief.product_name or "Launch",
        language=brief.language,
        fontPairId=storyboard.font_pair_id,
        displayFontFamily=font_families.get("display_family", ""),
        bodyFontFamily=font_families.get("body_family", ""),
        accentFontFamily=font_families.get("accent_family", ""),
        monoFontFamily=font_families.get("mono_family", ""),
        fontFaces=font_faces,
        audioMode=brief.audio_mode,
        musicFile=music_file,
        musicVolume=0.45,
        beatMap=BeatMapSpec(
            bpm=storyboard.bpm,
            beatFrames=storyboard.beat_frames,
            dropFrame=storyboard.drop_frame,
        ),
        scenes=summary_scenes,
    )


_IMAGE_ATTACHMENT_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".svg"}
_VIDEO_ATTACHMENT_EXTS = {".mp4", ".mov", ".webm"}


def _stage_user_attachments(
    attachments: list[str],
    public_dir: Path,
    job_id: str,
) -> tuple[str, str, Literal["image", "video", ""]]:
    """Copies existing user-uploaded logo / UI images or videos into public/user_media/<job_id>/."""
    if not attachments:
        return "", "", ""
    dest_dir = public_dir / "user_media" / job_id
    user_logo_file = ""
    user_ui_media_file = ""
    user_ui_media_kind: Literal["image", "video", ""] = ""

    for idx, raw_path in enumerate(attachments):
        try:
            src = Path(str(raw_path or "").strip())
            if not src.is_file():
                continue
            ext = src.suffix.lower()
            if ext not in _IMAGE_ATTACHMENT_EXTS and ext not in _VIDEO_ATTACHMENT_EXTS:
                continue
            dest_dir.mkdir(parents=True, exist_ok=True)
            safe_stem = (
                "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in src.stem)[:32]
                or f"att_{idx + 1}"
            )
            dst_name = f"{idx + 1:02d}_{safe_stem}{ext}"
            dst_path = dest_dir / dst_name
            shutil.copy2(src, dst_path)
            rel = f"user_media/{job_id}/{dst_name}"
            stem_low = src.stem.lower()
            is_logo_hint = any(
                tok in stem_low for tok in ("logo", "brand", "icon", "emblem", "лого")
            )
            if ext in _IMAGE_ATTACHMENT_EXTS and is_logo_hint and not user_logo_file:
                user_logo_file = rel
            elif not user_ui_media_file:
                user_ui_media_file = rel
                user_ui_media_kind = "video" if ext in _VIDEO_ATTACHMENT_EXTS else "image"
        except Exception as exc:
            _log.debug("Failed staging attachment %r: %s", raw_path, exc)

    return user_logo_file, user_ui_media_file, user_ui_media_kind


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
    """4-Stage Free-Form Director + Real B-Roll + Bespoke TSX Codegen + Visual/Motion QA."""
    eff_job = job_id or f"launch_{uuid.uuid4().hex[:10]}"
    eff_plan = plan or build_creative_plan(brief)
    locked_spec = locked_spec_for_aspect(brief.aspect_ratio, fps=30, reason="pipeline_lock")

    public_dir = REMOTION_STUDIO_DIR / "public"
    user_logo_file, user_ui_media_file, user_ui_media_kind = _stage_user_attachments(
        list(brief.attachments or []), public_dir, eff_job
    )
    fonts_dir = public_dir / "fonts"
    props_dir = REMOTION_STUDIO_DIR / "props"
    props_dir.mkdir(parents=True, exist_ok=True)
    work_dir = REMOTION_STUDIO_DIR / "out" / eff_job
    work_dir.mkdir(parents=True, exist_ok=True)

    # Read approved clean music + generation memory so consecutive videos never repeat world/music
    vault_idx = load_vault_index(VAULT_DIR)
    music_entries = dict(vault_idx.get("launch_clean_music") or vault_idx.get("music") or {})
    if len(music_entries) < 2:
        music_entries = await ensure_vault_music_catalog(vault_dir=VAULT_DIR, fps=locked_spec.fps)

    direction = choose_creative_direction(
        brief,
        available_music_entries=music_entries,
        memory_path=memory_path,
    )
    all_bps = load_reference_blueprints()
    inspirations = []
    if reference_blueprint_slug:
        hit_bp = next((b for b in all_bps if b.slug == reference_blueprint_slug), None)
        if hit_bp:
            inspirations.append(hit_bp)
    if not inspirations and all_bps:
        chosen_bp = choose_reference_blueprint(
            brief,
            direction,
            blueprints=all_bps,
            memory_path=memory_path,
        )
        if chosen_bp:
            inspirations.append(chosen_bp)
        for cand_bp in all_bps:
            if cand_bp not in inspirations:
                inspirations.append(cand_bp)
                break

    history = load_generation_memory(memory_path)
    last_music_list = (
        [str(history[-1].get("music_file"))] if history and history[-1].get("music_file") else []
    )

    await _notify(
        on_status,
        f"🎵 Подбираю чистую музыку и SFX для мира **{direction.visual_world}**...",
    )
    audio_info = await sync_audio_to_remotion_public(
        public_dir,
        visual_preset=direction.preset_compat,
        visual_world=direction.visual_world,
        preferred_music_file=direction.music_file,
        exclude_music_files=last_music_list,
        vault_dir=VAULT_DIR,
        fps=locked_spec.fps,
    )
    sfx_catalog = dict(audio_info.get("sfx") or {})
    music_rel = str(audio_info.get("music_file") or direction.music_file)
    raw_bm = audio_info.get("beat_map")
    beat_map = (
        BeatMapSpec.model_validate(raw_bm)
        if isinstance(raw_bm, dict)
        else analyze_beat_map(public_dir / music_rel, fps=locked_spec.fps)
    )
    bar_frames = list(audio_info.get("bar_frames") or []) or compute_bar_frames(
        beat_map.beatFrames, beat_map.bpm, fps=locked_spec.fps
    )
    best_start_sec = float(audio_info.get("best_start_sec") or 0.0)
    font_families, font_faces = await ensure_font_pair_local(direction.font_pair, fonts_dir)

    # STAGE 1: First-Principles Free-Form Director
    await _notify(on_status, "🎬 Stage 1 · Режиссёр проектирует уникальный сценарий с нуля...")
    storyboard = await plan_freeform_storyboard(
        brief,
        beat_map=beat_map,
        bar_frames=bar_frames,
        best_start_sec=best_start_sec,
        direction=direction,
        reference_inspirations=inspirations,
        memory_history=history,
        approved_plan=eff_plan,
        user_logo_file=user_logo_file,
        user_ui_media_file=user_ui_media_file,
        user_ui_media_kind=user_ui_media_kind,
        job_id=eff_job,
        fps=locked_spec.fps,
    )

    # STAGE 2: Real HD B-Roll Harvester (Pixabay Video -> Wikimedia Video -> Playwright Mixkit/Coverr)
    broll_slots = [
        {
            "slot_id": f"slot_{idx + 1:02d}",
            "scene_id": sc.id,
            "query": str(sc.broll_query),
            "headline": sc.headline,
        }
        for idx, sc in enumerate(storyboard.scenes)
        if sc.broll_query and sc.broll_mode != "none"
    ]
    if broll_slots:
        await _notify(
            on_status,
            f"🎥 Stage 2 · Ищу и проверяю {len(broll_slots)} реальных HD .mp4 футажа...",
        )
        harvested = await harvest_real_broll_for_job(
            broll_slots,
            job_id=eff_job,
            public_dir=public_dir,
            aspect_ratio=locked_spec.aspect_ratio,
            topic_context=f"{brief.product_name}: {brief.one_line_pitch or storyboard.topic_summary}",
            visual_mood=str(direction.world_meta.get("mood_prompt") or ""),
            vault_dir=VAULT_DIR,
        )
        slot_by_scene = {s["scene_id"]: s["slot_id"] for s in broll_slots}
        for sc in storyboard.scenes:
            sid = slot_by_scene.get(sc.id)
            if sid and sid in harvested:
                sc.broll_asset = harvested[sid]
            else:
                sc.broll_asset = None
                sc.broll_mode = "none"
                if sc.kinetic_primitive == "InlineObjectPop":
                    sc.kinetic_payload["object_kind"] = "icon"

    # Plan Audio-Text Event Locked SFX mix (every text beat/kick/pop synced to SFX peak frame)
    audio_cues = plan_kinetic_audio_events(
        storyboard,
        sfx_catalog,
        fps=locked_spec.fps,
    )

    voiceover_file = ""
    voiceover_duration_sec = 0.0
    if brief.audio_mode == "with_voiceover" and os.getenv("KNOWLY_OFFLINE") != "1":
        vo_lines = [
            f"{sc.headline}. {sc.subline}".strip(" .") for sc in storyboard.scenes if sc.headline
        ]
        if vo_lines:
            await _notify(on_status, "🎙️ Генерирую опциональный дикторский voiceover...")
            vo_res = await synthesize_voiceover_track(
                vo_lines,
                voiceover_dir=public_dir / "voiceover",
                language=brief.language or "ru",
                job_id=eff_job,
            )
            if vo_res and vo_res.get("file"):
                voiceover_file = str(vo_res["file"])
                voiceover_duration_sec = round(float(vo_res.get("duration_ms") or 0) / 1000.0, 2)

    # STAGE 3: Bespoke TSX Scene Codegen + Static Linter + TypeScript Self-Heal
    await _notify(on_status, "⚙️ Stage 3 · Генерирую уникальные TSX-сцены и проверяю `tsc`...")
    manifest = await generate_bespoke_job_code(
        storyboard,
        audio_cues,
        music_rel,
        font_faces,
        font_families,
        width=locked_spec.width,
        height=locked_spec.height,
        fps=locked_spec.fps,
        aspect_ratio=locked_spec.aspect_ratio,
        voiceover_file=voiceover_file,
        voiceover_duration_sec=voiceover_duration_sec,
        user_logo_file=user_logo_file,
        user_ui_media_file=user_ui_media_file,
        user_ui_media_kind=user_ui_media_kind,
    )
    manifest_path = props_dir / f"{eff_job}.manifest.json"
    manifest_path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

    # STAGE 4: Bundle + Motion QA + Vision QA Self-Heal + Final MP4 Render (serialized by render semaphore)
    render_sem = _get_render_semaphore()
    if render_sem.locked():
        await _notify(on_status, "⏳ В очереди на рендер — жду завершения предыдущего видео...")
    async with render_sem:
        await _notify(on_status, "🔍 Stage 4 · Собираю бандл и прогоняю Motion + Vision QA...")
        bundle_dir = REMOTION_STUDIO_DIR / f"build_bundle_{eff_job}"
        entry_point = bundle_bespoke_entry(manifest.entry_point, bundle_dir)
        try:
            (
                sheet_path,
                qa_report,
                motion_qa_report,
                qa_iters,
                entry_point,
            ) = await run_bespoke_vision_qa_loop(
                manifest,
                work_dir,
                entry_point=entry_point,
                max_iterations=2,
            )

            await _notify(on_status, "🎬 Рендерю финальный MP4 через Remotion (H.264, CRF 18)...")
            final_mp4 = output_mp4 or (REMOTION_STUDIO_DIR / "out" / f"{eff_job}.mp4")
            probe_stats = render_bespoke_final_mp4(manifest, final_mp4, entry_point=entry_point)
        finally:
            if bundle_dir.exists():
                shutil.rmtree(bundle_dir, ignore_errors=True)
            gen_dir = Path(manifest.generated_dir)
            if gen_dir.exists():
                shutil.rmtree(gen_dir, ignore_errors=True)
            for still_p in work_dir.glob("bespoke_s*.png"):
                still_p.unlink(missing_ok=True)

    mp4_bytes = final_mp4.read_bytes()

    record_generation_memory(
        {
            "job_id": eff_job,
            "visual_world": storyboard.visual_world,
            "story_arc": storyboard.story_arc,
            "kinetic_profile": storyboard.story_arc,
            "opening_primitive": storyboard.scenes[0].kinetic_primitive
            if storyboard.scenes
            else "",
            "finale_entry": (
                str((storyboard.scenes[-1].kinetic_payload or {}).get("entry_style") or "")
                if storyboard.scenes
                else ""
            ),
            "total_text_beats": storyboard.total_text_beats,
            "distinct_primitives": storyboard.distinct_primitives,
            "dramaturgy_thesis": storyboard.dramaturgy_thesis,
            "font_pair": storyboard.font_pair_id,
            "music_file": music_rel,
            "broll_files": [a.media_file for a in manifest.broll_assets],
            "scene_sequence": [
                sc.kinetic_primitive or sc.layout_archetype for sc in storyboard.scenes
            ],
        },
        memory_path=memory_path,
    )

    spec_summary = _timeline_summary_from_manifest(
        brief,
        storyboard,
        music_file=music_rel,
        width=locked_spec.width,
        height=locked_spec.height,
        fps=locked_spec.fps,
        font_families=font_families,
        font_faces=font_faces,
        visual_preset=direction.preset_compat,
    )

    report = RenderOutputReport(
        job_id=eff_job,
        mp4_path=str(final_mp4.resolve()),
        props_path=str(manifest_path.resolve()),
        probe_sheet_path=str(sheet_path.resolve()) if sheet_path.is_file() else None,
        duration_sec=float(probe_stats.get("duration_sec") or 0.0),
        width=int(probe_stats.get("width") or locked_spec.width),
        height=int(probe_stats.get("height") or locked_spec.height),
        fps=float(probe_stats.get("fps") or locked_spec.fps),
        vcodec=str(probe_stats.get("vcodec") or "h264"),
        pix_fmt=str(probe_stats.get("pix_fmt") or "yuv420p"),
        has_audio=bool(probe_stats.get("has_audio", True)),
        acodec=str(probe_stats.get("acodec") or ""),
        file_size_bytes=len(mp4_bytes),
        qa_iterations=qa_iters,
        qa_report=qa_report.model_dump(),
        motion_qa_report=motion_qa_report,
        anti_slop_issues=[],
    )

    try:
        art = artifact_store.create_artifact(
            user_id=user_id,
            artifact_type="video",
            title=f"{spec_summary.productName or 'Product'} Launch Video",
            topic=brief.one_line_pitch or spec_summary.productName,
            prompt=brief.one_line_pitch or spec_summary.productName,
            format="mp4",
            file_bytes=mp4_bytes,
            file_ext=".mp4",
            spec=manifest.model_dump(mode="json"),
            metadata={
                "pipeline": "remotion_bespoke_v6",
                "visual_world": storyboard.visual_world,
                "dramaturgy_thesis": storyboard.dramaturgy_thesis,
                "preset": direction.preset_compat,
                "font_pair": storyboard.font_pair_id,
                "aspect_ratio": locked_spec.aspect_ratio,
                "duration_sec": report.duration_sec,
                "width": report.width,
                "height": report.height,
                "broll_count": len(manifest.broll_assets),
            },
            summary=f"Product Launch видео ({storyboard.visual_world}, {locked_spec.aspect_ratio}, {report.duration_sec:.1f}с)",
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

    return report, spec_summary, mp4_bytes


async def patch_rendered_video_scene(
    manifest_path: Path,
    scene_index_1_based: int,
    *,
    new_headline: str | None = None,
    new_subline: str | None = None,
    new_broll_query: str | None = None,
    output_mp4: Path | None = None,
    on_status: Any = None,
) -> tuple[RenderOutputReport, bytes]:
    """Re-synthesizes and re-renders a single edited scene from a saved .manifest.json."""
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")
    manifest = BespokeRenderManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    scenes = manifest.storyboard.scenes
    if scene_index_1_based < 1 or scene_index_1_based > len(scenes):
        raise ValueError(f"scene_index_1_based must be 1..{len(scenes)}, got {scene_index_1_based}")

    sc = scenes[scene_index_1_based - 1]
    if new_headline is not None and new_headline.strip():
        clean_h = " ".join(new_headline.strip().split())
        sc.headline = clean_h
        if sc.kinetic_primitive == "WordKickSwap":
            sc.kinetic_payload["phrase_b"] = clean_h
        elif sc.kinetic_primitive == "StaccatoBeatFlash":
            sc.kinetic_payload["words"] = clean_h.split()[:5]
        elif sc.kinetic_primitive == "SlotMachineWordRoll" and clean_h.split():
            sc.kinetic_payload["anchor_word"] = clean_h.split()[0]
        elif sc.kinetic_primitive == "KineticEchoStack" and isinstance(
            sc.kinetic_payload.get("lines"), list
        ):
            sc.kinetic_payload["lines"] = [clean_h] + [
                str(x) for x in sc.kinetic_payload["lines"][1:]
            ]

    if new_subline is not None and new_subline.strip():
        clean_sub = " ".join(new_subline.strip().split())
        sc.subline = clean_sub
        if sc.kinetic_primitive == "WordKickSwap":
            sc.kinetic_payload["phrase_a"] = clean_sub
        elif sc.kinetic_primitive == "MetricCounterPunch":
            sc.kinetic_payload["label"] = clean_sub

    public_dir = REMOTION_STUDIO_DIR / "public"
    if new_broll_query is not None and new_broll_query.strip():
        clean_q = " ".join(new_broll_query.strip().split())
        sc.broll_query = clean_q
        harvested = await harvest_real_broll_for_job(
            [
                {
                    "slot_id": f"patch_{scene_index_1_based:02d}",
                    "scene_id": sc.id,
                    "query": clean_q,
                    "headline": sc.headline,
                }
            ],
            job_id=f"{manifest.job_id}_p{scene_index_1_based}",
            public_dir=public_dir,
            aspect_ratio=manifest.aspect_ratio,
            topic_context=manifest.storyboard.topic_summary,
            visual_mood="",
            vault_dir=VAULT_DIR,
        )
        new_asset = harvested.get(f"patch_{scene_index_1_based:02d}")
        if new_asset is not None:
            sc.broll_asset = new_asset
            if not sc.broll_mode or sc.broll_mode == "none":
                sc.broll_mode = "full_bleed"

    fonts_dir = public_dir / "fonts"
    font_families, font_faces = await ensure_font_pair_local(
        manifest.storyboard.font_pair_id, fonts_dir
    )
    audio_info = await sync_audio_to_remotion_public(
        public_dir,
        visual_world=manifest.storyboard.visual_world,
        preferred_music_file=manifest.music_file,
        vault_dir=VAULT_DIR,
        fps=manifest.fps,
    )
    sfx_catalog = dict(audio_info.get("sfx") or {})
    audio_cues = plan_kinetic_audio_events(
        manifest.storyboard,
        sfx_catalog,
        fps=manifest.fps,
    )

    updated_manifest = await generate_bespoke_job_code(
        manifest.storyboard,
        audio_cues,
        manifest.music_file,
        font_faces,
        font_families,
        width=manifest.width,
        height=manifest.height,
        fps=manifest.fps,
        aspect_ratio=manifest.aspect_ratio,
        voiceover_file=manifest.voiceover_file,
        voiceover_duration_sec=manifest.voiceover_duration_sec,
        user_logo_file=manifest.user_logo_file,
        user_ui_media_file=manifest.user_ui_media_file,
        user_ui_media_kind=manifest.user_ui_media_kind,
    )
    manifest_path.write_text(updated_manifest.model_dump_json(indent=2), encoding="utf-8")

    work_dir = REMOTION_STUDIO_DIR / "out" / f"{updated_manifest.job_id}_patch"
    work_dir.mkdir(parents=True, exist_ok=True)
    bundle_dir = REMOTION_STUDIO_DIR / f"build_bundle_{updated_manifest.job_id}"
    final_mp4 = output_mp4 or (
        REMOTION_STUDIO_DIR / "out" / f"{updated_manifest.job_id}_patched.mp4"
    )

    async with _get_render_semaphore():
        await _notify(
            on_status,
            f"✏️ Обновляю сцену #{scene_index_1_based} и пересобираю видео...",
        )
        entry_point = bundle_bespoke_entry(updated_manifest.entry_point, bundle_dir)
        try:
            (
                sheet_path,
                qa_report,
                motion_qa_report,
                qa_iters,
                entry_point,
            ) = await run_bespoke_vision_qa_loop(
                updated_manifest,
                work_dir,
                entry_point=entry_point,
                max_iterations=1,
            )
            probe_stats = render_bespoke_final_mp4(
                updated_manifest, final_mp4, entry_point=entry_point
            )
        finally:
            if bundle_dir.exists():
                shutil.rmtree(bundle_dir, ignore_errors=True)
            gen_dir = Path(updated_manifest.generated_dir)
            if gen_dir.exists():
                shutil.rmtree(gen_dir, ignore_errors=True)
            for still_p in work_dir.glob("bespoke_s*.png"):
                still_p.unlink(missing_ok=True)

    mp4_bytes = final_mp4.read_bytes()
    report = RenderOutputReport(
        job_id=updated_manifest.job_id,
        mp4_path=str(final_mp4.resolve()),
        props_path=str(manifest_path.resolve()),
        probe_sheet_path=str(sheet_path.resolve()) if sheet_path.is_file() else None,
        duration_sec=float(probe_stats.get("duration_sec") or 0.0),
        width=int(probe_stats.get("width") or updated_manifest.width),
        height=int(probe_stats.get("height") or updated_manifest.height),
        fps=float(probe_stats.get("fps") or updated_manifest.fps),
        vcodec=str(probe_stats.get("vcodec") or "h264"),
        pix_fmt=str(probe_stats.get("pix_fmt") or "yuv420p"),
        has_audio=bool(probe_stats.get("has_audio", True)),
        acodec=str(probe_stats.get("acodec") or ""),
        file_size_bytes=len(mp4_bytes),
        qa_iterations=qa_iters,
        qa_report=qa_report.model_dump(),
        motion_qa_report=motion_qa_report,
        anti_slop_issues=[],
    )
    return report, mp4_bytes
