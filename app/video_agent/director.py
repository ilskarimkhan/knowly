"""app/video_agent/director.py - CreativeMatrix-driven dynamic VideoTimelineSpec builder."""

from __future__ import annotations

import logging
import math
import os
import re
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field

from app.video_agent.audio_engine import compute_bar_frames, snap_timeline_to_beats
from app.video_agent.copywriter import (
    LaunchCopyDeck,
    generate_launch_copy_deck,
    infer_product_domain,
)
from app.video_agent.creative_matrix import (
    CreativeDirection,
    choose_creative_direction,
    choose_reference_blueprint,
    subdivide_long_blueprint_shots,
)
from app.video_agent.preproduction import validate_and_enforce_preproduction
from app.video_agent.schemas import (
    AI_SLOP_STOPWORDS,
    BeatMapSpec,
    BreathGapSpec,
    CreativeBrief,
    CreativePlan,
    FontFaceSpec,
    FontPairId,
    FreeformScenePlan,
    FreeformStoryboard,
    MontageClipSpec,
    RapidBeatItem,
    SurfaceMode,
    TimelineSceneSpec,
    VideoTimelineSpec,
    audit_spec_anti_slop,
    is_grammatically_complete_phrase,
    tighten_headline,
    validate_no_cliches_and_word_limits,
)
from app.video_agent.spec_lock import locked_spec_for_aspect

load_dotenv()

_log = logging.getLogger("knowly.video_agent.director")


def _pick_accent_word(headline: str, fallback: str = "") -> str:
    words = [w.strip(".,!?:;«»\"'") for w in headline.split() if w.strip(".,!?:;«»\"'")]
    if not words:
        return fallback
    long_w = [w for w in words if len(w) >= 4]
    return long_w[-1] if long_w else words[-1]


def _resolve_broll(
    broll_map: dict[str, dict[str, str] | None],
    query: str,
    *,
    used_files: set[str],
) -> tuple[str, str | None]:
    """Resolves strictly a verified .mp4 video clip without static photo fallbacks or duplicates."""
    hit = broll_map.get(query)
    if hit and hit.get("mediaFile"):
        mf = str(hit["mediaFile"])
        if hit.get("mediaType") == "video" and mf.lower().endswith(".mp4") and mf not in used_files:
            used_files.add(mf)
            return "video", mf
    for val in broll_map.values():
        if val and val.get("mediaFile"):
            mf = str(val["mediaFile"])
            if (
                val.get("mediaType") == "video"
                and mf.lower().endswith(".mp4")
                and mf not in used_files
            ):
                used_files.add(mf)
                return "video", mf
    return "none", None


def enforce_pacing_and_polarity(
    spec: VideoTimelineSpec,
    direction: CreativeDirection | dict[str, Any] | None = None,
) -> VideoTimelineSpec:
    """Enforces <=2 centered scenes, <=2 editorial_italic scenes, crisp cuts, and alternating polarity."""
    if isinstance(direction, CreativeDirection):
        hook_max_sec = float(direction.pacing_meta.get("hook_max_sec") or 2.2)
    elif isinstance(direction, dict):
        hook_max_sec = float(direction.get("hook_max_sec") or 2.2)
    else:
        hook_max_sec = 2.2
    hook_max_frames = int(round(hook_max_sec * spec.fps))

    centered_count = 0
    italic_count = 0
    prev_mode: SurfaceMode | None = None

    for idx, sc in enumerate(spec.scenes):
        if (
            idx == 0
            and sc.type == "KineticHookScene"
            and sc.durationInFrames > max(48, hook_max_frames)
        ):
            sc.durationInFrames = max(48, hook_max_frames)

        # Keep centered_minimal to max 2 scenes (typically hook & lockup)
        if sc.layoutVariant == "centered_minimal":
            centered_count += 1
            if centered_count > 2:
                sc.layoutVariant = "swiss_asymmetric"

        # Limit editorial_italic emphasis to max 2 scenes
        if sc.emphasisStyle == "editorial_italic":
            italic_count += 1
            if italic_count > 2:
                sc.emphasisStyle = "weight_contrast" if idx % 2 == 0 else "accent_color"

        if (
            sc.type in ("BrollCutawayScene", "RapidBrollMontageScene", "subsecond_macro_montage")
            and sc.mediaType != "none"
            and sc.mediaFile
        ):
            sc.surfaceMode = "media"
        elif sc.type == "staccato_stutter":
            pass
        elif (
            prev_mode is not None
            and sc.surfaceMode == prev_mode
            and sc.surfaceMode != "media"
            and sc.type
            not in (
                "Continuous3DUiWorld",
                "UiMorphStageScene",
                "wireframe_split_ui",
                "BrandLockupScene",
            )
        ):
            sc.surfaceMode = "light" if prev_mode == "dark" else "dark"

        # Crisp non-ghost transitions: hard_cut (0fr), whip_pan (6fr), shutter_wipe (8fr)
        if sc.transitionType == "whip_pan":
            sc.transitionDurationInFrames = 6
        elif sc.transitionType == "shutter_wipe":
            sc.transitionDurationInFrames = 8
        elif sc.transitionType == "wipe":
            sc.transitionDurationInFrames = 8
        elif sc.transitionType in ("cut", "hard_cut", "zoom_cut") or idx == len(spec.scenes) - 1:
            sc.transitionType = "hard_cut"
            sc.transitionDurationInFrames = 0
        else:
            sc.transitionType = "hard_cut"
            sc.transitionDurationInFrames = 0

        if sc.cameraBoost < 1.0:
            sc.cameraBoost = 1.0
        prev_mode = sc.surfaceMode
    return spec


def _scene_starts_for_spec(spec: VideoTimelineSpec) -> list[int]:
    starts: list[int] = []
    cur = 0
    n = len(spec.scenes)
    for idx, sc in enumerate(spec.scenes):
        starts.append(cur)
        is_cut = sc.transitionType in ("cut", "hard_cut", "zoom_cut") or idx == n - 1
        trans = 0 if is_cut else sc.transitionDurationInFrames
        cur += max(1, sc.durationInFrames - trans)
    return starts


def _steps_from_reference_blueprint(
    blueprint: Any,
    fallback_steps: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Translates a subdivided ReferenceBlueprint's shot_map into 7-10 archetype-aware steps."""
    guarded_bp = subdivide_long_blueprint_shots(blueprint)
    raw_shots = list(getattr(guarded_bp, "shot_map", []) or [])
    if len(raw_shots) < 3:
        return fallback_steps

    archetype = str(getattr(guarded_bp, "style_archetype", "dark_ui_hero") or "dark_ui_hero")
    layout_to_scene = {
        "centered": ("AppleKineticTypeScene", "centered_minimal"),
        "split_50_50": ("ContrastSplitScene", "full_curtain"),
        "swiss_asymmetric": ("AppleKineticTypeScene", "centered_minimal"),
        "framed_cinema": ("FullBleedMotionBrollScene", "full_bleed_montage"),
        "ui_zoom": ("Continuous3DUiWorld", "ui_stage"),
        "giant_word_mask": ("AppleKineticTypeScene", "centered_minimal"),
    }

    # Collapse runs of consecutive fast b-roll shots into RapidBrollMontageScene buckets
    merged: list[dict[str, Any]] = []
    i = 0
    while i < len(raw_shots):
        sh = raw_shots[i]
        pol = str(getattr(sh, "surface_polarity", "dark"))
        dur = float(getattr(sh, "duration_sec", 1.5))
        if pol == "broll" and dur < 1.8:
            j = i + 1
            grp_dur = dur
            while j < len(raw_shots) and len(merged) < 12 and (j - i) < 3:
                nxt = raw_shots[j]
                if (
                    str(getattr(nxt, "surface_polarity", "")) == "broll"
                    and float(getattr(nxt, "duration_sec", 2.0)) < 1.8
                ):
                    grp_dur += float(getattr(nxt, "duration_sec", 1.2))
                    j += 1
                else:
                    break
            if j - i >= 2:
                merged.append(
                    {
                        "slot": f"montage_{i}",
                        "type": "RapidBrollMontageScene",
                        "layout": "full_bleed_montage",
                        "surface": "media",
                        "text_anim": str(getattr(sh, "text_animation", "beat_punch")),
                        "emphasis": "clean_monochrome",
                        "transition": "hard_cut",
                        "raw_dur": grp_dur,
                        "breath_before": bool(getattr(sh, "has_breath_gap_before", False)),
                    }
                )
                i = j
                continue

        sc_type, layout_var = layout_to_scene.get(
            str(getattr(sh, "layout_variant", "split_50_50")),
            ("SplitEditorialScene", "split_50_50"),
        )
        trans_raw = str(getattr(sh, "transition_out", "hard_cut"))
        trans = "hard_cut" if trans_raw == "zoom_through" else trans_raw
        merged.append(
            {
                "slot": f"shot_{i + 1}",
                "type": sc_type,
                "layout": layout_var,
                "surface": "media" if pol == "broll" else pol,
                "text_anim": str(getattr(sh, "text_animation", "masked_rise")),
                "emphasis": "weight_contrast" if i % 2 == 0 else "accent_color",
                "transition": trans,
                "raw_dur": max(0.8, dur),
                "breath_before": bool(getattr(sh, "has_breath_gap_before", False))
                or str(getattr(sh, "sfx_cue", "")) == "silence_drop",
            }
        )
        i += 1

    # Reduce cleanly to at most 8 intermediate steps (leaving slot 0 hook & last lockup)
    if len(merged) > 9:
        sample_idx = [0]
        inner_count = 7
        span = len(merged) - 2
        for k in range(1, inner_count + 1):
            pick = 1 + min(span - 1, int(round((k - 0.5) * span / inner_count)))
            if pick not in sample_idx and pick < len(merged) - 1:
                sample_idx.append(pick)
        sample_idx.append(len(merged) - 1)
        merged = [merged[idx_m] for idx_m in sample_idx]

    # Cohesive 5-6 act Storyboard assembly from subdivided ReferenceBlueprint
    merged[0]["slot"] = "hook"
    merged[0]["type"] = "AppleKineticTypeScene"
    merged[0]["layout"] = "centered_minimal"
    merged[0]["surface"] = "dark"
    merged[0]["transition"] = "hard_cut"

    if len(merged) >= 2:
        merged[-1]["slot"] = "lockup"
        merged[-1]["type"] = "BrandLockupScene"
        merged[-1]["layout"] = "centered_minimal"
        merged[-1]["surface"] = "dark"
        merged[-1]["transition"] = "hard_cut"

    is_broll_arch = archetype in ("hybrid_broll", "ultra_fast_kinetic")
    story_steps: list[dict[str, Any]] = [
        {
            "slot": "hook",
            "type": "AppleKineticTypeScene",
            "layout": "centered_minimal",
            "surface": "dark",
            "text_anim": "masked_rise",
            "emphasis": "accent_color",
            "transition": "hard_cut",
            "raw_dur": 2.3,
            "breath_before": False,
        }
    ]
    if archetype == "ultra_fast_kinetic":
        story_steps.append(
            {
                "slot": "staccato",
                "type": "staccato_stutter",
                "layout": "centered_minimal",
                "surface": "dark",
                "text_anim": "beat_punch",
                "emphasis": "clean_monochrome",
                "transition": "hard_cut",
                "raw_dur": 1.6,
                "breath_before": False,
            }
        )
    else:
        story_steps.append(
            {
                "slot": "contrast",
                "type": "ContrastSplitScene",
                "layout": "full_curtain",
                "surface": "light",
                "text_anim": "beat_punch",
                "emphasis": "accent_color",
                "transition": "hard_cut",
                "raw_dur": 3.4,
                "breath_before": True,
            }
        )

    # Single continuous 7-9s 3D UI Hero flight (never split into duplicate consecutive UI slides)
    ui_raw_dur = 8.0 if archetype == "dark_ui_hero" else 7.4
    story_steps.append(
        {
            "slot": "continuous_3d_ui",
            "type": "Continuous3DUiWorld",
            "layout": "ui_stage",
            "surface": "dark",
            "text_anim": "masked_rise",
            "emphasis": "accent_color",
            "transition": "whip_pan",
            "raw_dur": ui_raw_dur,
            "breath_before": True,
        }
    )

    if is_broll_arch:
        story_steps.append(
            {
                "slot": "motion_broll",
                "type": "FullBleedMotionBrollScene",
                "layout": "full_bleed_montage",
                "surface": "media",
                "text_anim": "masked_rise",
                "emphasis": "accent_color",
                "transition": "hard_cut",
                "raw_dur": 2.8,
                "breath_before": False,
            }
        )

    story_steps.append(
        {
            "slot": "proof_beats",
            "type": "RapidKineticBeatsScene",
            "layout": "kinetic_grid",
            "surface": "accent",
            "text_anim": "beat_punch",
            "emphasis": "weight_contrast",
            "transition": "hard_cut",
            "raw_dur": 4.2,
            "breath_before": False,
        }
    )
    story_steps.append(
        {
            "slot": "lockup",
            "type": "BrandLockupScene",
            "layout": "centered_minimal",
            "surface": "dark",
            "text_anim": "masked_rise",
            "emphasis": "clean_monochrome",
            "transition": "hard_cut",
            "raw_dur": 3.0,
            "breath_before": False,
        }
    )

    total_raw = sum(max(0.8, float(s["raw_dur"])) for s in story_steps) or 1.0
    for step in story_steps:
        step["weight"] = round(max(0.06, float(step["raw_dur"]) / total_raw), 4)
    return story_steps


def _schedule_breath_gaps_for_spec(spec: VideoTimelineSpec, blueprint: Any | None) -> None:
    """Places 0.25-0.35s -28dB breath gaps before the hero UI reveal or blueprint silence_drop."""
    if blueprint is None and not getattr(spec, "referenceBlueprintId", ""):
        return
    starts = _scene_starts_for_spec(spec)
    gaps: list[BreathGapSpec] = []
    gap_frames = max(7, min(11, int(round(0.30 * spec.fps))))  # 0.30s = 9fr at 30fps

    # Anchor before Hero UI reveal (Continuous3DUiWorld / UiMorphStageScene / wireframe_split_ui)
    for idx, sc in enumerate(spec.scenes):
        if (
            sc.type in ("Continuous3DUiWorld", "UiMorphStageScene", "wireframe_split_ui")
            and starts[idx] >= 24
        ):
            st = max(12, starts[idx] - gap_frames)
            en = starts[idx]
            if en > st:
                gaps.append(BreathGapSpec(startFrame=st, endFrame=en, duckDb=-28.0, fadeFrames=3))
                break

    if not gaps and len(spec.scenes) >= 3 and starts[-1] >= 48:
        en = starts[-1]
        st = max(12, en - gap_frames)
        gaps.append(BreathGapSpec(startFrame=st, endFrame=en, duckDb=-28.0, fadeFrames=3))

    # Also honor extra blueprint breath_gap if separated cleanly from hero gap
    if blueprint is not None:
        bp_gaps = list(getattr(blueprint, "breath_gaps", []) or [])
        bp_dur = max(1.0, float(getattr(blueprint, "duration_sec", 0.0) or 25.0))
        total_frames = max(60, sum(s.durationInFrames for s in spec.scenes))
        for bg in bp_gaps[:1]:
            rel = float(getattr(bg, "end_sec", 0.0)) / bp_dur
            cand_end = int(round(rel * total_frames))
            if 36 <= cand_end <= total_frames - 45:
                if not any(abs(g.endFrame - cand_end) < 45 for g in gaps):
                    nearest_cut = min(
                        starts[1:], key=lambda sf: abs(sf - cand_end), default=cand_end
                    )
                    if abs(nearest_cut - cand_end) <= 12:
                        cand_end = nearest_cut
                    gaps.append(
                        BreathGapSpec(
                            startFrame=max(12, cand_end - gap_frames),
                            endFrame=cand_end,
                            duckDb=-28.0,
                            fadeFrames=3,
                        )
                    )

    spec.breathGaps = sorted(gaps, key=lambda g: g.startFrame)[:2]
    spec.breathGapFrames = [g.startFrame for g in spec.breathGaps]

    # Populate transientFlashFrames on staccato_stutter beats + hero reveal impact
    flashes: list[int] = []
    for idx, sc in enumerate(spec.scenes):
        if sc.type == "staccato_stutter":
            seg = max(9, sc.durationInFrames // 3)
            flashes.extend([starts[idx], starts[idx] + seg, starts[idx] + seg * 2])
    if getattr(spec, "letterboxMode", "none") == "cinema_punch":
        for g in spec.breathGaps:
            flashes.append(g.endFrame)
    spec.transientFlashFrames = sorted(set(flashes))


async def build_timeline_spec(
    brief: CreativeBrief,
    plan: CreativePlan | None = None,
    *,
    beat_map: BeatMapSpec,
    sfx_catalog: dict[str, dict[str, Any]],
    broll_map: dict[str, dict[str, str] | None] | None = None,
    copy_deck: LaunchCopyDeck | None = None,
    direction: CreativeDirection | None = None,
    reference_blueprint: Any | None = None,
    use_reference_blueprint: bool = True,
    blueprints_dir: Path | None = None,
    memory_path: Path | None = None,
    font_pair_id: FontPairId | None = None,
    font_families: dict[str, str] | None = None,
    font_faces: list[FontFaceSpec] | None = None,
    job_id: str,
    music_file: str | None = None,
    voiceover_file: str | None = None,
    fps: int = 30,
) -> VideoTimelineSpec:
    """Builds a unique, non-cloned VideoTimelineSpec driven by CreativeDirection & ReferenceBlueprint."""
    _ = plan
    deck = copy_deck or await generate_launch_copy_deck(brief)
    eff_dir = direction or choose_creative_direction(brief, memory_path=memory_path)
    eff_bp = reference_blueprint
    if eff_bp is None and use_reference_blueprint:
        eff_bp = choose_reference_blueprint(
            brief,
            eff_dir,
            blueprints_dir=blueprints_dir,
            memory_path=memory_path,
        )
    eff_broll = broll_map or {}

    locked = locked_spec_for_aspect(brief.aspect_ratio, fps=fps, reason="director_lock")
    prod = deck.product_name or brief.product_name or "Продукт"

    used_media: set[str] = set()
    m1_type, m1_file = _resolve_broll(eff_broll, deck.broll_1_query, used_files=used_media)
    m2_type, m2_file = _resolve_broll(eff_broll, deck.broll_2_query, used_files=used_media)
    m3_type, m3_file = _resolve_broll(eff_broll, deck.broll_3_query, used_files=used_media)

    all_media_items = [
        (val["mediaType"], val["mediaFile"])
        for val in eff_broll.values()
        if isinstance(val, dict) and val.get("mediaFile")
    ]
    if not all_media_items and m1_file:
        all_media_items = [(m1_type, m1_file)]

    total_frames_target = max(16 * fps, min(40 * fps, int(round(brief.duration_sec * fps))))
    pacing_meta = eff_dir.pacing_meta
    beat_item_fr = int(pacing_meta.get("beat_item_frames") or 33)
    montage_clip_fr = int(pacing_meta.get("montage_clip_frames") or 26)

    beats = deck.rapid_beats[:3]
    beat_modes = ("accent", "dark", "light")
    rapid_items = [
        RapidBeatItem(
            text=rb.text,
            accentWord=rb.accent_word or _pick_accent_word(rb.text),
            surfaceMode=beat_modes[i % len(beat_modes)],  # type: ignore[arg-type]
            durationInFrames=beat_item_fr,
        )
        for i, rb in enumerate(beats)
    ]

    montage_clips: list[MontageClipSpec] = []
    for m_idx in range(3):
        cap = deck.montage_words[m_idx] if m_idx < len(deck.montage_words) else "СКОРОСТЬ"
        if m_idx < len(all_media_items):
            mt, mf = all_media_items[m_idx]
        else:
            mt, mf = m1_type, m1_file
        montage_clips.append(
            MontageClipSpec(
                mediaType=mt,  # type: ignore[arg-type]
                mediaFile=mf,
                caption=cap,
                accentWord=_pick_accent_word(cap),
                durationInFrames=montage_clip_fr,
            )
        )

    if eff_bp is not None and getattr(eff_bp, "shot_map", None):
        steps = _steps_from_reference_blueprint(eff_bp, list(eff_dir.arc_meta.get("steps") or []))
    else:
        steps = [
            {
                "slot": "hook",
                "type": "AppleKineticTypeScene",
                "layout": "centered_minimal",
                "surface": "dark",
                "text_anim": "masked_rise",
                "emphasis": "accent_color",
                "transition": "hard_cut",
                "weight": 0.12,
            },
            {
                "slot": "contrast",
                "type": "ContrastSplitScene",
                "layout": "full_curtain",
                "surface": "light",
                "text_anim": "beat_punch",
                "emphasis": "accent_color",
                "transition": "hard_cut",
                "weight": 0.16,
            },
            {
                "slot": "continuous_3d_ui",
                "type": "Continuous3DUiWorld",
                "layout": "ui_stage",
                "surface": "dark",
                "text_anim": "masked_rise",
                "emphasis": "accent_color",
                "transition": "whip_pan",
                "weight": 0.36,
            },
            {
                "slot": "proof_beats",
                "type": "RapidKineticBeatsScene",
                "layout": "kinetic_grid",
                "surface": "accent",
                "text_anim": "beat_punch",
                "emphasis": "weight_contrast",
                "transition": "hard_cut",
                "weight": 0.21,
            },
            {
                "slot": "lockup",
                "type": "BrandLockupScene",
                "layout": "centered_minimal",
                "surface": "dark",
                "text_anim": "masked_rise",
                "emphasis": "clean_monochrome",
                "transition": "hard_cut",
                "weight": 0.15,
            },
        ]
    scenes: list[TimelineSceneSpec] = []
    split_counter = 0
    used_primary_ui_headline = False

    for idx, step in enumerate(steps):
        sc_type = str(step["type"])
        surface = str(step["surface"])
        text_anim = str(step["text_anim"])
        emphasis = str(step["emphasis"])
        trans = str(step["transition"])
        weight = float(step["weight"])
        dur = max(26, int(round(total_frames_target * weight)))
        slot = str(step.get("slot") or f"s{idx + 1}")
        sc_id = f"s{idx + 1}_{slot}"

        if sc_type in ("KineticHookScene", "AppleKineticTypeScene"):
            scenes.append(
                TimelineSceneSpec(
                    id=sc_id,
                    type="AppleKineticTypeScene",
                    durationInFrames=max(56, dur),
                    surfaceMode=surface,  # type: ignore[arg-type]
                    layoutVariant="centered_minimal",
                    textAnimation=text_anim,  # type: ignore[arg-type]
                    emphasisStyle=emphasis,  # type: ignore[arg-type]
                    transitionType=trans,  # type: ignore[arg-type]
                    headline=deck.hook_headline if idx == 0 else deck.reveal_headline,
                    accentWord=deck.hook_accent_word
                    if idx == 0
                    else (deck.reveal_accent or _pick_accent_word(deck.reveal_headline)),
                    subline=deck.hook_subline if idx == 0 else deck.reveal_subline,
                )
            )
        elif sc_type == "FullBleedMotionBrollScene":
            has_vid = bool(m1_type == "video" and m1_file and m1_file.lower().endswith(".mp4"))
            scenes.append(
                TimelineSceneSpec(
                    id=sc_id,
                    type="FullBleedMotionBrollScene",
                    durationInFrames=max(64, dur),
                    surfaceMode="media" if has_vid else "dark",
                    layoutVariant="full_bleed_montage",
                    textAnimation=text_anim,  # type: ignore[arg-type]
                    emphasisStyle=emphasis,  # type: ignore[arg-type]
                    transitionType=trans,  # type: ignore[arg-type]
                    headline=deck.broll_1_headline,
                    accentWord=deck.broll_1_accent or _pick_accent_word(deck.broll_1_headline),
                    subline=deck.reveal_subline,
                    mediaType="video" if has_vid else "none",
                    mediaFile=m1_file if has_vid else None,
                )
            )
        elif sc_type == "RapidBrollMontageScene":
            m_dur = sum(c.durationInFrames for c in montage_clips)
            scenes.append(
                TimelineSceneSpec(
                    id=sc_id,
                    type="RapidBrollMontageScene",
                    durationInFrames=max(66, m_dur),
                    surfaceMode="media",
                    layoutVariant="full_bleed_montage",
                    textAnimation=text_anim,  # type: ignore[arg-type]
                    emphasisStyle=emphasis,  # type: ignore[arg-type]
                    transitionType=trans,  # type: ignore[arg-type]
                    headline=deck.broll_1_headline,
                    accentWord=deck.broll_1_accent or _pick_accent_word(deck.broll_1_headline),
                    mediaType=m1_type,  # type: ignore[arg-type]
                    mediaFile=m1_file,
                    montageClips=montage_clips,
                )
            )
        elif sc_type == "SplitEditorialScene":
            split_pos = "left" if split_counter % 2 == 0 else "right"
            split_counter += 1
            use_m2 = split_counter % 2 == 0 and m2_file
            hl = deck.broll_2_headline if use_m2 else deck.broll_1_headline
            sub = deck.reveal_subline if use_m2 else deck.hook_subline
            scenes.append(
                TimelineSceneSpec(
                    id=sc_id,
                    type="SplitEditorialScene",
                    durationInFrames=max(48, dur),
                    surfaceMode=surface,  # type: ignore[arg-type]
                    layoutVariant="split_50_50",
                    textAnimation=text_anim,  # type: ignore[arg-type]
                    emphasisStyle=emphasis,  # type: ignore[arg-type]
                    splitPosition=split_pos,  # type: ignore[arg-type]
                    markerLabel=f"0{idx + 1} · {deck.reveal_eyebrow or 'ДЕТАЛИ'}",
                    transitionType=trans,  # type: ignore[arg-type]
                    headline=hl,
                    accentWord=_pick_accent_word(hl),
                    subline=sub,
                    mediaType=m2_type if use_m2 else m1_type,  # type: ignore[arg-type]
                    mediaFile=m2_file if use_m2 else m1_file,
                )
            )
        elif sc_type == "FramedCinemaScene":
            hl = deck.broll_2_headline or deck.broll_1_headline
            scenes.append(
                TimelineSceneSpec(
                    id=sc_id,
                    type="FramedCinemaScene",
                    durationInFrames=max(48, dur),
                    surfaceMode=surface,  # type: ignore[arg-type]
                    layoutVariant="framed_cinema",
                    textAnimation=text_anim,  # type: ignore[arg-type]
                    emphasisStyle=emphasis,  # type: ignore[arg-type]
                    markerLabel=f"{prod.upper()} · СТУДИЯ",
                    transitionType=trans,  # type: ignore[arg-type]
                    headline=hl,
                    accentWord=_pick_accent_word(hl),
                    subline=deck.masked_type_subline,
                    mediaType=m3_type if m3_file else m2_type,  # type: ignore[arg-type]
                    mediaFile=m3_file or m2_file or m1_file,
                )
            )
        elif sc_type == "SwissAsymmetricScene":
            hl = deck.reveal_headline
            scenes.append(
                TimelineSceneSpec(
                    id=sc_id,
                    type="SwissAsymmetricScene",
                    durationInFrames=max(48, dur),
                    surfaceMode=surface,  # type: ignore[arg-type]
                    layoutVariant="swiss_asymmetric",
                    textAnimation=text_anim,  # type: ignore[arg-type]
                    emphasisStyle=emphasis,  # type: ignore[arg-type]
                    markerLabel=f"{idx + 1:02d} / {deck.reveal_eyebrow or 'СИСТЕМА'}",
                    transitionType=trans,  # type: ignore[arg-type]
                    headline=hl,
                    accentWord=deck.reveal_accent or _pick_accent_word(hl),
                    subline=deck.reveal_subline,
                )
            )
        elif sc_type == "MaskedTypeScene":
            scenes.append(
                TimelineSceneSpec(
                    id=sc_id,
                    type="MaskedTypeScene",
                    durationInFrames=max(48, dur),
                    surfaceMode="dark",
                    layoutVariant="masked_word_zoom",
                    textAnimation="beat_punch",
                    emphasisStyle="clean_monochrome",
                    transitionType="hard_cut",
                    headline=deck.masked_type_word,
                    subline=deck.masked_type_subline,
                    mediaType=m2_type if m2_file else m1_type,  # type: ignore[arg-type]
                    mediaFile=m2_file or m1_file,
                    noiseVariant="fluid_mesh",
                )
            )
        elif sc_type == "FluidAuraScene":
            scenes.append(
                TimelineSceneSpec(
                    id=sc_id,
                    type="FluidAuraScene",
                    durationInFrames=max(40, dur),
                    surfaceMode=surface,  # type: ignore[arg-type]
                    layoutVariant="swiss_asymmetric",
                    textAnimation=text_anim,  # type: ignore[arg-type]
                    emphasisStyle=emphasis,  # type: ignore[arg-type]
                    transitionType=trans,  # type: ignore[arg-type]
                    eyebrow="",
                    headline=deck.reveal_headline,
                    accentWord=deck.reveal_accent or _pick_accent_word(deck.reveal_headline),
                    subline=deck.reveal_subline,
                    noiseVariant="grid_3d",
                )
            )
        elif sc_type in ("Continuous3DUiWorld", "UiMorphStageScene", "wireframe_split_ui"):
            is_cont = sc_type == "Continuous3DUiWorld"
            is_wire = sc_type == "wireframe_split_ui"
            if not used_primary_ui_headline:
                ui_hl = deck.ui_headline
                ui_ac = deck.ui_accent or _pick_accent_word(ui_hl)
                used_primary_ui_headline = True
            else:
                ui_hl = deck.broll_2_headline or deck.contrast_headline or deck.reveal_headline
                ui_ac = _pick_accent_word(ui_hl)
            eff_type = (
                "Continuous3DUiWorld"
                if is_cont
                else ("wireframe_split_ui" if is_wire else "UiMorphStageScene")
            )
            min_ui_dur = 225 if is_cont else (120 if is_wire else 110)
            scenes.append(
                TimelineSceneSpec(
                    id=sc_id,
                    type=eff_type,
                    durationInFrames=max(min_ui_dur, min(270, dur) if is_cont else dur),
                    surfaceMode="dark",
                    layoutVariant="ui_stage",
                    textAnimation=text_anim,  # type: ignore[arg-type]
                    emphasisStyle=emphasis,  # type: ignore[arg-type]
                    transitionType=trans,  # type: ignore[arg-type]
                    backdropStyle="silky_cloth",
                    focusPullTarget="code" if is_cont else ("preview" if is_wire else "code"),
                    shortcutHud="⌘ ⏎" if is_cont else ("⌘ K" if is_wire else "⏎"),
                    headline=ui_hl,
                    accentWord=ui_ac,
                    uiWorkspaceLabel=deck.ui_workspace_label,
                    uiActionLabel=deck.ui_action_label,
                    uiChartLabel=deck.ui_chart_label,
                    uiPrompt=deck.ui_prompt,
                    uiOutputTitle=deck.ui_output_title,
                    uiOutputMode=deck.ui_output_mode,
                    uiOutputBullets=deck.ui_output_bullets,
                    uiCodeLines=deck.ui_code_lines,
                    uiStatusBadge=deck.ui_status_badge,
                    uiChartValues=[34, 52, 68, 84, 96],
                    uiScreenshotFile=brief.attachments[0] if brief.attachments else None,
                )
            )
        elif sc_type == "staccato_stutter":
            st_words = [w.strip(".,!?:;") for w in deck.montage_words if w.strip()][:3]
            if brief.language == "ru" and any(not re.search(r"[А-Яа-яЁё]", w) for w in st_words):
                st_words = [
                    w
                    for w in [deck.masked_type_word, "СКОРОСТЬ", "ТОЧНОСТЬ", "РЕЛИЗ"]
                    if w and re.search(r"[А-Яа-яЁё]", w)
                ][:3]
            if len(st_words) < 3:
                st_words = [
                    (deck.masked_type_word or "КОД"),
                    "СКОРОСТЬ",
                    "РЕЗУЛЬТАТ",
                ]
            scenes.append(
                TimelineSceneSpec(
                    id=sc_id,
                    type="staccato_stutter",
                    durationInFrames=36,
                    surfaceMode="dark",
                    layoutVariant="centered_minimal",
                    textAnimation="beat_punch",
                    emphasisStyle="clean_monochrome",
                    transitionType="hard_cut",
                    headline=" ".join(st_words[:3]),
                    accentWord=st_words[2] if len(st_words) >= 3 else st_words[-1],
                    staccatoWords=st_words[:3],
                )
            )
        elif sc_type == "subsecond_macro_montage":
            macro_clips: list[MontageClipSpec] = []
            macro_words = (
                list(deck.montage_words) + ["СКОРОСТЬ", "ТОЧНОСТЬ", "КОНТРОЛЬ", "РЕЛИЗ"]
            )[:4]
            for m_i in range(4):
                if m_i < len(all_media_items):
                    mt, mf = all_media_items[m_i]
                elif all_media_items:
                    mt, mf = all_media_items[m_i % len(all_media_items)]
                else:
                    mt, mf = m1_type, m1_file
                cap = macro_words[m_i]
                macro_clips.append(
                    MontageClipSpec(
                        mediaType=mt,  # type: ignore[arg-type]
                        mediaFile=mf,
                        caption=cap,
                        accentWord=_pick_accent_word(cap),
                        durationInFrames=22,
                    )
                )
            scenes.append(
                TimelineSceneSpec(
                    id=sc_id,
                    type="subsecond_macro_montage",
                    durationInFrames=sum(c.durationInFrames for c in macro_clips),
                    surfaceMode="media",
                    layoutVariant="full_bleed_montage",
                    textAnimation="beat_punch",
                    emphasisStyle="clean_monochrome",
                    transitionType="hard_cut",
                    headline=deck.broll_1_headline,
                    accentWord=deck.broll_1_accent or _pick_accent_word(deck.broll_1_headline),
                    mediaType=m1_type,  # type: ignore[arg-type]
                    mediaFile=m1_file,
                    montageClips=macro_clips,
                    macroHorizonMode="horizon",
                )
            )
        elif sc_type == "RapidKineticBeatsScene":
            r_total = max(72, sum(rb.durationInFrames for rb in rapid_items))
            scenes.append(
                TimelineSceneSpec(
                    id=sc_id,
                    type="RapidKineticBeatsScene",
                    durationInFrames=r_total,
                    surfaceMode=surface,  # type: ignore[arg-type]
                    layoutVariant="kinetic_grid",
                    textAnimation=text_anim,  # type: ignore[arg-type]
                    emphasisStyle=emphasis,  # type: ignore[arg-type]
                    transitionType=trans,  # type: ignore[arg-type]
                    headline=rapid_items[0].text if rapid_items else prod,
                    rapidBeats=rapid_items,
                )
            )
        elif sc_type == "ContrastSplitScene":
            scenes.append(
                TimelineSceneSpec(
                    id=sc_id,
                    type="ContrastSplitScene",
                    durationInFrames=max(76, dur),
                    surfaceMode="light",
                    layoutVariant="full_curtain",
                    textAnimation=text_anim,  # type: ignore[arg-type]
                    emphasisStyle=emphasis,  # type: ignore[arg-type]
                    transitionType="hard_cut",
                    headline=deck.contrast_headline,
                    accentWord=deck.contrast_accent or _pick_accent_word(deck.contrast_headline),
                    beforeLabel=deck.before_label,
                    beforeLines=deck.before_lines,
                    afterLabel=deck.after_label,
                    afterLines=deck.after_lines,
                )
            )
        else:  # BrandLockupScene
            scenes.append(
                TimelineSceneSpec(
                    id=sc_id,
                    type="BrandLockupScene",
                    durationInFrames=max(72, dur),
                    surfaceMode="dark",
                    layoutVariant="centered_minimal",
                    textAnimation=text_anim,  # type: ignore[arg-type]
                    emphasisStyle=emphasis,  # type: ignore[arg-type]
                    transitionType="hard_cut",
                    headline=tighten_headline(prod, 4),
                    logoFile=next((a for a in brief.attachments if "logo" in a.lower()), None),
                    ctaText=deck.cta_text,
                    ctaSubtext=deck.cta_subtext,
                    noiseVariant="fluid_mesh",
                )
            )

    fam = font_families or {}
    eff_font_pair = font_pair_id or eff_dir.font_pair
    eff_music = music_file or eff_dir.music_file
    bp_slug = str(getattr(eff_bp, "slug", "") or "")
    bp_arch = str(getattr(eff_bp, "style_archetype", "") or "")
    letterbox_mode = "cinema_punch" if bp_arch == "ultra_fast_kinetic" else "none"
    has_video_broll = any(
        sc.mediaType == "video"
        and bool(sc.mediaFile)
        and str(sc.mediaFile).lower().endswith(".mp4")
        for sc in scenes
    )
    broll_mode = "motion_video_only" if has_video_broll else "pure_3d_motion"
    spec = VideoTimelineSpec(
        jobId=job_id,
        fps=locked.fps,
        width=locked.width,
        height=locked.height,
        aspectRatio=locked.aspect_ratio,
        visualWorld=eff_dir.visual_world,
        storyArc=eff_dir.story_arc,
        pacingProfile=eff_dir.pacing_profile,
        referenceBlueprintId=bp_slug,
        playbookId=f"ref:{bp_slug}" if bp_slug else f"{eff_dir.visual_world}:{eff_dir.story_arc}",
        visualPreset=eff_dir.preset_compat,
        letterboxMode=letterbox_mode,  # type: ignore[arg-type]
        brollMode=broll_mode,  # type: ignore[arg-type]
        productName=prod,
        language=brief.language,
        fontPairId=eff_font_pair,
        displayFontFamily=fam.get("display_family", ""),
        bodyFontFamily=fam.get("body_family", ""),
        accentFontFamily=fam.get("accent_family", ""),
        monoFontFamily=fam.get("mono_family", ""),
        fontFaces=font_faces or [],
        filmGrainOpacity=0.032,
        audioMode=brief.audio_mode,
        musicFile=eff_music,
        musicVolume=0.24 if voiceover_file else 0.68,
        voiceoverFile=voiceover_file,
        scenes=scenes,
    )

    validate_no_cliches_and_word_limits(spec)
    enforce_pacing_and_polarity(spec, eff_dir)
    spec, _ = validate_and_enforce_preproduction(spec, video_only_broll=True)
    _schedule_breath_gaps_for_spec(spec, eff_bp)
    snapped = snap_timeline_to_beats(spec, beat_map, sfx_catalog)
    snapped, _ = validate_and_enforce_preproduction(snapped, video_only_broll=True)
    _schedule_breath_gaps_for_spec(snapped, eff_bp)
    slop = audit_spec_anti_slop(snapped)
    if slop:
        _log.warning("Anti-slop audit flagged issues after copywriting: %s", slop)
    return snapped


_WORLD_PALETTES: dict[str, dict[str, str]] = {
    "obsidian_cinema": {
        "bg": "#06070B",
        "primary": "#1E293B",
        "secondary": "#0F172A",
        "accent": "#3B82F6",
        "ink": "#F8FAFC",
        "light_bg": "#F4F5F7",
        "light_ink": "#0F172A",
    },
    "swiss_editorial": {
        "bg": "#F6F3EC",
        "primary": "#D97745",
        "secondary": "#EAE4D7",
        "accent": "#C85A2B",
        "ink": "#141311",
        "light_bg": "#F6F3EC",
        "light_ink": "#141311",
    },
    "kinetic_bold": {
        "bg": "#09090D",
        "primary": "#E11D48",
        "secondary": "#18181F",
        "accent": "#F43F5E",
        "ink": "#FAFAFA",
        "light_bg": "#FFFFFF",
        "light_ink": "#09090D",
    },
    "clean_studio_light": {
        "bg": "#F8FAFC",
        "primary": "#0F766E",
        "secondary": "#E2E8F0",
        "accent": "#0D9488",
        "ink": "#0F172A",
        "light_bg": "#FFFFFF",
        "light_ink": "#0F172A",
    },
    "precision_mono": {
        "bg": "#090D16",
        "primary": "#10B981",
        "secondary": "#111827",
        "accent": "#34D399",
        "ink": "#F1F5F9",
        "light_bg": "#F1F5F9",
        "light_ink": "#0F172A",
    },
}

_DANGLING_ADJECTIVE_TAIL_RX = re.compile(
    r"(?i)\b(?:рабочего|нового|быстрого|чистого|умного|современного|каждого|первого|полного|единого)$"
)
_CODE_SYNTAX_RX = re.compile(
    r"(?i)(?:^\s*(?:from\s+\w+\s+import|import\s+\w+|def\s+\w+|async\s+def|const\s+\w+|let\s+\w+|SELECT\s+)|=>|\# pytest placeholder)"
)
_BANNED_PLACEHOLDER_RX = re.compile(
    r"(?i)(?:pytest\s+placeholder|\bTODO\b|\bFIXME\b|lorem\s+ipsum)"
)


class _LlmFreeformScene(BaseModel):
    title: str
    visual_concept: str
    layout_archetype: str
    surface_mode: Literal["light", "dark", "accent", "media"] = "dark"
    beat_count: int = Field(default=6, ge=2, le=12)
    kicker: str = ""
    headline: str
    accent_word: str = ""
    subline: str = ""
    bullets: list[str] = Field(default_factory=list)
    broll_query: str = ""
    broll_mode: Literal["none", "full_bleed", "split_frame", "cinema_frame"] = "none"
    transition_in: Literal["hard_cut", "whip_cut", "clean_mask_wipe"] = "hard_cut"
    sfx_cue: Literal["none", "soft_whoosh", "clean_sub", "ui_click", "gentle_rise"] = "none"
    ui_snippet: list[str] = Field(default_factory=list)


class _LlmFreeformStoryboard(BaseModel):
    dramaturgy_thesis: str
    scenes: list[_LlmFreeformScene] = Field(min_length=5, max_length=8)


def _strip_dangling_tail(text: str, fallback: str = "") -> str:
    txt = tighten_headline(str(text or "").strip(), max_words=6)
    while txt and (
        not is_grammatically_complete_phrase(txt) or _DANGLING_ADJECTIVE_TAIL_RX.search(txt)
    ):
        parts = txt.split()
        if len(parts) <= 2:
            return tighten_headline(fallback, max_words=5) if fallback else txt
        txt = " ".join(parts[:-1]).strip(" ,.;:!?—-")
    if not txt or len(txt.split()) < 2:
        return tighten_headline(fallback, max_words=5) if fallback else txt
    return txt


def validate_freeform_copy(
    storyboard: FreeformStoryboard,
    brief: CreativeBrief,
) -> tuple[FreeformStoryboard, list[str]]:
    """Strict Copyright & Integrity Gate for freeform storyboards."""
    issues: list[str] = []
    brief_blob = f"{brief.product_name} {brief.topic_title} {brief.one_line_pitch} {' '.join(brief.user_notes)}".lower()
    explicit_fastapi = any(k in brief_blob for k in ("fastapi", "jwt", "oauth"))
    is_ru = brief.language.lower().startswith("ru")
    prod_low = (brief.product_name or brief.topic_title or "").lower()
    prod_has_ai = bool(re.search(r"\b(?:ai|ии)\b", prod_low))

    for idx, sc in enumerate(storyboard.scenes, start=1):
        # 1. Remove placeholder / FastAPI unrequested leaks
        for field_name in ("headline", "subline", "kicker"):
            val = str(getattr(sc, field_name, "") or "").strip()
            if not val:
                continue
            if _BANNED_PLACEHOLDER_RX.search(val):
                issues.append(f"Removed placeholder in {sc.id}.{field_name}")
                setattr(
                    sc,
                    field_name,
                    ""
                    if field_name != "headline"
                    else (sc.title or brief.topic_title or "Новый взгляд"),
                )
            if not explicit_fastapi and any(
                tok in val.lower() for tok in ("fastapi", "jwt", "oauth")
            ):
                issues.append(f"Removed unrequested FastAPI/JWT mention in {sc.id}.{field_name}")
                cleaned = re.sub(r"(?i)\b(?:fastapi|jwt|oauth)\b", "", val).strip(" ,.;:—-")
                setattr(sc, field_name, cleaned or sc.title or "Живой сценарий")

        # 2. Repair dangling prepositions / truncated Russian adjectives
        if sc.headline:
            orig_hl = sc.headline
            repaired_hl = _strip_dangling_tail(
                orig_hl, fallback=sc.title or brief.topic_title or "Точный результат"
            )
            if repaired_hl != orig_hl:
                issues.append(
                    f"Repaired truncated headline in scene {idx}: {orig_hl!r} -> {repaired_hl!r}"
                )
                sc.headline = repaired_hl
            if not prod_has_ai:
                for stop in AI_SLOP_STOPWORDS:
                    if stop in sc.headline.lower():
                        issues.append(f"Removed AI slop '{stop}' in scene {idx}")
                        sc.headline = (
                            re.sub(
                                re.escape(stop) + r"\w*", "", sc.headline, flags=re.IGNORECASE
                            ).strip(" ,.;:—-")
                            or "Чистая точность"
                        )

        if sc.subline:
            sc.subline = _strip_dangling_tail(sc.subline, fallback="")

        # 3. Ensure bullets never contain code syntax or placeholders
        clean_bullets: list[str] = []
        for b in sc.bullets:
            b_str = str(b or "").strip()
            if not b_str or _CODE_SYNTAX_RX.search(b_str) or _BANNED_PLACEHOLDER_RX.search(b_str):
                issues.append(f"Filtered code/placeholder bullet in scene {idx}: {b_str!r}")
                continue
            if not explicit_fastapi and any(
                tok in b_str.lower() for tok in ("fastapi", "jwt", "oauth")
            ):
                issues.append(f"Filtered unrequested backend bullet in scene {idx}")
                continue
            clean_bullets.append(_strip_dangling_tail(b_str))
        sc.bullets = clean_bullets[:4]

        # 4. Ensure ui_snippet contains zero placeholder comments or English prose filler in RU
        if sc.ui_snippet:
            clean_snip: list[str] = []
            for ln in sc.ui_snippet:
                s_ln = ln.strip()
                if not s_ln or _BANNED_PLACEHOLDER_RX.search(s_ln):
                    continue
                if is_ru and re.match(r"^(?:prompt|status|output)\s*:", s_ln, re.IGNORECASE):
                    continue
                clean_snip.append(s_ln)
            sc.ui_snippet = clean_snip[:5]

        # 5. Strip English UI badges in Russian mode
        if (
            is_ru
            and sc.kicker
            and sc.kicker.upper() in ("AUTO", "DOCS", "DATA", "WORKFLOW", "SYNC", "FLOW", "PULSE")
        ):
            sc.kicker = ""

        # Refresh accent_word if stale
        if sc.accent_word and sc.accent_word.lower() not in sc.headline.lower():
            sc.accent_word = _pick_accent_word(sc.headline)

    return storyboard, issues


class _LlmKineticDeck(BaseModel):
    dramaturgy_thesis: str
    staccato_words: list[str] = Field(min_length=4, max_length=6)
    slot_anchor: str
    slot_rolls: list[str] = Field(min_length=3, max_length=5)
    echo_lines: list[str] = Field(min_length=4, max_length=5)
    tracking_headline: str
    tracking_subline: str = ""
    kick_phrase_a: str
    kick_phrase_b: str
    wipe_phrase_a: str
    wipe_phrase_b: str
    slam_headline: str
    slam_subline: str = ""
    fly_headline: str
    inline_left: str
    inline_right: str
    inline_badge: str = ""
    inline_icon: Literal["coffee", "flame", "gauge", "layers", "terminal", "zap", "sparkles"] = (
        "sparkles"
    )
    broll_1_query: str
    broll_1_headline: str
    broll_1_subline: str = ""
    broll_2_query: str
    broll_2_headline: str
    broll_2_subline: str = ""
    broll_3_query: str
    metric_value: str = ""
    metric_suffix: str = ""
    metric_label: str = ""
    cta_text: str


def _extract_metric_triplet(
    brief: CreativeBrief, *, is_coffee: bool, domain: str
) -> tuple[str, str, str]:
    if brief.verified_metrics:
        vm = brief.verified_metrics[0]
        return (
            str(vm.value or "99").strip(),
            str(vm.suffix or "").strip(),
            tighten_headline(str(vm.label or "Подтверждённая точность"), 5),
        )
    joined_feats = " · ".join(brief.key_features or [])
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(%|°C|°|x|×|мс|ms|сек|s|мин)?", joined_feats, re.IGNORECASE)
    if m:
        val = m.group(1)
        suf = m.group(2) or ""
        lbl = tighten_headline(re.sub(r"\s+", " ", joined_feats.split("·")[0]), 5)
        return val, suf, lbl
    if is_coffee:
        return "0.2", "°C", "Точность термоконтроля воды"
    if domain == "ai_coding" or brief.subject_type == "concept_or_trend":
        return "10", "×", "Быстрее от идеи до живого релиза"
    return "99", "%", "Чистый результат без рутины"


def _default_kinetic_deck(brief: CreativeBrief) -> _LlmKineticDeck:
    domain = infer_product_domain(brief)
    prod = (brief.topic_title or brief.product_name or "Продукт").strip()
    pitch = (brief.one_line_pitch or "").strip().lower()
    is_coffee = any(
        k in f"{prod} {pitch}".lower() for k in ("кофе", "brew", "coffee", "espresso", "обжар")
    )
    m_val, m_suf, m_lbl = _extract_metric_triplet(brief, is_coffee=is_coffee, domain=domain)

    if is_coffee:
        return _LlmKineticDeck(
            dramaturgy_thesis=f"Энергичный тактильный launch {prod}: вкус, термоконтроль и утренний ритуал.",
            staccato_words=["РИТМ", "ТЕПЛО", "ЗЕРНО", prod.upper()],
            slot_anchor="Вкус",
            slot_rolls=["чище", "глубже", "точнее", "каждый день"],
            echo_lines=["ЗЕРНО", "ТЕМПЕРАТУРА", "ЭКСТРАКЦИЯ", "БАЛАНС"],
            tracking_headline=f"{prod} меняет утро",
            tracking_subline="Точность пролива до градуса",
            kick_phrase_a="Обычная суета утра",
            kick_phrase_b="Чистый ритуал без настроек",
            wipe_phrase_a="Случайный вкус чашки",
            wipe_phrase_b="Профили под любое зерно",
            slam_headline="Стабильно каждый глоток",
            slam_subline="Бесшумный утренний цикл",
            fly_headline="Раскрой аромат",
            inline_left="Идеальный",
            inline_right="каждое утро",
            inline_badge="93°C",
            inline_icon="coffee",
            broll_1_query="barista pour over coffee brewing dark",
            broll_1_headline="Точность в каждой капле",
            broll_1_subline="Профили обжарки и термоконтроль",
            broll_2_query="espresso machine extraction crema macro",
            broll_2_headline="Бесшумный утренний цикл",
            broll_2_subline="Без лишних движений и шума",
            broll_3_query="roasted coffee beans falling macro",
            metric_value=m_val,
            metric_suffix=m_suf,
            metric_label=m_lbl,
            cta_text=brief.cta_text or "Открыть предзаказ",
        )

    if domain == "ai_coding" or brief.subject_type == "concept_or_trend":
        return _LlmKineticDeck(
            dramaturgy_thesis=f"Чистая редакционная кинетика {prod}: мысль сразу становится рабочим софтом.",
            staccato_words=["МЫСЛЬ", "ДИАЛОГ", "ФОРМА", "РЕЛИЗ"],
            slot_anchor="Создавай",
            slot_rolls=["быстрее", "смелее", "чище", "без границ"],
            echo_lines=["ЗАМЫСЕЛ", "КОНТЕКСТ", "АЛГОРИТМ", "ПРОДУКТ"],
            tracking_headline=f"{prod}: новая эра софта",
            tracking_subline="От живой идеи к рабочему продукту",
            kick_phrase_a="Месяцы ручного кода",
            kick_phrase_b="Идея оживает в диалоге",
            wipe_phrase_a="Синтаксис вместо смысла",
            wipe_phrase_b="Фокус на вкусе и форме",
            slam_headline="Волна создателей повсюду",
            slam_subline="От прототипа до запуска за вечер",
            fly_headline="Мысли крупнее",
            inline_left="Твой замысел",
            inline_right="в один поток",
            inline_badge="LIVE",
            inline_icon="terminal",
            broll_1_query="developer typing laptop screen dark",
            broll_1_headline="Идея оживает за минуты",
            broll_1_subline="Диалог вместо рутинной сборки",
            broll_2_query="software designer working modern desk",
            broll_2_headline="Вкус важнее шаблонного кода",
            broll_2_subline="Человек задаёт архитектуру и ритм",
            broll_3_query="hands mechanical keyboard typing macro",
            metric_value=m_val,
            metric_suffix=m_suf,
            metric_label=m_lbl,
            cta_text=brief.cta_text or "Собирай смелее",
        )

    return _LlmKineticDeck(
        dramaturgy_thesis=f"Динамичный кинетический запуск {prod}: ясность, скорость и точный результат.",
        staccato_words=["ЯСНО", "ТОЧНО", "БЫСТРО", prod.upper()],
        slot_anchor="Работай",
        slot_rolls=["быстрее", "проще", "точнее", "без шума"],
        echo_lines=["ИДЕЯ", "ФОКУС", "СИСТЕМА", "РЕЗУЛЬТАТ"],
        tracking_headline=f"{prod} задаёт ритм",
        tracking_subline="Чёткий инструмент без лишней рутины",
        kick_phrase_a="Десятки разрозненных задач",
        kick_phrase_b="Единый управляемый поток",
        wipe_phrase_a="Потерянный фокус команды",
        wipe_phrase_b="Чистый результат сразу",
        slam_headline="Точность в каждом шаге",
        slam_subline="Продукт держит полный контекст",
        fly_headline="Перейди в поток",
        inline_left="От замысла",
        inline_right="до результата",
        inline_badge="PRO",
        inline_icon="zap",
        broll_1_query="person working laptop modern studio",
        broll_1_headline="Меньше шума, больше дела",
        broll_1_subline="Вся структура собрана воедино",
        broll_2_query="minimalist desk hands notebook sunlight",
        broll_2_headline="Время снова под контролем",
        broll_2_subline="Инструмент подстраивается под тебя",
        broll_3_query="modern clean office workspace motion",
        metric_value=m_val,
        metric_suffix=m_suf,
        metric_label=m_lbl,
        cta_text=brief.cta_text or "Попробовать сейчас",
    )


def _choose_kinetic_profile(
    brief: CreativeBrief,
    visual_world: str,
    memory_history: list[dict[str, Any]] | None,
    *,
    has_user_media: bool = False,
) -> str:
    """Chooses from 4 distinct kinetic choreographies avoiding the last 2 profiles."""
    recent_profiles = [
        str(entry.get("kinetic_profile") or "") for entry in (memory_history or [])[-2:] if entry
    ]
    last_profile = recent_profiles[-1] if recent_profiles else ""
    last_open = str((memory_history or [{}])[-1].get("opening_primitive") or "")

    has_numeric_metric = bool(brief.verified_metrics) or any(
        re.search(r"\d", f) for f in (brief.key_features or [])
    )

    if has_user_media:
        ranked = [
            "showcase_velocity_cut",
            "metric_impact_launch",
            "apple_kinetic_burp",
            "openai_editorial_kinetic",
        ]
    elif has_numeric_metric and brief.subject_type != "concept_or_trend":
        ranked = [
            "metric_impact_launch",
            "apple_kinetic_burp",
            "showcase_velocity_cut",
            "openai_editorial_kinetic",
        ]
    elif (
        visual_world in ("swiss_editorial", "clean_studio_light", "precision_mono")
        or brief.subject_type == "concept_or_trend"
    ):
        ranked = [
            "openai_editorial_kinetic",
            "metric_impact_launch",
            "showcase_velocity_cut",
            "apple_kinetic_burp",
        ]
    else:
        ranked = [
            "apple_kinetic_burp",
            "showcase_velocity_cut",
            "metric_impact_launch",
            "openai_editorial_kinetic",
        ]

    for cand in ranked:
        if cand in recent_profiles:
            continue
        if last_open == "StaccatoBeatFlash" and cand == "apple_kinetic_burp":
            continue
        return cand

    for cand in ranked:
        if cand != last_profile:
            return cand
    return ranked[0]


def _build_kinetic_scenes_from_deck(
    deck: _LlmKineticDeck,
    brief: CreativeBrief,
    *,
    profile: str,
    visual_world: str,
    palette: dict[str, str],
    user_logo_file: str = "",
    user_ui_media_file: str = "",
    user_ui_media_kind: str = "",
) -> list[FreeformScenePlan]:
    """Assembles 8 multi-beat kinetic acts (15-20 total text beats, >= 6 distinct primitives)."""
    prod = (brief.topic_title or brief.product_name or "Продукт").strip()
    dark_bg = "#06070B" if visual_world != "swiss_editorial" else "#121110"
    light_bg = palette.get("light_bg", "#F6F4EF")
    light_ink = palette.get("light_ink", "#111318")
    dark_ink = "#FAFAFA"

    if profile == "apple_kinetic_burp":
        # Style A: Apple "Don't Blink" + Lottielab "Burp" energetic cadence (7 distinct primitives, ~16 beats)
        return [
            FreeformScenePlan(
                id="act_01_staccato",
                title="Staccato-импульс",
                visual_concept="4 ultra-fast beat-locked polarity inversions",
                layout_archetype="kinetic_staccato",
                kinetic_primitive="StaccatoBeatFlash",
                kinetic_payload={"words": deck.staccato_words[:4]},
                text_beat_count=len(deck.staccato_words[:4]),
                surface_mode="dark",
                beat_count=4,
                headline=" ".join(deck.staccato_words[:4]),
                transition_in="hard_cut",
            ),
            FreeformScenePlan(
                id="act_02_slot_roll",
                title="Барабан смыслов",
                visual_concept="Anchor word paired with beat-synced vertical slot drum roll",
                layout_archetype="kinetic_slot_roll",
                kinetic_primitive="SlotMachineWordRoll",
                kinetic_payload={
                    "anchor_word": deck.slot_anchor,
                    "roll_words": deck.slot_rolls[:4],
                },
                text_beat_count=len(deck.slot_rolls[:4]),
                surface_mode="light",
                beat_count=6,
                headline=f"{deck.slot_anchor} {deck.slot_rolls[0]}",
                accent_word=deck.slot_rolls[0],
                transition_in="hard_cut",
            ),
            FreeformScenePlan(
                id="act_03_fly_through",
                title="Пролёт в кадр",
                visual_concept="Z-depth launch past camera lens opening real B-Roll",
                layout_archetype="kinetic_fly_through",
                kinetic_primitive="ZDepthFlyThrough",
                kinetic_payload={},
                text_beat_count=1,
                surface_mode="dark",
                beat_count=4,
                headline=tighten_headline(deck.fly_headline, 4),
                accent_word=_pick_accent_word(deck.fly_headline),
                transition_in="hard_cut",
            ),
            FreeformScenePlan(
                id="act_04_broll_hero",
                title="Живая демонстрация",
                visual_concept="Full-bleed sharp B-Roll with centered giant kinetic headline",
                layout_archetype="kinetic_broll_center",
                kinetic_primitive="KineticBrollOverlay",
                kinetic_payload={"layout": "giant_center"},
                text_beat_count=1,
                surface_mode="media",
                beat_count=6,
                headline=tighten_headline(deck.broll_1_headline, 5),
                accent_word=_pick_accent_word(deck.broll_1_headline),
                subline=tighten_headline(deck.broll_1_subline, 7),
                broll_query=deck.broll_1_query,
                broll_mode="full_bleed",
                transition_in="hard_cut",
            ),
            FreeformScenePlan(
                id="act_05_inline_pop",
                title="Капсула в строке",
                visual_concept="Words part on the beat revealing live mini B-Roll/icon capsule",
                layout_archetype="kinetic_inline_pop",
                kinetic_primitive="InlineObjectPop",
                kinetic_payload={
                    "left_text": deck.inline_left,
                    "right_text": deck.inline_right,
                    "object_kind": "broll",
                    "icon_name": deck.inline_icon,
                    "badge_text": deck.inline_badge,
                },
                text_beat_count=2,
                surface_mode="light",
                beat_count=6,
                headline=f"{deck.inline_left} {deck.inline_right}",
                broll_query=deck.broll_3_query,
                broll_mode="split_frame",
                transition_in="whip_cut",
            ),
            FreeformScenePlan(
                id="act_06_kick_swap",
                title="Выбивание фразы",
                visual_concept="Phrase B physically kicks Phrase A out of frame on beat",
                layout_archetype="kinetic_word_kick",
                kinetic_primitive="WordKickSwap",
                kinetic_payload={
                    "phrase_a": deck.kick_phrase_a,
                    "phrase_b": deck.kick_phrase_b,
                    "accent_word_a": _pick_accent_word(deck.kick_phrase_a),
                    "accent_word_b": _pick_accent_word(deck.kick_phrase_b),
                    "direction": "left",
                },
                text_beat_count=2,
                surface_mode="dark",
                beat_count=6,
                headline=deck.kick_phrase_b,
                accent_word=_pick_accent_word(deck.kick_phrase_b),
                transition_in="hard_cut",
            ),
            FreeformScenePlan(
                id="act_07_broll_split",
                title="Второй живой кадр",
                visual_concept="Bold architectural split bands over second unique B-Roll clip",
                layout_archetype="kinetic_broll_bands",
                kinetic_primitive="KineticBrollOverlay",
                kinetic_payload={"layout": "split_bands"},
                text_beat_count=1,
                surface_mode="media",
                beat_count=6,
                headline=tighten_headline(deck.broll_2_headline, 5),
                accent_word=_pick_accent_word(deck.broll_2_headline),
                subline=tighten_headline(deck.broll_2_subline, 7),
                broll_query=deck.broll_2_query,
                broll_mode="full_bleed",
                transition_in="clean_mask_wipe",
            ),
            FreeformScenePlan(
                id="act_08_lockup",
                title="Ударный финал",
                visual_concept="0.3s breath_gap into bold Z-depth slam brand lockup",
                layout_archetype="kinetic_lockup_slam",
                kinetic_primitive="PunchLockupFinale",
                kinetic_payload={
                    "brand_title": tighten_headline(prod, 4),
                    "cta_text": tighten_headline(deck.cta_text, 4),
                    "entry_style": "slam",
                    "bg": dark_bg,
                    "ink": dark_ink,
                },
                text_beat_count=1,
                surface_mode="dark",
                beat_count=6,
                headline=tighten_headline(prod, 4),
                subline=tighten_headline(deck.cta_text, 4),
                transition_in="hard_cut",
            ),
        ]

    # Style B: OpenAI Kinetic / Anthropic Editorial clean typography + deep transitions (8 distinct primitives, ~17 beats)
    if profile == "openai_editorial_kinetic":
        return [
            FreeformScenePlan(
                id="act_01_tracking",
                title="Чистый фокус",
                visual_concept="Wide blurred entry snapping tightly into crisp editorial typography",
                layout_archetype="kinetic_tracking_resolve",
                kinetic_primitive="TrackingSnapResolve",
                kinetic_payload={},
                text_beat_count=1,
                surface_mode="light",
                beat_count=4,
                headline=tighten_headline(deck.tracking_headline, 5),
                accent_word=_pick_accent_word(deck.tracking_headline),
                subline=tighten_headline(deck.tracking_subline, 7),
                transition_in="hard_cut",
            ),
            FreeformScenePlan(
                id="act_02_echo_stack",
                title="Каскад смыслов",
                visual_concept="4 massive stacked outline-to-fill lines stepping down every beat",
                layout_archetype="kinetic_echo_stack",
                kinetic_primitive="KineticEchoStack",
                kinetic_payload={"lines": deck.echo_lines[:4]},
                text_beat_count=len(deck.echo_lines[:4]),
                surface_mode="dark",
                beat_count=6,
                headline=deck.echo_lines[0],
                transition_in="hard_cut",
            ),
            FreeformScenePlan(
                id="act_03_wipe_invert",
                title="Смена полярности шторкой",
                visual_concept="8-frame clip-path curtain simultaneously wiping phrase and inverting polarity",
                layout_archetype="kinetic_wipe_invert",
                kinetic_primitive="MaskedWipeInvert",
                kinetic_payload={
                    "phrase_a": deck.wipe_phrase_a,
                    "phrase_b": deck.wipe_phrase_b,
                    "accent_word_a": _pick_accent_word(deck.wipe_phrase_a),
                    "accent_word_b": _pick_accent_word(deck.wipe_phrase_b),
                    "bg_a": light_bg,
                    "ink_a": light_ink,
                    "bg_b": dark_bg,
                    "ink_b": dark_ink,
                    "direction": "left",
                },
                text_beat_count=2,
                surface_mode="light",
                beat_count=6,
                headline=deck.wipe_phrase_b,
                accent_word=_pick_accent_word(deck.wipe_phrase_b),
                transition_in="hard_cut",
            ),
            FreeformScenePlan(
                id="act_04_broll_center",
                title="Живой мир",
                visual_concept="Sharp editorial B-Roll footage with bold centered kinetic overlay",
                layout_archetype="kinetic_broll_center",
                kinetic_primitive="KineticBrollOverlay",
                kinetic_payload={"layout": "giant_center"},
                text_beat_count=1,
                surface_mode="media",
                beat_count=6,
                headline=tighten_headline(deck.broll_1_headline, 5),
                accent_word=_pick_accent_word(deck.broll_1_headline),
                subline=tighten_headline(deck.broll_1_subline, 7),
                broll_query=deck.broll_1_query,
                broll_mode="full_bleed",
                transition_in="whip_cut",
            ),
            FreeformScenePlan(
                id="act_05_slam",
                title="Масштабный тезис",
                visual_concept="Heavy Z-depth slam drop with 4-frame micro camera shake",
                layout_archetype="kinetic_z_slam",
                kinetic_primitive="ZDepthSlamIn",
                kinetic_payload={},
                text_beat_count=1,
                surface_mode="accent",
                beat_count=4,
                headline=tighten_headline(deck.slam_headline, 4),
                accent_word=_pick_accent_word(deck.slam_headline),
                subline=tighten_headline(deck.slam_subline, 7),
                transition_in="hard_cut",
            ),
            FreeformScenePlan(
                id="act_06_slot_roll",
                title="Ритмичный перебор",
                visual_concept="Stationary anchor paired with 4 beat-synced vertical word rolls",
                layout_archetype="kinetic_slot_roll",
                kinetic_primitive="SlotMachineWordRoll",
                kinetic_payload={
                    "anchor_word": deck.slot_anchor,
                    "roll_words": deck.slot_rolls[:4],
                },
                text_beat_count=len(deck.slot_rolls[:4]),
                surface_mode="light",
                beat_count=6,
                headline=f"{deck.slot_anchor} {deck.slot_rolls[0]}",
                transition_in="clean_mask_wipe",
            ),
            FreeformScenePlan(
                id="act_07_inline_broll",
                title="Вставка B-Roll в строку",
                visual_concept="Editorial phrase splits apart revealing glowing inline capsule with live B-Roll",
                layout_archetype="kinetic_inline_pop",
                kinetic_primitive="InlineObjectPop",
                kinetic_payload={
                    "left_text": deck.inline_left,
                    "right_text": deck.inline_right,
                    "object_kind": "broll",
                    "icon_name": deck.inline_icon,
                    "badge_text": deck.inline_badge,
                },
                text_beat_count=2,
                surface_mode="dark",
                beat_count=6,
                headline=f"{deck.inline_left} {deck.inline_right}",
                broll_query=deck.broll_2_query,
                broll_mode="split_frame",
                transition_in="hard_cut",
            ),
            FreeformScenePlan(
                id="act_08_lockup",
                title="Редакционный финал",
                visual_concept="0.3s breath_gap followed by crisp TrackingSnapResolve brand lockup",
                layout_archetype="kinetic_lockup_tracking",
                kinetic_primitive="PunchLockupFinale",
                kinetic_payload={
                    "brand_title": tighten_headline(prod, 4),
                    "cta_text": tighten_headline(deck.cta_text, 4),
                    "entry_style": "tracking",
                    "bg": light_bg if visual_world == "swiss_editorial" else dark_bg,
                    "ink": light_ink if visual_world == "swiss_editorial" else dark_ink,
                },
                text_beat_count=1,
                surface_mode="light" if visual_world == "swiss_editorial" else "dark",
                beat_count=6,
                headline=tighten_headline(prod, 4),
                subline=tighten_headline(deck.cta_text, 4),
                transition_in="hard_cut",
            ),
        ]
    if profile == "metric_impact_launch":
        return [
            FreeformScenePlan(
                id="act_01_slam_hook",
                title="Ударный вход",
                visual_concept="Immediate Z-depth headline slam drop locking viewer focus",
                layout_archetype="kinetic_z_slam",
                kinetic_primitive="ZDepthSlamIn",
                kinetic_payload={},
                text_beat_count=1,
                surface_mode="dark",
                beat_count=4,
                headline=tighten_headline(deck.slam_headline, 5),
                accent_word=_pick_accent_word(deck.slam_headline),
                subline=tighten_headline(deck.slam_subline, 7),
                transition_in="hard_cut",
            ),
            FreeformScenePlan(
                id="act_02_metric_punch",
                title="Цифра доказательства",
                visual_concept="Animated spring metric counter proving real performance",
                layout_archetype="kinetic_metric_counter",
                kinetic_primitive="MetricCounterPunch",
                kinetic_payload={
                    "value": deck.metric_value or "99",
                    "suffix": deck.metric_suffix,
                    "label": tighten_headline(deck.metric_label, 5),
                },
                text_beat_count=2,
                surface_mode="light",
                beat_count=5,
                headline=f"{deck.metric_value}{deck.metric_suffix} {deck.metric_label}".strip(),
                subline=tighten_headline(deck.tracking_subline, 6),
                transition_in="hard_cut",
            ),
            FreeformScenePlan(
                id="act_03_broll_proof",
                title="Живой контекст",
                visual_concept="Full-bleed real B-Roll with crisp centered headline",
                layout_archetype="kinetic_broll_center",
                kinetic_primitive="KineticBrollOverlay",
                kinetic_payload={"layout": "giant_center"},
                text_beat_count=1,
                surface_mode="media",
                beat_count=6,
                headline=tighten_headline(deck.broll_1_headline, 5),
                accent_word=_pick_accent_word(deck.broll_1_headline),
                subline=tighten_headline(deck.broll_1_subline, 7),
                broll_query=deck.broll_1_query,
                broll_mode="full_bleed",
                transition_in="hard_cut",
            ),
            FreeformScenePlan(
                id="act_04_kick_swap",
                title="Смена парадигмы",
                visual_concept="Physical Phrase B collision kicking Phrase A out",
                layout_archetype="kinetic_word_kick",
                kinetic_primitive="WordKickSwap",
                kinetic_payload={
                    "phrase_a": deck.kick_phrase_a,
                    "phrase_b": deck.kick_phrase_b,
                    "accent_word_a": _pick_accent_word(deck.kick_phrase_a),
                    "accent_word_b": _pick_accent_word(deck.kick_phrase_b),
                    "direction": "up",
                },
                text_beat_count=2,
                surface_mode="accent",
                beat_count=6,
                headline=deck.kick_phrase_b,
                accent_word=_pick_accent_word(deck.kick_phrase_b),
                transition_in="hard_cut",
            ),
            FreeformScenePlan(
                id="act_05_slot_roll",
                title="Ритм преимуществ",
                visual_concept="Vertical beat-synced slot roll across 4 proof words",
                layout_archetype="kinetic_slot_roll",
                kinetic_primitive="SlotMachineWordRoll",
                kinetic_payload={
                    "anchor_word": deck.slot_anchor,
                    "roll_words": deck.slot_rolls[:4],
                },
                text_beat_count=len(deck.slot_rolls[:4]),
                surface_mode="light",
                beat_count=6,
                headline=f"{deck.slot_anchor} {deck.slot_rolls[0]}",
                transition_in="whip_cut",
            ),
            FreeformScenePlan(
                id="act_06_broll_second",
                title="Второй живой план",
                visual_concept="Split architectural bands over second unique B-Roll",
                layout_archetype="kinetic_broll_bands",
                kinetic_primitive="KineticBrollOverlay",
                kinetic_payload={"layout": "split_bands"},
                text_beat_count=1,
                surface_mode="media",
                beat_count=6,
                headline=tighten_headline(deck.broll_2_headline, 5),
                accent_word=_pick_accent_word(deck.broll_2_headline),
                subline=tighten_headline(deck.broll_2_subline, 7),
                broll_query=deck.broll_2_query,
                broll_mode="full_bleed",
                transition_in="clean_mask_wipe",
            ),
            FreeformScenePlan(
                id="act_07_inline_pop",
                title="Точная капсула",
                visual_concept="Inline live B-Roll / icon capsule reveal inside headline",
                layout_archetype="kinetic_inline_pop",
                kinetic_primitive="InlineObjectPop",
                kinetic_payload={
                    "left_text": deck.inline_left,
                    "right_text": deck.inline_right,
                    "object_kind": "broll",
                    "icon_name": deck.inline_icon,
                    "badge_text": deck.inline_badge,
                },
                text_beat_count=2,
                surface_mode="dark",
                beat_count=6,
                headline=f"{deck.inline_left} {deck.inline_right}",
                broll_query=deck.broll_3_query,
                broll_mode="split_frame",
                transition_in="hard_cut",
            ),
            FreeformScenePlan(
                id="act_08_lockup",
                title="Бренд-финал",
                visual_concept="0.3s breath_gap into crisp brand lockup",
                layout_archetype="kinetic_lockup_slam",
                kinetic_primitive="PunchLockupFinale",
                kinetic_payload={
                    "brand_title": tighten_headline(prod, 4),
                    "cta_text": tighten_headline(deck.cta_text, 4),
                    "entry_style": "slam",
                    "bg": dark_bg,
                    "ink": dark_ink,
                },
                text_beat_count=1,
                surface_mode="dark",
                beat_count=6,
                headline=tighten_headline(prod, 4),
                subline=tighten_headline(deck.cta_text, 4),
                transition_in="hard_cut",
            ),
        ]

    if profile == "showcase_velocity_cut":
        return [
            FreeformScenePlan(
                id="act_01_wipe_open",
                title="Контрастная шторка",
                visual_concept="Fast 8-frame curtain wipe inverting light to dark",
                layout_archetype="kinetic_wipe_invert",
                kinetic_primitive="MaskedWipeInvert",
                kinetic_payload={
                    "phrase_a": deck.wipe_phrase_a,
                    "phrase_b": deck.wipe_phrase_b,
                    "accent_word_a": _pick_accent_word(deck.wipe_phrase_a),
                    "accent_word_b": _pick_accent_word(deck.wipe_phrase_b),
                    "bg_a": light_bg,
                    "ink_a": light_ink,
                    "bg_b": dark_bg,
                    "ink_b": dark_ink,
                    "direction": "up",
                },
                text_beat_count=2,
                surface_mode="light",
                beat_count=6,
                headline=deck.wipe_phrase_b,
                accent_word=_pick_accent_word(deck.wipe_phrase_b),
                transition_in="hard_cut",
            ),
            FreeformScenePlan(
                id="act_02_product_frame",
                title="Демонстрация продукта",
                visual_concept="Perspective 3D device showcase with user UI media or interactive frame",
                layout_archetype="kinetic_product_tilt",
                kinetic_primitive="ProductFrameTilt",
                kinetic_payload={
                    "media_src": user_ui_media_file,
                    "media_kind": user_ui_media_kind or "image",
                    "caption_pill": tighten_headline(prod, 2),
                },
                text_beat_count=1,
                surface_mode="dark",
                beat_count=6,
                headline=tighten_headline(deck.tracking_headline, 5),
                accent_word=_pick_accent_word(deck.tracking_headline),
                subline=tighten_headline(deck.tracking_subline, 7),
                transition_in="hard_cut",
            ),
            FreeformScenePlan(
                id="act_03_staccato",
                title="Импульс ключевых слов",
                visual_concept="4 ultra-fast staccato polarity cuts",
                layout_archetype="kinetic_staccato",
                kinetic_primitive="StaccatoBeatFlash",
                kinetic_payload={"words": deck.staccato_words[:4]},
                text_beat_count=len(deck.staccato_words[:4]),
                surface_mode="dark",
                beat_count=4,
                headline=" ".join(deck.staccato_words[:4]),
                transition_in="hard_cut",
            ),
            FreeformScenePlan(
                id="act_04_broll_center",
                title="Реальный мир",
                visual_concept="Sharp B-Roll with centered kinetic display type",
                layout_archetype="kinetic_broll_center",
                kinetic_primitive="KineticBrollOverlay",
                kinetic_payload={"layout": "giant_center"},
                text_beat_count=1,
                surface_mode="media",
                beat_count=6,
                headline=tighten_headline(deck.broll_1_headline, 5),
                accent_word=_pick_accent_word(deck.broll_1_headline),
                subline=tighten_headline(deck.broll_1_subline, 7),
                broll_query=deck.broll_1_query,
                broll_mode="full_bleed",
                transition_in="whip_cut",
            ),
            FreeformScenePlan(
                id="act_05_echo_stack",
                title="Каскад приоритетов",
                visual_concept="4 stacked outline-to-solid cascade lines",
                layout_archetype="kinetic_echo_stack",
                kinetic_primitive="KineticEchoStack",
                kinetic_payload={"lines": deck.echo_lines[:4]},
                text_beat_count=len(deck.echo_lines[:4]),
                surface_mode="dark",
                beat_count=6,
                headline=deck.echo_lines[0],
                transition_in="hard_cut",
            ),
            FreeformScenePlan(
                id="act_06_inline_broll",
                title="Вставка B-Roll в строку",
                visual_concept="Inline live capsule revealing second B-Roll video",
                layout_archetype="kinetic_inline_pop",
                kinetic_primitive="InlineObjectPop",
                kinetic_payload={
                    "left_text": deck.inline_left,
                    "right_text": deck.inline_right,
                    "object_kind": "broll",
                    "icon_name": deck.inline_icon,
                    "badge_text": deck.inline_badge,
                },
                text_beat_count=2,
                surface_mode="light",
                beat_count=6,
                headline=f"{deck.inline_left} {deck.inline_right}",
                broll_query=deck.broll_2_query,
                broll_mode="split_frame",
                transition_in="clean_mask_wipe",
            ),
            FreeformScenePlan(
                id="act_07_fly_through",
                title="Ускорение к финалу",
                visual_concept="Z-depth camera launch into brand finale",
                layout_archetype="kinetic_fly_through",
                kinetic_primitive="ZDepthFlyThrough",
                kinetic_payload={},
                text_beat_count=1,
                surface_mode="accent",
                beat_count=4,
                headline=tighten_headline(deck.fly_headline, 4),
                accent_word=_pick_accent_word(deck.fly_headline),
                transition_in="hard_cut",
            ),
            FreeformScenePlan(
                id="act_08_logo_finale",
                title="Логотип-финал",
                visual_concept="0.3s breath_gap into user brand logo & CTA lockup",
                layout_archetype="kinetic_lockup_logo",
                kinetic_primitive="LogoLockupFinale",
                kinetic_payload={
                    "brand_title": tighten_headline(prod, 4),
                    "cta_text": tighten_headline(deck.cta_text, 4),
                    "logo_src": user_logo_file,
                    "entry_style": "tracking",
                    "bg": light_bg if visual_world == "swiss_editorial" else dark_bg,
                    "ink": light_ink if visual_world == "swiss_editorial" else dark_ink,
                },
                text_beat_count=1,
                surface_mode="light" if visual_world == "swiss_editorial" else "dark",
                beat_count=6,
                headline=tighten_headline(prod, 4),
                subline=tighten_headline(deck.cta_text, 4),
                transition_in="hard_cut",
            ),
        ]

    # Style B: OpenAI Kinetic / Anthropic Editorial clean typography + deep transitions (8 distinct primitives, ~17 beats)


def _hydrate_kinetic_timing_and_sfx(
    sb: FreeformStoryboard,
    *,
    fps: int = 30,
) -> FreeformStoryboard:
    """Snaps all kinetic acts to beat_frames, clamps 22-26s, and emits per-text-event sfx_events[]."""
    bpm = max(95.0, min(140.0, float(sb.bpm or 120.0)))
    beat_sec = 60.0 / bpm

    def _total_beats() -> int:
        return sum(s.beat_count for s in sb.scenes)

    # Fit total duration tightly into 22.0..26.0s (~44..52 beats depending on BPM)
    min_total_beats = max(34, int(math.ceil(22.2 / beat_sec)))
    max_total_beats = max(min_total_beats + 2, int(math.floor(25.8 / beat_sec)))

    # Cap non-B-Roll, non-finale single-beat phrases first so nothing hangs statically
    max_single_b = max(4, int(math.floor(2.85 / beat_sec)))
    for sc in sb.scenes:
        if (
            sc.text_beat_count == 1
            and sc.kinetic_primitive
            not in ("KineticBrollOverlay", "PunchLockupFinale", "LogoLockupFinale")
            and sc.beat_count > max_single_b
        ):
            sc.beat_count = max_single_b

    while _total_beats() > max_total_beats:
        changed = False
        for sc in sorted(sb.scenes, key=lambda x: x.beat_count, reverse=True):
            min_b = 4 if sc.text_beat_count >= 2 else 3
            if sc.beat_count > min_b:
                sc.beat_count -= 1
                changed = True
                break
        if not changed:
            break

    while _total_beats() < min_total_beats:
        candidates = [
            s
            for s in sb.scenes
            if s.beat_count
            < (
                9
                if (
                    s.text_beat_count >= 2
                    or s.kinetic_primitive
                    in ("KineticBrollOverlay", "PunchLockupFinale", "LogoLockupFinale")
                )
                else max_single_b
            )
        ]
        if not candidates:
            break
        target = min(candidates, key=lambda x: x.beat_count)
        target.beat_count += 1

    beat_frames = list(sb.beat_frames or [])
    if len(beat_frames) < 16:
        step = beat_sec * fps
        beat_frames = [int(round(k * step)) for k in range(140)]
        sb.beat_frames = beat_frames
    if not sb.bar_frames:
        sb.bar_frames = compute_bar_frames(beat_frames, bpm, fps=fps, total_frames=900)

    cursor_idx = 0
    for idx, sc in enumerate(sb.scenes):
        sc.start_frame = (
            0
            if idx == 0
            else (
                beat_frames[cursor_idx]
                if cursor_idx < len(beat_frames)
                else sb.scenes[idx - 1].start_frame + sb.scenes[idx - 1].duration_frames
            )
        )
        next_idx = cursor_idx + sc.beat_count
        end_f = (
            beat_frames[next_idx]
            if next_idx < len(beat_frames)
            else sc.start_frame + int(round(sc.beat_count * beat_sec * fps))
        )
        dur_f = max(24, end_f - sc.start_frame)
        sc.duration_frames = dur_f
        sc.duration_sec = round(dur_f / float(fps), 3)
        cursor_idx = next_idx

    for idx in range(len(sb.scenes) - 1):
        sc = sb.scenes[idx]
        nxt = sb.scenes[idx + 1]
        sc.duration_frames = max(24, nxt.start_frame - sc.start_frame)
        sc.duration_sec = round(sc.duration_frames / float(fps), 3)

    last = sb.scenes[-1]
    sb.total_frames = last.start_frame + last.duration_frames

    # Breath gap = 0.30s (9 frames) right inside the start of finale lockup
    gap_frames = max(8, int(round(0.30 * fps)))
    sb.breath_gap_start_frame = last.start_frame
    sb.breath_gap_end_frame = last.start_frame + gap_frames
    if last.kinetic_primitive in ("PunchLockupFinale", "LogoLockupFinale"):
        last.kinetic_payload["breath_gap_frames"] = gap_frames

    # Hydrate exact local beat_offsets + Audio-Text Event Lock sfx_events[] per act
    total_beats_count = 0
    distinct_prims: list[str] = []
    for sc in sb.scenes:
        prim = sc.kinetic_primitive
        if prim not in distinct_prims:
            distinct_prims.append(prim)
        dur = sc.duration_frames
        payload = dict(sc.kinetic_payload or {})
        events: list[dict[str, Any]] = []

        if prim in ("StaccatoBeatFlash", "SlotMachineWordRoll", "KineticEchoStack"):
            items = (
                payload.get("words")
                if prim == "StaccatoBeatFlash"
                else (
                    payload.get("roll_words")
                    if prim == "SlotMachineWordRoll"
                    else payload.get("lines")
                )
            ) or []
            n_steps = max(3, len(items))
            step_f = max(10, dur // n_steps)
            offsets = [i * step_f for i in range(n_steps)]
            payload["beat_offsets"] = offsets
            sc.text_beat_count = n_steps
            for off in offsets:
                events.append({"frame_offset": off, "sfx_type": "ui_click", "volume": 0.32})
        elif prim in ("WordKickSwap", "MaskedWipeInvert"):
            swap_f = max(16, int(dur * 0.46))
            key = "swap_frame" if prim == "WordKickSwap" else "wipe_frame"
            payload[key] = swap_f
            sc.text_beat_count = 2
            events.append({"frame_offset": 0, "sfx_type": "ui_click", "volume": 0.28})
            events.append({"frame_offset": swap_f, "sfx_type": "soft_whoosh", "volume": 0.25})
        elif prim == "InlineObjectPop":
            pop_f = max(12, int(dur * 0.38))
            payload["pop_frame"] = pop_f
            sc.text_beat_count = 2
            events.append({"frame_offset": 0, "sfx_type": "soft_whoosh", "volume": 0.24})
            events.append({"frame_offset": pop_f, "sfx_type": "ui_click", "volume": 0.35})
        elif prim in ("ZDepthSlamIn", "ZDepthFlyThrough"):
            sc.text_beat_count = 1
            events.append({"frame_offset": 0, "sfx_type": "clean_sub", "volume": 0.45})
            if prim == "ZDepthFlyThrough":
                events.append(
                    {"frame_offset": max(12, dur - 10), "sfx_type": "soft_whoosh", "volume": 0.25}
                )
        elif prim == "KineticBrollOverlay":
            sc.text_beat_count = 1
            events.append({"frame_offset": 0, "sfx_type": "soft_whoosh", "volume": 0.25})
        elif prim == "TrackingSnapResolve":
            sc.text_beat_count = 1
            events.append({"frame_offset": 2, "sfx_type": "clean_sub", "volume": 0.40})
        elif prim == "MetricCounterPunch":
            sc.text_beat_count = 2
            events.append({"frame_offset": 0, "sfx_type": "clean_sub", "volume": 0.42})
            events.append(
                {
                    "frame_offset": min(dur - 4, max(10, int(dur * 0.42))),
                    "sfx_type": "ui_click",
                    "volume": 0.34,
                }
            )
        elif prim == "ProductFrameTilt":
            sc.text_beat_count = 1
            events.append({"frame_offset": 0, "sfx_type": "soft_whoosh", "volume": 0.28})
        elif prim in ("PunchLockupFinale", "LogoLockupFinale"):
            sc.text_beat_count = 1
            events.append({"frame_offset": gap_frames, "sfx_type": "clean_sub", "volume": 0.45})

        sc.kinetic_payload = payload
        sc.sfx_events = events
        total_beats_count += sc.text_beat_count

    sb.total_text_beats = total_beats_count
    sb.distinct_primitives = distinct_prims
    return sb


def validate_kinetic_deck(deck: _LlmKineticDeck, brief: CreativeBrief) -> _LlmKineticDeck:
    """Validates and cleans all phrases in a kinetic copy deck (anti-truncation, anti-slop, zero FastAPI)."""
    fb = _default_kinetic_deck(brief)
    brief_blob = f"{brief.product_name} {brief.topic_title} {brief.one_line_pitch} {' '.join(brief.user_notes)}".lower()
    explicit_fastapi = any(k in brief_blob for k in ("fastapi", "jwt", "oauth"))

    def _clean(val: str, default: str, max_w: int = 5) -> str:
        s = str(val or "").strip()
        if not s or _BANNED_PLACEHOLDER_RX.search(s):
            return default
        if not explicit_fastapi and any(tok in s.lower() for tok in ("fastapi", "jwt", "oauth")):
            return default
        repaired = _strip_dangling_tail(s, fallback=default)
        return tighten_headline(repaired, max_words=max_w) or default

    deck.staccato_words = [
        _clean(w, fb.staccato_words[i % len(fb.staccato_words)], 2).upper()
        for i, w in enumerate(deck.staccato_words[:4])
    ]
    while len(deck.staccato_words) < 4:
        deck.staccato_words.append(fb.staccato_words[len(deck.staccato_words)])

    deck.slot_anchor = _clean(deck.slot_anchor, fb.slot_anchor, 2).split()[0]
    deck.slot_rolls = [
        _clean(w, fb.slot_rolls[i % len(fb.slot_rolls)], 2)
        for i, w in enumerate(deck.slot_rolls[:4])
    ]
    while len(deck.slot_rolls) < 4:
        deck.slot_rolls.append(fb.slot_rolls[len(deck.slot_rolls)])

    deck.echo_lines = [
        _clean(w, fb.echo_lines[i % len(fb.echo_lines)], 2).upper()
        for i, w in enumerate(deck.echo_lines[:4])
    ]
    while len(deck.echo_lines) < 4:
        deck.echo_lines.append(fb.echo_lines[len(deck.echo_lines)])

    deck.tracking_headline = _clean(deck.tracking_headline, fb.tracking_headline, 5)
    deck.tracking_subline = (
        _clean(deck.tracking_subline, fb.tracking_subline, 7) if deck.tracking_subline else ""
    )
    deck.kick_phrase_a = _clean(deck.kick_phrase_a, fb.kick_phrase_a, 5)
    deck.kick_phrase_b = _clean(deck.kick_phrase_b, fb.kick_phrase_b, 5)
    deck.wipe_phrase_a = _clean(deck.wipe_phrase_a, fb.wipe_phrase_a, 5)
    deck.wipe_phrase_b = _clean(deck.wipe_phrase_b, fb.wipe_phrase_b, 5)
    deck.slam_headline = _clean(deck.slam_headline, fb.slam_headline, 5)
    deck.slam_subline = _clean(deck.slam_subline, fb.slam_subline, 7) if deck.slam_subline else ""
    deck.fly_headline = _clean(deck.fly_headline, fb.fly_headline, 3)
    deck.inline_left = _clean(deck.inline_left, fb.inline_left, 3)
    deck.inline_right = _clean(deck.inline_right, fb.inline_right, 3)
    deck.broll_1_headline = _clean(deck.broll_1_headline, fb.broll_1_headline, 5)
    deck.broll_1_subline = (
        _clean(deck.broll_1_subline, fb.broll_1_subline, 7) if deck.broll_1_subline else ""
    )
    deck.broll_2_headline = _clean(deck.broll_2_headline, fb.broll_2_headline, 5)
    deck.broll_2_subline = (
        _clean(deck.broll_2_subline, fb.broll_2_subline, 7) if deck.broll_2_subline else ""
    )
    deck.metric_value = str(deck.metric_value or fb.metric_value or "99").strip()[:12]
    deck.metric_suffix = str(
        deck.metric_suffix if deck.metric_suffix is not None else fb.metric_suffix
    ).strip()[:6]
    deck.metric_label = _clean(deck.metric_label, fb.metric_label, 5)
    deck.cta_text = _clean(deck.cta_text, fb.cta_text, 4)
    return deck


async def plan_freeform_storyboard(
    brief: CreativeBrief,
    *,
    beat_map: BeatMapSpec,
    bar_frames: list[int],
    best_start_sec: float = 0.0,
    direction: CreativeDirection | None = None,
    reference_inspirations: list[Any] | None = None,
    memory_history: list[dict[str, Any]] | None = None,
    approved_plan: CreativePlan | None = None,
    user_logo_file: str = "",
    user_ui_media_file: str = "",
    user_ui_media_kind: str = "",
    job_id: str = "bespoke_job",
    fps: int = 30,
) -> FreeformStoryboard:
    """Stage 1 FirstPrinciplesDirector: builds 8-act / 14-22-beat kinetic launch choreography."""
    eff_dir = direction or choose_creative_direction(brief)
    world_pal = dict(_WORLD_PALETTES.get(eff_dir.visual_world, _WORLD_PALETTES["obsidian_cinema"]))
    bpm = float(beat_map.bpm or 120.0)
    beat_frames = list(beat_map.beatFrames or [])
    has_user_media = bool(user_logo_file or user_ui_media_file)
    profile = _choose_kinetic_profile(
        brief,
        eff_dir.visual_world,
        memory_history,
        has_user_media=has_user_media,
    )

    plan_hints = ""
    if approved_plan and approved_plan.scenes:
        plan_lines = [
            f"- Scene {sc.index}: {sc.headline} ({sc.subtext})"
            if sc.subtext
            else f"- Scene {sc.index}: {sc.headline}"
            for sc in approved_plan.scenes[:8]
        ]
        plan_hints = (
            "\nApproved CreativePlan beats (respect user's approved direction):\n"
            + "\n".join(plan_lines)
        )

    ref_hints = ""
    if reference_inspirations:
        ref_names = [
            f"{getattr(bp, 'slug', getattr(bp, 'name', 'ref'))} (avg {getattr(bp, 'avg_shot_sec', 2.0):.1f}s)"
            for bp in reference_inspirations[:2]
        ]
        ref_hints = f"\nReference pacing DNA: {', '.join(ref_names)}"

    metrics_hints = ""
    if brief.verified_metrics:
        vm = brief.verified_metrics[0]
        metrics_hints = f"\nVerified metric to feature: {vm.value}{vm.suffix} — {vm.label}"

    deck = _default_kinetic_deck(brief)
    if os.getenv("KNOWLY_OFFLINE") != "1" and (
        os.getenv("GEMINI_API_KEY") or os.getenv("GROQ_API_KEY")
    ):
        try:
            from app.ai_router import get_ai_router

            router = get_ai_router()
            prompt = (
                f"Create punchy kinetic launch typography copy for:\n"
                f"- Subject type: {brief.subject_type}\n"
                f"- Product/Topic: {brief.topic_title or brief.product_name}\n"
                f"- Pitch: {brief.one_line_pitch}\n"
                f"- Key features: {brief.key_features}\n"
                f"- CTA: {brief.cta_text or 'Попробовать сейчас'}\n"
                f"- Language: {brief.language}"
                f"{plan_hints}{ref_hints}{metrics_hints}\n\n"
                "STRICT RULES:\n"
                "1. `staccato_words`: 4 single-word punchy nouns/adjectives in target language (last = brand/topic).\n"
                "2. `slot_anchor`: 1 crisp verb/noun; `slot_rolls`: 4 short 1-2 word completions.\n"
                "3. `echo_lines`: 4 punchy uppercase 1-2 word progression lines.\n"
                "4. `metric_value` / `metric_suffix` / `metric_label`: 1 real numeric proof from brief/domain (e.g. `0.2`, `°C`, `Точность термоконтроля`).\n"
                "5. `broll_1_query`, `broll_2_query`, `broll_3_query`: 3 CONCRETE English stock-video queries strictly matching THIS product/domain (never generic studio/room/audio gear for non-audio products!).\n"
                "6. Every phrase MUST be grammatically complete! ZERO `# pytest placeholder`, ZERO FastAPI/JWT unless asked, ZERO AI/ИИ/нейросеть."
            )
            llm_deck = await router.chat_structured(
                _LlmKineticDeck,
                prompt=prompt,
                system_prompt=(
                    "You are an Apple 'Don't Blink' / OpenAI / Lottielab Motion Copywriter. "
                    "Return crisp, ultra-kinetic structured JSON copy in the target language."
                ),
                role="creative",
                max_tokens=1800,
            )
            deck = validate_kinetic_deck(llm_deck, brief)
        except Exception as exc:
            _log.warning("Kinetic Director LLM fallback (%s): %s", job_id, exc)
            deck = validate_kinetic_deck(deck, brief)
    else:
        deck = validate_kinetic_deck(deck, brief)

    scenes = _build_kinetic_scenes_from_deck(
        deck,
        brief,
        profile=profile,
        visual_world=eff_dir.visual_world,
        palette=world_pal,
        user_logo_file=user_logo_file,
        user_ui_media_file=user_ui_media_file,
        user_ui_media_kind=user_ui_media_kind,
    )
    sb = FreeformStoryboard(
        job_id=job_id,
        topic_summary=brief.one_line_pitch or brief.topic_title or brief.product_name,
        dramaturgy_thesis=deck.dramaturgy_thesis,
        visual_world=eff_dir.visual_world,
        story_arc=profile,
        font_pair_id=eff_dir.font_pair,
        palette=world_pal,
        bpm=bpm,
        best_start_sec=best_start_sec,
        drop_frame=int(beat_map.dropFrame or 240),
        beat_frames=beat_frames,
        bar_frames=bar_frames,
        scenes=scenes,
    )
    validated, _ = validate_freeform_copy(sb, brief)
    return _hydrate_kinetic_timing_and_sfx(validated, fps=fps)
