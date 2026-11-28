"""app/video_agent/director.py - Playbook-driven 9-scene contrast arc, PacingEnforcer & beat sync."""

from __future__ import annotations

import json
import logging
from pathlib import Path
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
_PLAYBOOK_PATH = Path(__file__).resolve().with_name("director_playbook.json")


def load_director_playbooks() -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(_PLAYBOOK_PATH.read_text(encoding="utf-8"))
        return dict(data.get("playbooks") or {})
    except Exception:
        return {}


def select_playbook_for_brief(brief: CreativeBrief) -> dict[str, Any]:
    playbooks = load_director_playbooks()
    preset = brief.visual_preset
    if preset == "anthropic_editorial":
        return playbooks.get("anthropic_editorial_launch") or {
            "id": "anthropic_editorial_launch",
            "polarity_arc": [
                "light",
                "media",
                "dark",
                "light",
                "dark",
                "accent",
                "media",
                "light",
                "dark",
            ],
        }
    if preset == "linear_monochrome":
        return playbooks.get("linear_release") or {
            "id": "linear_release",
            "polarity_arc": [
                "dark",
                "media",
                "light",
                "dark",
                "dark",
                "accent",
                "media",
                "light",
                "dark",
            ],
        }
    return playbooks.get("apple_dont_blink") or {
        "id": "apple_dont_blink",
        "polarity_arc": [
            "light",
            "media",
            "dark",
            "dark",
            "dark",
            "accent",
            "media",
            "light",
            "dark",
        ],
    }


def enforce_pacing_and_polarity(
    spec: VideoTimelineSpec,
    playbook: dict[str, Any] | None = None,
) -> VideoTimelineSpec:
    """PacingEnforcer: guarantees polarity alternation, snappy hook timing, and lively cameraBoost."""
    pb = playbook or {}
    arc: list[str] = list(pb.get("polarity_arc") or [])
    hook_max_frames = int(round(float(pb.get("hook_max_sec") or 2.3) * spec.fps))

    prev_mode: SurfaceMode | None = None
    for idx, sc in enumerate(spec.scenes):
        if (
            idx == 0
            and sc.type == "KineticHookScene"
            and sc.durationInFrames > max(54, hook_max_frames)
        ):
            sc.durationInFrames = max(56, hook_max_frames)

        desired = arc[idx] if idx < len(arc) else sc.surfaceMode
        if sc.type == "BrollCutawayScene" and sc.mediaType != "none" and sc.mediaFile:
            sc.surfaceMode = "media"
        elif desired in ("light", "dark", "accent", "media"):
            sc.surfaceMode = desired  # type: ignore[assignment]

        # Break unintentional same-polarity stretches on adjacent non-media scenes
        if (
            prev_mode is not None
            and sc.surfaceMode == prev_mode
            and sc.surfaceMode != "media"
            and sc.type not in ("UiMorphStageScene", "BrandLockupScene")
        ):
            sc.surfaceMode = "light" if prev_mode == "dark" else "dark"

        if sc.transitionType in ("cut", "hard_cut", "zoom_cut") or idx == len(spec.scenes) - 1:
            sc.transitionDurationInFrames = 0
        elif (
            sc.transitionType in ("whip_pan", "zoom_blur", "wipe")
            and sc.transitionDurationInFrames <= 0
        ):
            sc.transitionDurationInFrames = 10

        if sc.cameraBoost < 1.0:
            sc.cameraBoost = 1.0
        prev_mode = sc.surfaceMode
    return spec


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
    _ = plan
    deck = copy_deck or await generate_launch_copy_deck(brief)
    eff_broll = broll_map or {}

    locked = locked_spec_for_aspect(brief.aspect_ratio, fps=fps, reason="director_lock")
    playbook = select_playbook_for_brief(brief)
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
        # 1. Light Editorial Hook - immediate punch frame 0
        TimelineSceneSpec(
            id="s1_hook",
            type="KineticHookScene",
            durationInFrames=max(56, int(round(2.1 * fps * dur_scale))),
            surfaceMode="light",
            transitionType="whip_pan",
            transitionDurationInFrames=10,
            eyebrow=deck.hook_eyebrow,
            headline=deck.hook_headline,
            accentWord=deck.hook_accent_word or _pick_accent_word(deck.hook_headline),
            subline=deck.hook_subline,
        ),
        # 2. Full-Bleed Real B-Roll (Pixabay / Wikimedia / Playwright)
        TimelineSceneSpec(
            id="s2_broll_1",
            type="BrollCutawayScene",
            durationInFrames=max(64, int(round(2.4 * fps * dur_scale))),
            surfaceMode="media",
            transitionType="zoom_blur",
            transitionDurationInFrames=10,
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
        # 3. Match-Cut Video/Photo-in-Text Zoom-Cut through giant display type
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
        # 4. Liquid Mesh Shader & 3D Grid Reveal
        TimelineSceneSpec(
            id="s4_fluid_reveal",
            type="FluidAuraScene",
            durationInFrames=max(68, int(round(2.5 * fps * dur_scale))),
            surfaceMode="dark",
            transitionType="hard_cut",
            transitionDurationInFrames=0,
            eyebrow=deck.reveal_eyebrow,
            headline=deck.reveal_headline,
            accentWord=deck.reveal_accent or prod.split()[0],
            subline=deck.reveal_subline,
            noiseVariant="fluid_mesh",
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
            uiOutputMode=deck.ui_output_mode,
            uiOutputBullets=deck.ui_output_bullets,
            uiCodeLines=deck.ui_code_lines,
            uiStatusBadge=deck.ui_status_badge,
            uiChartValues=[34, 52, 68, 84, 96],
            uiScreenshotFile=brief.attachments[0] if brief.attachments else None,
        ),
        # 6. Rapid Beat-Locked Full-Screen Kinetic Strikes (Accent -> Dark -> Light)
        TimelineSceneSpec(
            id="s6_rapid_beats",
            type="RapidKineticBeatsScene",
            durationInFrames=rapid_total,
            surfaceMode="accent",
            transitionType="hard_cut",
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
            transitionType="hard_cut",
            transitionDurationInFrames=0,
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
            transitionType="hard_cut",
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
            transitionType="hard_cut",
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
        fps=locked.fps,
        width=locked.width,
        height=locked.height,
        aspectRatio=locked.aspect_ratio,
        playbookId=str(playbook.get("id") or "apple_dont_blink"),
        visualPreset=brief.visual_preset,
        productName=prod,
        language=brief.language,
        fontPairId=font_pair_id,
        displayFontFamily=fam.get("display_family", ""),
        bodyFontFamily=fam.get("body_family", ""),
        accentFontFamily=fam.get("accent_family", ""),
        monoFontFamily=fam.get("mono_family", ""),
        fontFaces=font_faces or [],
        filmGrainOpacity=0.036,
        audioMode=brief.audio_mode,
        musicFile=music_file,
        musicVolume=0.24 if voiceover_file else 0.76,
        voiceoverFile=voiceover_file,
        scenes=scenes,
    )

    validate_no_cliches_and_word_limits(spec)
    enforce_pacing_and_polarity(spec, playbook)
    snapped = snap_timeline_to_beats(spec, beat_map, sfx_catalog)
    slop = audit_spec_anti_slop(snapped)
    if slop:
        _log.warning("Anti-slop audit flagged issues after copywriting: %s", slop)
    return snapped
