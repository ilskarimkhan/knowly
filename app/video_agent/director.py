"""app/video_agent/director.py - CreativeMatrix-driven dynamic VideoTimelineSpec builder."""

from __future__ import annotations

import logging
from typing import Any

from dotenv import load_dotenv

from app.video_agent.audio_engine import snap_timeline_to_beats
from app.video_agent.copywriter import LaunchCopyDeck, generate_launch_copy_deck
from app.video_agent.creative_matrix import (
    CreativeDirection,
    choose_creative_direction,
)
from app.video_agent.schemas import (
    BeatMapSpec,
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
            sc.type in ("BrollCutawayScene", "RapidBrollMontageScene")
            and sc.mediaType != "none"
            and sc.mediaFile
        ):
            sc.surfaceMode = "media"
        elif (
            prev_mode is not None
            and sc.surfaceMode == prev_mode
            and sc.surfaceMode != "media"
            and sc.type not in ("UiMorphStageScene", "BrandLockupScene")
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


async def build_timeline_spec(
    brief: CreativeBrief,
    plan: CreativePlan | None = None,
    *,
    beat_map: BeatMapSpec,
    sfx_catalog: dict[str, dict[str, Any]],
    broll_map: dict[str, dict[str, str] | None] | None = None,
    copy_deck: LaunchCopyDeck | None = None,
    direction: CreativeDirection | None = None,
    font_pair_id: FontPairId | None = None,
    font_families: dict[str, str] | None = None,
    font_faces: list[FontFaceSpec] | None = None,
    job_id: str,
    music_file: str | None = None,
    voiceover_file: str | None = None,
    fps: int = 30,
) -> VideoTimelineSpec:
    """Builds a unique, non-cloned VideoTimelineSpec driven by CreativeDirection & copy_deck."""
    _ = plan
    deck = copy_deck or await generate_launch_copy_deck(brief)
    eff_dir = direction or choose_creative_direction(brief)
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

    steps = list(eff_dir.arc_meta.get("steps") or [])
    scenes: list[TimelineSceneSpec] = []
    split_counter = 0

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
        elif sc_type == "UiMorphStageScene":
            scenes.append(
                TimelineSceneSpec(
                    id=sc_id,
                    type="UiMorphStageScene",
                    durationInFrames=max(110, dur),
                    surfaceMode="dark",
                    layoutVariant="ui_stage",
                    textAnimation=text_anim,  # type: ignore[arg-type]
                    emphasisStyle=emphasis,  # type: ignore[arg-type]
                    transitionType=trans,  # type: ignore[arg-type]
                    headline=deck.ui_headline,
                    accentWord=deck.ui_accent or _pick_accent_word(deck.ui_headline),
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
    spec = VideoTimelineSpec(
        jobId=job_id,
        fps=locked.fps,
        width=locked.width,
        height=locked.height,
        aspectRatio=locked.aspect_ratio,
        visualWorld=eff_dir.visual_world,
        storyArc=eff_dir.story_arc,
        pacingProfile=eff_dir.pacing_profile,
        playbookId=f"{eff_dir.visual_world}:{eff_dir.story_arc}",
        visualPreset=eff_dir.preset_compat,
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
    snapped = snap_timeline_to_beats(spec, beat_map, sfx_catalog)
    slop = audit_spec_anti_slop(snapped)
    if slop:
        _log.warning("Anti-slop audit flagged issues after copywriting: %s", slop)
    return snapped
