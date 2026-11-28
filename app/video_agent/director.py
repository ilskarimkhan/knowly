"""app/video_agent/director.py - 9-scene dynamic contrast arc & beat-synced VideoTimelineSpec."""

from __future__ import annotations

import logging
from typing import Any

from dotenv import load_dotenv

from app.video_agent.audio_engine import snap_timeline_to_beats
from app.video_agent.copywriter import LaunchCopyDeck, generate_launch_copy_deck
from app.video_agent.schemas import (
    BeatMapSpec,
    CreativeBrief,
    CreativePlan,
    FontFaceSpec,
    FontPairId,
    RapidBeatItem,
    TimelineSceneSpec,
    VideoTimelineSpec,
    audit_spec_anti_slop,
    tighten_headline,
    validate_no_cliches_and_word_limits,
)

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
    if not hit or not hit.get("mediaFile"):
        return "none", None
    used_files.add(str(hit["mediaFile"]))
    return hit.get("mediaType", "none"), hit.get("mediaFile")


async def build_timeline_spec(
    brief: CreativeBrief,
    plan: CreativePlan | None = None,
    *,
    beat_map: BeatMapSpec,
    sfx_catalog: dict[str, dict[str, Any]],
    broll_map: dict[str, dict[str, str] | None] | None = None,
    copy_deck: LaunchCopyDeck | None = None,
    font_pair_id: FontPairId = "editorial_luxury",
    font_families: dict[str, str] | None = None,
    font_faces: list[FontFaceSpec] | None = None,
    job_id: str,
    music_file: str,
    voiceover_file: str | None = None,
    fps: int = 30,
) -> VideoTimelineSpec:
    """Builds a 9-scene contrasting Launch VideoTimelineSpec snapped to musical beats."""
    _ = plan  # copy_deck drives the polished 9-scene arc cleanly
    deck = copy_deck or await generate_launch_copy_deck(brief)
    eff_broll = broll_map or {}
    width, height = (1920, 1080) if brief.aspect_ratio == "16:9" else (1080, 1920)
    prod = deck.product_name or brief.product_name or "Продукт"

    used_media: set[str] = set()
    m1_type, m1_file = _resolve_broll(eff_broll, deck.broll_1_query, used_files=used_media)
    m2_type, m2_file = _resolve_broll(eff_broll, deck.broll_2_query, used_files=used_media)

    broll_1_head = (
        deck.broll_1_headline if len(deck.broll_1_headline.split()) >= 2 else "Меньше шума"
    )
    broll_2_head = (
        deck.broll_2_headline if len(deck.broll_2_headline.split()) >= 2 else "Время для главного"
    )
    broll_2_acc = (
        deck.broll_2_accent
        if (deck.broll_2_accent and deck.broll_2_accent in broll_2_head)
        else _pick_accent_word(broll_2_head)
    )

    dur_scale = max(0.85, min(1.3, brief.duration_sec / 28.0))
    beats = deck.rapid_beats[:4]
    beat_modes = ("accent", "dark", "light", "accent")
    rapid_items = [
        RapidBeatItem(
            text=rb.text,
            accentWord=rb.accent_word or _pick_accent_word(rb.text),
            surfaceMode=beat_modes[i % len(beat_modes)],  # type: ignore[arg-type]
            durationInFrames=39,
        )
        for i, rb in enumerate(beats)
    ]
    rapid_total = max(90, sum(rb.durationInFrames for rb in rapid_items))

    scenes: list[TimelineSceneSpec] = [
        # 1. Light Editorial Hook — immediate punch frame 0
        TimelineSceneSpec(
            id="s1_hook",
            type="KineticHookScene",
            durationInFrames=max(56, int(round(2.1 * fps * dur_scale))),
            surfaceMode="light",
            transitionType="cut",
            transitionDurationInFrames=0,
            eyebrow=deck.hook_eyebrow,
            headline=deck.hook_headline,
            accentWord=deck.hook_accent_word or _pick_accent_word(deck.hook_headline),
            subline=deck.hook_subline,
        ),
        # 2. Dark Full-Bleed Real B-Roll (video or Vision-filtered editorial photography)
        TimelineSceneSpec(
            id="s2_broll_1",
            type="BrollCutawayScene",
            durationInFrames=max(64, int(round(2.4 * fps * dur_scale))),
            surfaceMode="media",
            transitionType="cut",
            transitionDurationInFrames=0,
            eyebrow="",
            headline=broll_1_head,
            accentWord=deck.broll_1_accent
            if (deck.broll_1_accent and deck.broll_1_accent in broll_1_head)
            else _pick_accent_word(broll_1_head),
            subline="",
            mediaType=m1_type,  # type: ignore[arg-type]
            mediaFile=m1_file,
            brollFile=m1_file if m1_type == "video" else None,
            brollQuery=deck.broll_1_query,
            noiseVariant="fluid_mesh",
        ),
        # 3. Video/Photo-in-Text Zoom-Cut through giant display type
        TimelineSceneSpec(
            id="s3_masked_type",
            type="MaskedTypeScene",
            durationInFrames=max(60, int(round(2.2 * fps * dur_scale))),
            surfaceMode="dark",
            transitionType="zoom_cut",
            transitionDurationInFrames=0,
            eyebrow="",
            headline=deck.masked_type_word,
            accentWord="",
            subline=deck.masked_type_subline,
            mediaType=m2_type if m2_file else m1_type,  # type: ignore[arg-type]
            mediaFile=m2_file or m1_file,
            noiseVariant="fluid_mesh",
        ),
        # 4. Volumetric Fluid Aura & 3D Perspective Grid Drop Reveal
        TimelineSceneSpec(
            id="s4_fluid_reveal",
            type="FluidAuraScene",
            durationInFrames=max(68, int(round(2.5 * fps * dur_scale))),
            surfaceMode="dark",
            transitionType="cut",
            transitionDurationInFrames=0,
            eyebrow=deck.reveal_eyebrow,
            headline=deck.reveal_headline,
            accentWord=deck.reveal_accent or prod.split()[0],
            subline=deck.reveal_subline,
            noiseVariant="grid_3d",
        ),
        # 5. Deep Obsidian 3D UI Showcase with Multi-Phase Camera Choreography
        TimelineSceneSpec(
            id="s5_ui_choreo",
            type="UiMorphStageScene",
            durationInFrames=max(132, int(round(4.6 * fps * dur_scale))),
            surfaceMode="dark",
            transitionType="wipe",
            transitionDurationInFrames=10,
            eyebrow="",
            headline=deck.ui_headline,
            accentWord=deck.ui_accent or _pick_accent_word(deck.ui_headline),
            uiWorkspaceLabel=deck.ui_workspace_label,
            uiActionLabel=deck.ui_action_label,
            uiChartLabel=deck.ui_chart_label,
            uiPrompt=deck.ui_prompt,
            uiOutputTitle=deck.ui_output_title,
            uiOutputBullets=deck.ui_output_bullets,
            uiChartValues=[34, 52, 68, 84, 96],
            uiScreenshotFile=brief.attachments[0] if brief.attachments else None,
        ),
        # 6. Rapid Beat-Locked Full-Screen Kinetic Strikes (Accent -> Dark -> Light)
        TimelineSceneSpec(
            id="s6_rapid_beats",
            type="RapidKineticBeatsScene",
            durationInFrames=rapid_total,
            surfaceMode="accent",
            transitionType="cut",
            transitionDurationInFrames=0,
            headline=rapid_items[0].text if rapid_items else prod,
            rapidBeats=rapid_items,
        ),
        # 7. Second Editorial Visual Beat (Dark/Media contrast)
        TimelineSceneSpec(
            id="s7_broll_2",
            type="BrollCutawayScene",
            durationInFrames=max(62, int(round(2.3 * fps * dur_scale))),
            surfaceMode="media",
            transitionType="wipe",
            transitionDurationInFrames=10,
            headline=broll_2_head,
            accentWord=broll_2_acc,
            mediaType=m2_type,  # type: ignore[arg-type]
            mediaFile=m2_file,
            brollFile=m2_file if m2_type == "video" else None,
            brollQuery=deck.broll_2_query,
            noiseVariant="fluid_mesh",
        ),
        # 8. Crisp Light Contrast Split
        TimelineSceneSpec(
            id="s8_contrast",
            type="ContrastSplitScene",
            durationInFrames=max(78, int(round(2.8 * fps * dur_scale))),
            surfaceMode="light",
            transitionType="cut",
            transitionDurationInFrames=0,
            headline=deck.contrast_headline,
            accentWord=deck.contrast_accent or _pick_accent_word(deck.contrast_headline),
            beforeLabel=deck.before_label,
            beforeLines=deck.before_lines,
            afterLabel=deck.after_label,
            afterLines=deck.after_lines,
        ),
        # 9. Pure Oversized Typography Finale Lockup (zero placeholder icon!)
        TimelineSceneSpec(
            id="s9_lockup",
            type="BrandLockupScene",
            durationInFrames=max(96, int(round(3.3 * fps * dur_scale))),
            surfaceMode="dark",
            transitionType="cut",
            transitionDurationInFrames=0,
            headline=tighten_headline(prod, 4),
            accentWord="",
            subline="",
            logoFile=next((a for a in brief.attachments if "logo" in a.lower()), None),
            ctaText=deck.cta_text,
            ctaSubtext=deck.cta_subtext,
            noiseVariant="fluid_mesh",
        ),
    ]

    fam = font_families or {}
    spec = VideoTimelineSpec(
        jobId=job_id,
        fps=fps,
        width=width,
        height=height,
        aspectRatio=brief.aspect_ratio,
        visualPreset=brief.visual_preset,
        productName=prod,
        language=brief.language,
        fontPairId=font_pair_id,
        displayFontFamily=fam.get("display_family", ""),
        bodyFontFamily=fam.get("body_family", ""),
        accentFontFamily=fam.get("accent_family", ""),
        monoFontFamily=fam.get("mono_family", ""),
        fontFaces=font_faces or [],
        filmGrainOpacity=0.038,
        audioMode=brief.audio_mode,
        musicFile=music_file,
        musicVolume=0.24 if voiceover_file else 0.76,
        voiceoverFile=voiceover_file,
        scenes=scenes,
    )

    validate_no_cliches_and_word_limits(spec)
    snapped = snap_timeline_to_beats(spec, beat_map, sfx_catalog)
    slop = audit_spec_anti_slop(snapped)
    if slop:
        _log.warning("Anti-slop audit flagged issues after copywriting: %s", slop)
    return snapped
