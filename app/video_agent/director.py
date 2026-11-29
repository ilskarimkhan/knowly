"""app/video_agent/director.py - CreativeMatrix-driven dynamic VideoTimelineSpec builder."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from app.video_agent.audio_engine import snap_timeline_to_beats
from app.video_agent.copywriter import LaunchCopyDeck, generate_launch_copy_deck
from app.video_agent.creative_matrix import (
    CreativeDirection,
    choose_creative_direction,
    choose_reference_blueprint,
    subdivide_long_blueprint_shots,
)
from app.video_agent.schemas import (
    BeatMapSpec,
    BreathGapSpec,
    CreativeBrief,
    CreativePlan,
    FontFaceSpec,
    FontPairId,
    MontageClipSpec,
    RapidBeatItem,
    SurfaceMode,
    TimelineSceneSpec,
    VideoTimelineSpec,
    audit_spec_anti_slop,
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
    hit = broll_map.get(query)
    if hit and hit.get("mediaFile") in used_files:
        hit = None
    if not hit:
        for val in broll_map.values():
            if val and val.get("mediaFile") not in used_files:
                hit = val
                break
    if not hit:
        for val in broll_map.values():
            if val and val.get("mediaFile"):
                hit = val
                break
    if not hit or not hit.get("mediaFile"):
        return "none", None
    used_files.add(str(hit["mediaFile"]))
    return hit.get("mediaType", "none"), hit.get("mediaFile")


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
            and sc.type not in ("UiMorphStageScene", "wireframe_split_ui", "BrandLockupScene")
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
        "centered": ("KineticHookScene", "centered_minimal"),
        "split_50_50": ("SplitEditorialScene", "split_50_50"),
        "swiss_asymmetric": ("SwissAsymmetricScene", "swiss_asymmetric"),
        "framed_cinema": ("FramedCinemaScene", "framed_cinema"),
        "ui_zoom": (
            "wireframe_split_ui" if archetype == "dark_ui_hero" else "UiMorphStageScene",
            "ui_stage",
        ),
        "giant_word_mask": ("MaskedTypeScene", "masked_word_zoom"),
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

    # Enforce Hook opening, Hero UiMorphStageScene, and BrandLockupScene finale
    merged[0]["slot"] = "hook"
    if merged[0]["type"] not in ("KineticHookScene", "SwissAsymmetricScene"):
        merged[0]["type"] = "KineticHookScene"
        merged[0]["layout"] = "centered_minimal"
    if len(merged) >= 2:
        merged[-1]["slot"] = "lockup"
        merged[-1]["type"] = "BrandLockupScene"
        merged[-1]["layout"] = "centered_minimal"
        merged[-1]["surface"] = "dark"
        merged[-1]["transition"] = "hard_cut"

    has_ui = any(s["type"] in ("UiMorphStageScene", "wireframe_split_ui") for s in merged)
    if not has_ui and len(merged) >= 4:
        mid_candidates = [k for k in range(1, len(merged) - 1)]
        best_mid = max(mid_candidates, key=lambda k: float(merged[k]["raw_dur"]))
        merged[best_mid]["slot"] = "ui_demo"
        merged[best_mid]["type"] = (
            "wireframe_split_ui" if archetype == "dark_ui_hero" else "UiMorphStageScene"
        )
        merged[best_mid]["layout"] = "ui_stage"
        merged[best_mid]["surface"] = "dark"
        merged[best_mid]["raw_dur"] = max(4.2, float(merged[best_mid]["raw_dur"]))

    # Archetype-specific cinema primitive guarantees:
    if archetype == "ultra_fast_kinetic":
        # Must include StaccatoStutterScene + SubSecondMacroMontageScene
        if not any(s["type"] == "staccato_stutter" for s in merged) and len(merged) >= 4:
            slot_s = (
                1 if merged[1]["type"] not in ("UiMorphStageScene", "wireframe_split_ui") else 2
            )
            merged[slot_s]["slot"] = "staccato"
            merged[slot_s]["type"] = "staccato_stutter"
            merged[slot_s]["layout"] = "centered_minimal"
            merged[slot_s]["surface"] = "dark"
            merged[slot_s]["transition"] = "hard_cut"
            merged[slot_s]["raw_dur"] = 1.2
        if not any(s["type"] == "subsecond_macro_montage" for s in merged) and len(merged) >= 5:
            cand_m = next(
                (
                    k
                    for k in range(1, len(merged) - 1)
                    if merged[k]["type"]
                    not in ("UiMorphStageScene", "wireframe_split_ui", "staccato_stutter")
                ),
                None,
            )
            if cand_m is not None:
                merged[cand_m]["slot"] = "macro_montage"
                merged[cand_m]["type"] = "subsecond_macro_montage"
                merged[cand_m]["layout"] = "full_bleed_montage"
                merged[cand_m]["surface"] = "media"
                merged[cand_m]["transition"] = "hard_cut"
                merged[cand_m]["raw_dur"] = 2.4
    elif archetype == "hybrid_broll":
        if not any(s["type"] == "subsecond_macro_montage" for s in merged) and len(merged) >= 4:
            cand_m = next(
                (
                    k
                    for k in range(1, len(merged) - 1)
                    if merged[k]["type"]
                    in ("RapidBrollMontageScene", "FramedCinemaScene", "SplitEditorialScene")
                ),
                1,
            )
            if (
                merged[cand_m]["type"] in ("UiMorphStageScene", "wireframe_split_ui")
                and len(merged) > 3
            ):
                cand_m = 1 if cand_m != 1 else 2
            merged[cand_m]["slot"] = "macro_montage"
            merged[cand_m]["type"] = "subsecond_macro_montage"
            merged[cand_m]["layout"] = "full_bleed_montage"
            merged[cand_m]["surface"] = "media"
            merged[cand_m]["transition"] = "hard_cut"
            merged[cand_m]["raw_dur"] = 2.6
        if not any(s["type"] == "SplitEditorialScene" for s in merged) and len(merged) >= 5:
            cand_s = next(
                (
                    k
                    for k in range(1, len(merged) - 1)
                    if merged[k]["type"]
                    not in ("UiMorphStageScene", "wireframe_split_ui", "subsecond_macro_montage")
                ),
                None,
            )
            if cand_s is not None:
                merged[cand_s]["slot"] = "split_editorial"
                merged[cand_s]["type"] = "SplitEditorialScene"
                merged[cand_s]["layout"] = "split_50_50"
    elif archetype == "dark_ui_hero":
        # Guarantee wireframe_split_ui for Hero UI showcase
        for step in merged:
            if step["type"] == "UiMorphStageScene":
                step["type"] = "wireframe_split_ui"
                break

    # Ensure at least one RapidKineticBeatsScene or ContrastSplitScene contrast punch if missing
    if len(merged) >= 6 and not any(
        s["type"] in ("RapidKineticBeatsScene", "ContrastSplitScene") for s in merged
    ):
        target_k = next(
            (
                k
                for k in range(len(merged) - 2, 0, -1)
                if merged[k]["type"]
                not in (
                    "UiMorphStageScene",
                    "wireframe_split_ui",
                    "staccato_stutter",
                    "subsecond_macro_montage",
                )
            ),
            len(merged) - 2,
        )
        merged[target_k]["slot"] = "rapid_beats"
        merged[target_k]["type"] = "RapidKineticBeatsScene"
        merged[target_k]["layout"] = "kinetic_grid"
        merged[target_k]["surface"] = "accent"

    # Replace any intermediate centered KineticHookScene clones with varied non-centered scenes
    alt_mid_types = [
        ("SwissAsymmetricScene", "swiss_asymmetric"),
        ("SplitEditorialScene", "split_50_50"),
        ("ContrastSplitScene", "full_curtain"),
        ("FluidAuraScene", "swiss_asymmetric"),
    ]
    alt_idx = 0
    for k in range(1, max(1, len(merged) - 1)):
        if merged[k]["type"] == "KineticHookScene":
            t_name, l_name = alt_mid_types[alt_idx % len(alt_mid_types)]
            alt_idx += 1
            merged[k]["type"] = t_name
            merged[k]["layout"] = l_name

    # Prevent duplicate MaskedTypeScene
    seen_masked = False
    for step in merged:
        if step["type"] == "MaskedTypeScene":
            if seen_masked:
                step["type"] = "FramedCinemaScene"
                step["layout"] = "framed_cinema"
            else:
                seen_masked = True

    # Deduplicate UI stages so dark_ui_hero keeps 1 WireframeSplit + at most 1 UiMorphStage
    ui_count = 0
    non_ui_fallbacks = [
        ("ContrastSplitScene", "full_curtain", "dark"),
        ("FramedCinemaScene", "framed_cinema", "light"),
        ("SplitEditorialScene", "split_50_50", "light"),
        ("SwissAsymmetricScene", "swiss_asymmetric", "light"),
    ]
    non_ui_idx = 0
    for step in merged:
        if step["type"] in ("wireframe_split_ui", "UiMorphStageScene"):
            ui_count += 1
            if archetype == "dark_ui_hero":
                if ui_count == 1:
                    step["type"] = "wireframe_split_ui"
                    step["layout"] = "ui_stage"
                    step["surface"] = "dark"
                elif ui_count == 2:
                    step["type"] = "UiMorphStageScene"
                    step["layout"] = "ui_stage"
                    step["surface"] = "dark"
                else:
                    t_name, l_name, s_mode = non_ui_fallbacks[non_ui_idx % len(non_ui_fallbacks)]
                    non_ui_idx += 1
                    step["type"] = t_name
                    step["layout"] = l_name
                    step["surface"] = s_mode
            else:
                if ui_count == 1:
                    step["type"] = "UiMorphStageScene"
                    step["layout"] = "ui_stage"
                    step["surface"] = "dark"
                else:
                    t_name, l_name, s_mode = non_ui_fallbacks[non_ui_idx % len(non_ui_fallbacks)]
                    non_ui_idx += 1
                    step["type"] = t_name
                    step["layout"] = l_name
                    step["surface"] = s_mode

    total_raw = sum(max(0.8, float(s["raw_dur"])) for s in merged) or 1.0
    for step in merged:
        step["weight"] = round(max(0.06, float(step["raw_dur"]) / total_raw), 4)
    return merged


def _schedule_breath_gaps_for_spec(spec: VideoTimelineSpec, blueprint: Any | None) -> None:
    """Places 0.25-0.35s -28dB breath gaps before the hero UI reveal or blueprint silence_drop."""
    if blueprint is None and not getattr(spec, "referenceBlueprintId", ""):
        return
    starts = _scene_starts_for_spec(spec)
    gaps: list[BreathGapSpec] = []
    gap_frames = max(7, min(11, int(round(0.30 * spec.fps))))  # 0.30s = 9fr at 30fps

    # Anchor before Hero UI / Wireframe UI reveal (or finale Lockup for ultra-fast without UI)
    for idx, sc in enumerate(spec.scenes):
        if sc.type in ("UiMorphStageScene", "wireframe_split_ui") and starts[idx] >= 24:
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
        steps = list(eff_dir.arc_meta.get("steps") or [])
    scenes: list[TimelineSceneSpec] = []
    split_counter = 0
    used_primary_ui_headline = False

    for idx, step in enumerate(steps):
        sc_type = str(step["type"])
        layout = str(step["layout"])
        surface = str(step["surface"])
        text_anim = str(step["text_anim"])
        emphasis = str(step["emphasis"])
        trans = str(step["transition"])
        weight = float(step["weight"])
        dur = max(26, int(round(total_frames_target * weight)))
        slot = str(step.get("slot") or f"s{idx + 1}")
        sc_id = f"s{idx + 1}_{slot}"

        if sc_type == "KineticHookScene":
            scenes.append(
                TimelineSceneSpec(
                    id=sc_id,
                    type="KineticHookScene",
                    durationInFrames=dur,
                    surfaceMode=surface,  # type: ignore[arg-type]
                    layoutVariant=layout,  # type: ignore[arg-type]
                    textAnimation=text_anim,  # type: ignore[arg-type]
                    emphasisStyle=emphasis,  # type: ignore[arg-type]
                    transitionType=trans,  # type: ignore[arg-type]
                    eyebrow=deck.hook_eyebrow,
                    headline=deck.hook_headline,
                    accentWord=deck.hook_accent_word or _pick_accent_word(deck.hook_headline),
                    subline=deck.hook_subline,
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
        elif sc_type in ("UiMorphStageScene", "wireframe_split_ui"):
            is_wire = sc_type == "wireframe_split_ui"
            if not used_primary_ui_headline:
                ui_hl = deck.ui_headline
                ui_ac = deck.ui_accent or _pick_accent_word(ui_hl)
                used_primary_ui_headline = True
            else:
                ui_hl = deck.broll_2_headline or deck.contrast_headline or deck.reveal_headline
                ui_ac = _pick_accent_word(ui_hl)
            scenes.append(
                TimelineSceneSpec(
                    id=sc_id,
                    type="wireframe_split_ui" if is_wire else "UiMorphStageScene",
                    durationInFrames=max(120 if is_wire else 110, dur),
                    surfaceMode="dark",
                    layoutVariant="ui_stage",
                    textAnimation=text_anim,  # type: ignore[arg-type]
                    emphasisStyle=emphasis,  # type: ignore[arg-type]
                    transitionType=trans,  # type: ignore[arg-type]
                    backdropStyle="silky_cloth",
                    focusPullTarget="preview" if is_wire else "code",
                    shortcutHud="⌘ K" if is_wire else "⏎",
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
        musicVolume=0.24 if voiceover_file else 0.76,
        voiceoverFile=voiceover_file,
        scenes=scenes,
    )

    validate_no_cliches_and_word_limits(spec)
    enforce_pacing_and_polarity(spec, eff_dir)
    _schedule_breath_gaps_for_spec(spec, eff_bp)
    snapped = snap_timeline_to_beats(spec, beat_map, sfx_catalog)
    _schedule_breath_gaps_for_spec(snapped, eff_bp)
    slop = audit_spec_anti_slop(snapped)
    if slop:
        _log.warning("Anti-slop audit flagged issues after copywriting: %s", slop)
    return snapped
