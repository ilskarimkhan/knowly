"""app/video_agent/creative_matrix.py - Adaptive Visual Worlds, Story Arcs, Pacing Profiles & Anti-Repeat Memory."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.video_agent.schemas import (
    CreativeBrief,
    FontPairId,
    PacingProfileId,
    StoryArcId,
    VisualPresetId,
    VisualWorldId,
)

DEFAULT_MEMORY_PATH = Path(__file__).resolve().with_name("generation_memory.json")

VISUAL_WORLDS: dict[VisualWorldId, dict[str, Any]] = {
    "obsidian_cinema": {
        "id": "obsidian_cinema",
        "label": "Obsidian Cinema (Apple Pro Dark + Sapphire)",
        "preset_compat": "apple_obsidian",
        "font_pair": "apple_precision",
        "preferred_vibe": "minimal_tech",
        "bg": "#050507",
        "surface": "#111114",
        "text": "#FAFAFA",
        "accent": "#3B82F6",
        "light_bg": "#F4F5F7",
        "tracking": "-0.04em",
        "default_surface": "dark",
        "mood_prompt": "deep obsidian dark studio moody high-contrast rim light crisp shadows",
    },
    "swiss_editorial": {
        "id": "swiss_editorial",
        "label": "Swiss Editorial (Warm Paper + Terracotta Ink)",
        "preset_compat": "anthropic_editorial",
        "font_pair": "editorial_luxury",
        "preferred_vibe": "editorial_warm",
        "bg": "#F6F4EF",
        "surface": "#EFECE4",
        "text": "#121212",
        "accent": "#C85A2B",
        "light_bg": "#F6F4EF",
        "tracking": "-0.03em",
        "default_surface": "light",
        "mood_prompt": "warm architectural daylight crisp natural editorial photography",
    },
    "kinetic_bold": {
        "id": "kinetic_bold",
        "label": "Kinetic Bold (Ultra Contrast Don't Blink)",
        "preset_compat": "apple_obsidian",
        "font_pair": "bold_launch",
        "preferred_vibe": "energetic_bold",
        "bg": "#09090B",
        "surface": "#18181B",
        "text": "#FFFFFF",
        "accent": "#E11D48",
        "light_bg": "#FFFFFF",
        "tracking": "-0.04em",
        "default_surface": "dark",
        "mood_prompt": "high contrast dramatic dark crimson specular motion photography",
    },
    "clean_studio_light": {
        "id": "clean_studio_light",
        "label": "Clean Studio Light (Stripe / Google Crisp White)",
        "preset_compat": "google_clean",
        "font_pair": "studio_clean",
        "preferred_vibe": "minimal_tech",
        "bg": "#FFFFFF",
        "surface": "#F1F5F9",
        "text": "#0F172A",
        "accent": "#0F766E",
        "light_bg": "#FFFFFF",
        "tracking": "-0.03em",
        "default_surface": "light",
        "mood_prompt": "clean bright minimalist glass studio sharp natural light",
    },
    "precision_mono": {
        "id": "precision_mono",
        "label": "Precision Mono (Linear / Vercel Slate + Emerald)",
        "preset_compat": "linear_monochrome",
        "font_pair": "dev_minimal",
        "preferred_vibe": "cinematic",
        "bg": "#0A0E17",
        "surface": "#111827",
        "text": "#F8FAFC",
        "accent": "#10B981",
        "light_bg": "#F1F5F9",
        "tracking": "-0.035em",
        "default_surface": "dark",
        "mood_prompt": "cool slate night tech laboratory emerald specular highlights sharp focus",
    },
}

STORY_ARCS: dict[StoryArcId, dict[str, Any]] = {
    "manifesto_fast": {
        "id": "manifesto_fast",
        "label": "Manifesto Fast (Ударный тизер + 3-клип монтаж + UI)",
        "steps": [
            {
                "slot": "hook",
                "type": "KineticHookScene",
                "layout": "centered_minimal",
                "surface": "light",
                "text_anim": "tracking_resolve",
                "emphasis": "weight_contrast",
                "transition": "hard_cut",
                "weight": 0.09,
            },
            {
                "slot": "montage",
                "type": "RapidBrollMontageScene",
                "layout": "full_bleed_montage",
                "surface": "media",
                "text_anim": "beat_punch",
                "emphasis": "clean_monochrome",
                "transition": "whip_pan",
                "weight": 0.14,
            },
            {
                "slot": "thesis_1",
                "type": "SwissAsymmetricScene",
                "layout": "swiss_asymmetric",
                "surface": "dark",
                "text_anim": "opposing_split",
                "emphasis": "accent_color",
                "transition": "hard_cut",
                "weight": 0.10,
            },
            {
                "slot": "word_zoom",
                "type": "MaskedTypeScene",
                "layout": "masked_word_zoom",
                "surface": "dark",
                "text_anim": "beat_punch",
                "emphasis": "clean_monochrome",
                "transition": "hard_cut",
                "weight": 0.09,
            },
            {
                "slot": "ui_demo",
                "type": "UiMorphStageScene",
                "layout": "ui_stage",
                "surface": "dark",
                "text_anim": "masked_rise",
                "emphasis": "weight_contrast",
                "transition": "shutter_wipe",
                "weight": 0.22,
            },
            {
                "slot": "rapid_beats",
                "type": "RapidKineticBeatsScene",
                "layout": "kinetic_grid",
                "surface": "accent",
                "text_anim": "beat_punch",
                "emphasis": "editorial_italic",
                "transition": "hard_cut",
                "weight": 0.15,
            },
            {
                "slot": "split_proof",
                "type": "SplitEditorialScene",
                "layout": "split_50_50",
                "surface": "light",
                "text_anim": "word_spotlight",
                "emphasis": "accent_color",
                "transition": "hard_cut",
                "weight": 0.10,
            },
            {
                "slot": "lockup",
                "type": "BrandLockupScene",
                "layout": "centered_minimal",
                "surface": "dark",
                "text_anim": "masked_rise",
                "emphasis": "clean_monochrome",
                "transition": "hard_cut",
                "weight": 0.11,
            },
        ],
    },
    "tension_to_clarity": {
        "id": "tension_to_clarity",
        "label": "Tension to Clarity (Контраст хаоса → Вдох → GiantWordZoom → UI → Финал)",
        "steps": [
            {
                "slot": "hook",
                "type": "KineticHookScene",
                "layout": "centered_minimal",
                "surface": "dark",
                "text_anim": "beat_punch",
                "emphasis": "accent_color",
                "transition": "shutter_wipe",
                "weight": 0.09,
            },
            {
                "slot": "contrast_curtain",
                "type": "ContrastSplitScene",
                "layout": "full_curtain",
                "surface": "light",
                "text_anim": "opposing_split",
                "emphasis": "weight_contrast",
                "transition": "hard_cut",
                "weight": 0.14,
            },
            {
                "slot": "breath_aura",
                "type": "FluidAuraScene",
                "layout": "swiss_asymmetric",
                "surface": "dark",
                "text_anim": "word_spotlight",
                "emphasis": "clean_monochrome",
                "transition": "hard_cut",
                "weight": 0.08,
            },
            {
                "slot": "word_zoom",
                "type": "MaskedTypeScene",
                "layout": "masked_word_zoom",
                "surface": "dark",
                "text_anim": "beat_punch",
                "emphasis": "clean_monochrome",
                "transition": "hard_cut",
                "weight": 0.10,
            },
            {
                "slot": "ui_demo",
                "type": "UiMorphStageScene",
                "layout": "ui_stage",
                "surface": "dark",
                "text_anim": "masked_rise",
                "emphasis": "accent_color",
                "transition": "whip_pan",
                "weight": 0.23,
            },
            {
                "slot": "framed_feature",
                "type": "FramedCinemaScene",
                "layout": "framed_cinema",
                "surface": "light",
                "text_anim": "tracking_resolve",
                "emphasis": "editorial_italic",
                "transition": "hard_cut",
                "weight": 0.12,
            },
            {
                "slot": "rapid_beats",
                "type": "RapidKineticBeatsScene",
                "layout": "kinetic_grid",
                "surface": "accent",
                "text_anim": "beat_punch",
                "emphasis": "weight_contrast",
                "transition": "hard_cut",
                "weight": 0.12,
            },
            {
                "slot": "lockup",
                "type": "BrandLockupScene",
                "layout": "centered_minimal",
                "surface": "dark",
                "text_anim": "masked_rise",
                "emphasis": "clean_monochrome",
                "transition": "hard_cut",
                "weight": 0.12,
            },
        ],
    },
    "editorial_showcase": {
        "id": "editorial_showcase",
        "label": "Editorial Showcase (50/50 Журнал → Кинорамка → Асимметрия → UI)",
        "steps": [
            {
                "slot": "hook_asym",
                "type": "SwissAsymmetricScene",
                "layout": "swiss_asymmetric",
                "surface": "light",
                "text_anim": "vertical_stack",
                "emphasis": "editorial_italic",
                "transition": "shutter_wipe",
                "weight": 0.11,
            },
            {
                "slot": "split_1",
                "type": "SplitEditorialScene",
                "layout": "split_50_50",
                "surface": "dark",
                "text_anim": "masked_rise",
                "emphasis": "weight_contrast",
                "transition": "hard_cut",
                "weight": 0.12,
            },
            {
                "slot": "framed_1",
                "type": "FramedCinemaScene",
                "layout": "framed_cinema",
                "surface": "light",
                "text_anim": "tracking_resolve",
                "emphasis": "accent_color",
                "transition": "whip_pan",
                "weight": 0.11,
            },
            {
                "slot": "word_zoom",
                "type": "MaskedTypeScene",
                "layout": "masked_word_zoom",
                "surface": "dark",
                "text_anim": "beat_punch",
                "emphasis": "clean_monochrome",
                "transition": "hard_cut",
                "weight": 0.09,
            },
            {
                "slot": "ui_demo",
                "type": "UiMorphStageScene",
                "layout": "ui_stage",
                "surface": "dark",
                "text_anim": "masked_rise",
                "emphasis": "accent_color",
                "transition": "shutter_wipe",
                "weight": 0.23,
            },
            {
                "slot": "rapid_beats",
                "type": "RapidKineticBeatsScene",
                "layout": "kinetic_grid",
                "surface": "accent",
                "text_anim": "word_spotlight",
                "emphasis": "weight_contrast",
                "transition": "hard_cut",
                "weight": 0.12,
            },
            {
                "slot": "contrast_curtain",
                "type": "ContrastSplitScene",
                "layout": "full_curtain",
                "surface": "light",
                "text_anim": "opposing_split",
                "emphasis": "editorial_italic",
                "transition": "hard_cut",
                "weight": 0.11,
            },
            {
                "slot": "lockup",
                "type": "BrandLockupScene",
                "layout": "centered_minimal",
                "surface": "dark",
                "text_anim": "masked_rise",
                "emphasis": "clean_monochrome",
                "transition": "hard_cut",
                "weight": 0.11,
            },
        ],
    },
    "high_energy_reel": {
        "id": "high_energy_reel",
        "label": "High-Energy Reel (Динамичный монтаж 0.8–1.5с + Whip-Pan + UI)",
        "steps": [
            {
                "slot": "hook",
                "type": "KineticHookScene",
                "layout": "centered_minimal",
                "surface": "accent",
                "text_anim": "beat_punch",
                "emphasis": "weight_contrast",
                "transition": "whip_pan",
                "weight": 0.09,
            },
            {
                "slot": "montage",
                "type": "RapidBrollMontageScene",
                "layout": "full_bleed_montage",
                "surface": "media",
                "text_anim": "beat_punch",
                "emphasis": "clean_monochrome",
                "transition": "hard_cut",
                "weight": 0.16,
            },
            {
                "slot": "word_zoom",
                "type": "MaskedTypeScene",
                "layout": "masked_word_zoom",
                "surface": "dark",
                "text_anim": "beat_punch",
                "emphasis": "clean_monochrome",
                "transition": "hard_cut",
                "weight": 0.10,
            },
            {
                "slot": "ui_demo",
                "type": "UiMorphStageScene",
                "layout": "ui_stage",
                "surface": "dark",
                "text_anim": "masked_rise",
                "emphasis": "accent_color",
                "transition": "whip_pan",
                "weight": 0.24,
            },
            {
                "slot": "split_2",
                "type": "SplitEditorialScene",
                "layout": "split_50_50",
                "surface": "light",
                "text_anim": "opposing_split",
                "emphasis": "accent_color",
                "transition": "hard_cut",
                "weight": 0.12,
            },
            {
                "slot": "swiss_point",
                "type": "SwissAsymmetricScene",
                "layout": "swiss_asymmetric",
                "surface": "dark",
                "text_anim": "tracking_resolve",
                "emphasis": "weight_contrast",
                "transition": "shutter_wipe",
                "weight": 0.11,
            },
            {
                "slot": "rapid_beats",
                "type": "RapidKineticBeatsScene",
                "layout": "kinetic_grid",
                "surface": "light",
                "text_anim": "beat_punch",
                "emphasis": "accent_color",
                "transition": "hard_cut",
                "weight": 0.08,
            },
            {
                "slot": "lockup",
                "type": "BrandLockupScene",
                "layout": "centered_minimal",
                "surface": "dark",
                "text_anim": "masked_rise",
                "emphasis": "clean_monochrome",
                "transition": "hard_cut",
                "weight": 0.10,
            },
        ],
    },
}

PACING_PROFILES: dict[PacingProfileId, dict[str, Any]] = {
    "hyper": {
        "id": "hyper",
        "min_scene_sec": 0.85,
        "max_scene_sec": 1.6,
        "hook_max_sec": 1.6,
        "beat_item_frames": 27,
        "montage_clip_frames": 24,
    },
    "balanced_keynote": {
        "id": "balanced_keynote",
        "min_scene_sec": 1.3,
        "max_scene_sec": 2.4,
        "hook_max_sec": 2.1,
        "beat_item_frames": 33,
        "montage_clip_frames": 27,
    },
    "cinematic": {
        "id": "cinematic",
        "min_scene_sec": 1.7,
        "max_scene_sec": 3.0,
        "hook_max_sec": 2.4,
        "beat_item_frames": 38,
        "montage_clip_frames": 30,
    },
}


@dataclass
class CreativeDirection:
    visual_world: VisualWorldId
    preset_compat: VisualPresetId
    story_arc: StoryArcId
    pacing_profile: PacingProfileId
    font_pair: FontPairId
    music_file: str
    world_meta: dict[str, Any] = field(default_factory=dict)
    arc_meta: dict[str, Any] = field(default_factory=dict)
    pacing_meta: dict[str, Any] = field(default_factory=dict)


def load_generation_memory(memory_path: Path | None = None) -> list[dict[str, Any]]:
    path = memory_path or DEFAULT_MEMORY_PATH
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [row for row in data if isinstance(row, dict)][-5:]
    except Exception:
        pass
    return []


def record_generation_memory(
    entry: dict[str, Any],
    *,
    memory_path: Path | None = None,
) -> list[dict[str, Any]]:
    path = memory_path or DEFAULT_MEMORY_PATH
    history = load_generation_memory(path)
    cleaned = dict(entry)
    cleaned.setdefault("timestamp", time.time())
    history.append(cleaned)
    trimmed = history[-5:]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(trimmed, ensure_ascii=False, indent=2), encoding="utf-8")
    return trimmed


def detect_explicit_visual_world(text: str) -> VisualWorldId | None:
    low = str(text or "").lower()
    if any(
        k in low
        for k in (
            "swiss_editorial",
            "swiss editorial",
            "антропик",
            "anthropic",
            "журнальн",
            "бумажн",
            "терракот",
        )
    ):
        return "swiss_editorial"
    if any(k in low for k in ("obsidian_cinema", "obsidian", "обсидиан", "сапфир", "apple pro")):
        return "obsidian_cinema"
    if any(k in low for k in ("kinetic_bold", "don't blink", "dont blink", "агрессив", "красн")):
        return "kinetic_bold"
    if any(
        k in low
        for k in ("clean_studio_light", "studio light", "stripe", "изумруд", "белый минимал")
    ):
        return "clean_studio_light"
    if any(k in low for k in ("precision_mono", "linear", "vercel", "монохром", "терминал")):
        return "precision_mono"
    return None


def _infer_pacing_profile(brief: CreativeBrief) -> PacingProfileId:
    low = f"{brief.one_line_pitch} {' '.join(brief.user_notes)}".lower()
    if (
        brief.aspect_ratio == "9:16"
        or brief.duration_sec <= 22
        or any(
            k in low
            for k in ("быстр", "динамич", "тизер", "reels", "shorts", "hyper", "don't blink")
        )
    ):
        return "hyper"
    if brief.duration_sec >= 32 or any(k in low for k in ("кино", "плавн", "cinematic", "спокойн")):
        return "cinematic"
    return "balanced_keynote"


def _pick_non_repeating_candidate(
    candidates: list[str],
    last_val: str | None,
    recent_vals: list[str],
) -> str:
    if not candidates:
        return ""
    # Priority 1: never equal to last run AND preferably not in last 2 runs
    fresh_pool = [c for c in candidates if c != last_val and c not in recent_vals[-2:]]
    if fresh_pool:
        return fresh_pool[0]
    not_last = [c for c in candidates if c != last_val]
    if not_last:
        return not_last[0]
    return candidates[0]


def choose_creative_direction(
    brief: CreativeBrief,
    *,
    available_music_entries: dict[str, dict[str, Any]] | None = None,
    memory_path: Path | None = None,
) -> CreativeDirection:
    """Selects VisualWorld, StoryArc, PacingProfile, FontPair, and Music while breaking clones."""
    history = load_generation_memory(memory_path)
    last_entry = history[-1] if history else {}
    last_world = str(last_entry.get("visual_world") or "")
    last_arc = str(last_entry.get("story_arc") or "")
    last_music = str(last_entry.get("music_file") or "")

    recent_worlds = [str(h.get("visual_world") or "") for h in history]
    recent_arcs = [str(h.get("story_arc") or "") for h in history]
    recent_musics = [str(h.get("music_file") or "") for h in history]

    explicit_world = brief.explicit_visual_world or detect_explicit_visual_world(
        f"{brief.one_line_pitch} {' '.join(brief.user_notes)}"
    )

    all_worlds = list(VISUAL_WORLDS.keys())
    if explicit_world and explicit_world in VISUAL_WORLDS:
        chosen_world: VisualWorldId = explicit_world
    else:
        # Rotate ordering slightly by timestamp parity if cold start, while strictly avoiding last_world
        chosen_world = _pick_non_repeating_candidate(all_worlds, last_world, recent_worlds)  # type: ignore[assignment]

    world_meta = VISUAL_WORLDS[chosen_world]
    pacing_id = _infer_pacing_profile(brief)

    all_arcs = list(STORY_ARCS.keys())
    if pacing_id == "hyper" and "high_energy_reel" != last_arc:
        preferred_arcs = [
            "high_energy_reel",
            "manifesto_fast",
            "tension_to_clarity",
            "editorial_showcase",
        ]
    elif chosen_world == "swiss_editorial" and "editorial_showcase" != last_arc:
        preferred_arcs = [
            "editorial_showcase",
            "tension_to_clarity",
            "manifesto_fast",
            "high_energy_reel",
        ]
    else:
        preferred_arcs = all_arcs

    chosen_arc: StoryArcId = _pick_non_repeating_candidate(preferred_arcs, last_arc, recent_arcs)  # type: ignore[assignment]

    # Pick music matching world vibe cleanly, strictly excluding last_music when >1 track exists
    entries = available_music_entries or {}
    preferred_vibe = str(world_meta.get("preferred_vibe") or "minimal_tech")
    all_music_files = [
        str(v.get("file") or f"music/{k}") for k, v in entries.items() if isinstance(v, dict)
    ]
    if not all_music_files:
        all_music_files = [
            "music/obsidian_minimal_tech.wav",
            "music/swiss_editorial_warm.wav",
            "music/kinetic_bold_groove.wav",
            "music/studio_clean_pulse.wav",
            "music/precision_mono_drive.wav",
        ]

    vibe_matches = [
        str(v.get("file") or f"music/{k}")
        for k, v in entries.items()
        if isinstance(v, dict) and str(v.get("vibe") or "") == preferred_vibe
    ]
    ordered_music = []
    for m in vibe_matches + all_music_files:
        if m not in ordered_music:
            ordered_music.append(m)
    chosen_music = _pick_non_repeating_candidate(ordered_music, last_music, recent_musics)

    font_pair: FontPairId = brief.font_pair or world_meta["font_pair"]

    return CreativeDirection(
        visual_world=chosen_world,
        preset_compat=world_meta["preset_compat"],
        story_arc=chosen_arc,
        pacing_profile=pacing_id,
        font_pair=font_pair,
        music_file=chosen_music,
        world_meta=world_meta,
        arc_meta=STORY_ARCS[chosen_arc],
        pacing_meta=PACING_PROFILES[pacing_id],
    )


DEFAULT_BLUEPRINTS_DIR = Path(__file__).resolve().parents[2] / "references" / "blueprints"


def subdivide_long_blueprint_shots(
    bp: Any,
    *,
    max_shot_sec: float = 4.5,
) -> Any:
    """Splits >4.5s static blueprint shots into 1.8-2.5s internal camera beats."""
    from app.video_agent.reference_analyzer import ReferenceShotSpec

    raw_shots = list(getattr(bp, "shot_map", []) or [])
    if not raw_shots:
        return bp

    beat_patterns = [
        ("split_50_50", "wide_establish", "masked_rise", "hard_cut", "sub_impact"),
        ("ui_zoom", "push_in_1.38x", "word_spotlight", "hard_cut", "ui_click"),
        ("ui_zoom", "focus_pull_result", "tracking_resolve", "whip_pan", "shutter"),
        ("swiss_asymmetric", "pan_across", "opposing_split", "hard_cut", "soft_whoosh"),
    ]

    new_shots: list[ReferenceShotSpec] = []
    modified = False
    for sh in raw_shots:
        dur = float(getattr(sh, "duration_sec", 2.0))
        if dur <= max_shot_sec:
            new_shots.append(sh.model_copy(update={"index": len(new_shots)}))
            continue

        modified = True
        k = max(2, int(round(dur / 2.2)))
        sub_dur = round(dur / k, 3)
        start_base = float(getattr(sh, "start_sec", 0.0))
        pol = getattr(sh, "surface_polarity", "dark")

        for sub_i in range(k):
            layout_v, cam_m, txt_a, tr_out, sfx_c = beat_patterns[sub_i % len(beat_patterns)]
            s0 = round(start_base + sub_i * sub_dur, 3)
            s1 = round(
                start_base + dur if sub_i == k - 1 else start_base + (sub_i + 1) * sub_dur, 3
            )
            new_shots.append(
                ReferenceShotSpec(
                    index=len(new_shots),
                    start_sec=s0,
                    end_sec=s1,
                    duration_sec=round(max(0.5, s1 - s0), 3),
                    surface_polarity="light"
                    if (sub_i % 2 == 1 and pol == "dark" and layout_v == "swiss_asymmetric")
                    else pol,
                    layout_variant=layout_v,  # type: ignore[arg-type]
                    camera_motion=cam_m,
                    text_animation=txt_a,  # type: ignore[arg-type]
                    transition_out=tr_out,  # type: ignore[arg-type]
                    sfx_cue="silence_drop"
                    if (sub_i == 1 and getattr(sh, "has_breath_gap_before", False))
                    else ("ui_click" if sfx_c == "shutter" else sfx_c),  # type: ignore[arg-type]
                    has_breath_gap_before=bool(
                        sub_i == 0 and getattr(sh, "has_breath_gap_before", False)
                    ),
                    notes=f"subdivided_beat_{sub_i + 1}_of_{k}",
                )
            )

    if not modified:
        return bp
    avg_d = round(sum(s.duration_sec for s in new_shots) / max(1, len(new_shots)), 3)
    return bp.model_copy(update={"shot_map": new_shots, "avg_shot_duration_sec": avg_d})


def load_reference_blueprints(blueprints_dir: Path | None = None) -> list[Any]:
    """Loads validated ReferenceBlueprint objects (with Shot Subdivision Guard applied)."""
    from app.video_agent.reference_analyzer import ReferenceBlueprint

    folder = blueprints_dir or DEFAULT_BLUEPRINTS_DIR
    if not folder.is_dir():
        return []
    out: list[ReferenceBlueprint] = []
    for p in sorted(folder.glob("*.json")):
        try:
            bp = ReferenceBlueprint.model_validate_json(p.read_text(encoding="utf-8"))
            if bp.shot_map:
                out.append(subdivide_long_blueprint_shots(bp))
        except Exception:
            continue
    return out


_ARCHETYPE_WORLD_AFFINITY: dict[str, tuple[str, ...]] = {
    "dark_ui_hero": ("obsidian_cinema", "precision_mono"),
    "ultra_fast_kinetic": ("kinetic_bold", "obsidian_cinema"),
    "glassy_motion": ("clean_studio_light", "obsidian_cinema"),
    "hybrid_broll": ("swiss_editorial", "clean_studio_light", "precision_mono"),
}


def choose_reference_blueprint(
    brief: CreativeBrief,
    direction: CreativeDirection,
    *,
    blueprints: list[Any] | None = None,
    blueprints_dir: Path | None = None,
    memory_path: Path | None = None,
) -> Any | None:
    """Selects a matching ReferenceBlueprint while never repeating the previous reference run."""
    pool = blueprints if blueprints is not None else load_reference_blueprints(blueprints_dir)
    if not pool:
        return None

    history = load_generation_memory(memory_path)
    last_bp = str(history[-1].get("reference_blueprint_id") or "") if history else ""
    recent_bps = [str(h.get("reference_blueprint_id") or "") for h in history[-2:]]

    if len(pool) > 1:
        non_last = [bp for bp in pool if bp.slug != last_bp]
        if non_last:
            pool = non_last
        fresh = [bp for bp in pool if bp.slug not in recent_bps]
        if fresh:
            pool = fresh

    def _score(bp: Any) -> float:
        sc = 0.0
        preferred_worlds = _ARCHETYPE_WORLD_AFFINITY.get(str(bp.style_archetype), ())
        if direction.visual_world in preferred_worlds:
            sc += 3.0 if preferred_worlds[0] == direction.visual_world else 1.5
        if direction.pacing_profile == "hyper" and bp.style_archetype == "ultra_fast_kinetic":
            sc += 2.0
        if getattr(bp, "breath_gaps", None):
            sc += 0.8
        if any(s.layout_variant == "ui_zoom" for s in getattr(bp, "shot_map", [])):
            sc += 0.5
        if (
            getattr(brief, "explicit_visual_world", None)
            and direction.visual_world in preferred_worlds
        ):
            sc += 1.0
        return sc

    ranked = sorted(pool, key=lambda b: (-_score(b), b.slug))
    return ranked[0] if ranked else None
