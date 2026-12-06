"""app/video_schema.py - Schemas, 8 style presets, WCAG-grade palettes, and intent classification for Video Pipeline."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

VideoStyleLiteral = Literal[
    "educational",
    "breakdown",
    "informative",
    "story",
    "motion_graphics",
    "ad",
    "launch_video",
    "entertainment",
]
AspectRatioLiteral = Literal["16:9", "9:16"]
VisualModeLiteral = Literal[
    "motion_slide",
    "motion_svg",
    "data_chart",
    "verified_media",
    "ai_image",
    "ai_video",
    "user_asset",
]
CameraMotionLiteral = Literal[
    "static",
    "ken_burns_in",
    "ken_burns_out",
    "pan_left",
    "pan_right",
]
SceneRoleLiteral = Literal[
    "hook",
    "intro",
    "explain",
    "diagram",
    "chart",
    "comparison",
    "story_shot",
    "feature",
    "summary",
    "cta",
]
BgmMoodLiteral = Literal[
    "calm_academic",
    "upbeat_tech",
    "cinematic_story",
    "energetic_promo",
    "minimal_focus",
    "none",
]
SubtitleStyleLiteral = Literal[
    "clean_modern",
    "bold_reels",
    "academic_minimal",
    "none",
]

VIDEO_PALETTES: dict[str, dict[str, str]] = {
    "dark_editorial": {
        "bg": "#0B1120",
        "bg_grad": "linear-gradient(135deg, #0B1120 0%, #172554 55%, #0F172A 100%)",
        "surface": "rgba(30, 41, 59, 0.86)",
        "surface_alt": "rgba(15, 23, 42, 0.92)",
        "border": "rgba(148, 163, 184, 0.25)",
        "primary": "#38BDF8",
        "accent": "#F59E0B",
        "text": "#F8FAFC",
        "muted": "#CBD5E1",
        "is_dark": "true",
    },
    "academic_light": {
        "bg": "#F8FAFC",
        "bg_grad": "linear-gradient(135deg, #F8FAFC 0%, #EFF6FF 60%, #E0F2FE 100%)",
        "surface": "rgba(255, 255, 255, 0.95)",
        "surface_alt": "rgba(241, 245, 249, 0.95)",
        "border": "rgba(30, 58, 138, 0.16)",
        "primary": "#1E3A8A",
        "accent": "#B45309",
        "text": "#0F172A",
        "muted": "#475569",
        "is_dark": "false",
    },
    "tech_neon": {
        "bg": "#09090B",
        "bg_grad": "linear-gradient(135deg, #09090B 0%, #1E1B4B 55%, #0F172A 100%)",
        "surface": "rgba(24, 24, 27, 0.88)",
        "surface_alt": "rgba(39, 39, 42, 0.9)",
        "border": "rgba(129, 140, 248, 0.30)",
        "primary": "#818CF8",
        "accent": "#2DD4BF",
        "text": "#FAFAFA",
        "muted": "#D4D4D8",
        "is_dark": "true",
    },
    "warm_cinema": {
        "bg": "#14100E",
        "bg_grad": "linear-gradient(135deg, #14100E 0%, #291812 52%, #1C1917 100%)",
        "surface": "rgba(41, 37, 36, 0.86)",
        "surface_alt": "rgba(28, 25, 23, 0.92)",
        "border": "rgba(245, 158, 11, 0.28)",
        "primary": "#FBBF24",
        "accent": "#FB7185",
        "text": "#FAF5F0",
        "muted": "#D6D3D1",
        "is_dark": "true",
    },
    "emerald_nature": {
        "bg": "#052E24",
        "bg_grad": "linear-gradient(135deg, #042F2E 0%, #064E3B 55%, #0F172A 100%)",
        "surface": "rgba(6, 78, 59, 0.82)",
        "surface_alt": "rgba(15, 23, 42, 0.88)",
        "border": "rgba(52, 211, 153, 0.28)",
        "primary": "#34D399",
        "accent": "#38BDF8",
        "text": "#ECFDF5",
        "muted": "#A7F3D0",
        "is_dark": "true",
    },
    "promo_vibrant": {
        "bg": "#0F0720",
        "bg_grad": "linear-gradient(135deg, #0F0720 0%, #3B0764 50%, #1E1B4B 100%)",
        "surface": "rgba(30, 16, 61, 0.86)",
        "surface_alt": "rgba(17, 12, 34, 0.92)",
        "border": "rgba(244, 114, 182, 0.34)",
        "primary": "#F472B6",
        "accent": "#FACC15",
        "text": "#FFFFFF",
        "muted": "#E9D5FF",
        "is_dark": "true",
    },
}

STYLE_DEFAULTS: dict[str, dict[str, Any]] = {
    "educational": {
        "aspect_ratio": "16:9",
        "bgm_mood": "calm_academic",
        "bgm_volume": 0.12,
        "subtitle_style": "clean_modern",
        "palette_theme": "dark_editorial",
        "crossfade_sec": 0.30,
        "speech_rate": "+0%",
        "default_pause_ms": 380,
        "target_scene_count": 5,
        "preferred_visual_modes": ["motion_slide", "motion_svg", "verified_media", "data_chart"],
        "hybrid_policy": "deterministic_first",
    },
    "breakdown": {
        "aspect_ratio": "16:9",
        "bgm_mood": "minimal_focus",
        "bgm_volume": 0.11,
        "subtitle_style": "academic_minimal",
        "palette_theme": "academic_light",
        "crossfade_sec": 0.25,
        "speech_rate": "+4%",
        "default_pause_ms": 320,
        "target_scene_count": 5,
        "preferred_visual_modes": ["motion_svg", "motion_slide", "data_chart", "verified_media"],
        "hybrid_policy": "deterministic_first",
    },
    "informative": {
        "aspect_ratio": "16:9",
        "bgm_mood": "minimal_focus",
        "bgm_volume": 0.12,
        "subtitle_style": "clean_modern",
        "palette_theme": "dark_editorial",
        "crossfade_sec": 0.25,
        "speech_rate": "+5%",
        "default_pause_ms": 300,
        "target_scene_count": 4,
        "preferred_visual_modes": ["verified_media", "data_chart", "motion_slide", "motion_svg"],
        "hybrid_policy": "deterministic_first",
    },
    "story": {
        "aspect_ratio": "16:9",
        "bgm_mood": "cinematic_story",
        "bgm_volume": 0.17,
        "subtitle_style": "clean_modern",
        "palette_theme": "warm_cinema",
        "crossfade_sec": 0.45,
        "speech_rate": "-2%",
        "default_pause_ms": 420,
        "target_scene_count": 5,
        "preferred_visual_modes": ["ai_image", "verified_media", "motion_slide"],
        "hybrid_policy": "cinematic_hybrid",
    },
    "motion_graphics": {
        "aspect_ratio": "16:9",
        "bgm_mood": "upbeat_tech",
        "bgm_volume": 0.13,
        "subtitle_style": "clean_modern",
        "palette_theme": "tech_neon",
        "crossfade_sec": 0.25,
        "speech_rate": "+4%",
        "default_pause_ms": 280,
        "target_scene_count": 5,
        "preferred_visual_modes": ["motion_svg", "data_chart", "motion_slide"],
        "hybrid_policy": "deterministic_first",
    },
    "ad": {
        "aspect_ratio": "9:16",
        "bgm_mood": "energetic_promo",
        "bgm_volume": 0.18,
        "subtitle_style": "bold_reels",
        "palette_theme": "promo_vibrant",
        "crossfade_sec": 0.20,
        "speech_rate": "+8%",
        "default_pause_ms": 220,
        "target_scene_count": 4,
        "preferred_visual_modes": ["ai_image", "motion_slide", "motion_svg", "ai_video"],
        "hybrid_policy": "cinematic_hybrid",
    },
    "launch_video": {
        "aspect_ratio": "16:9",
        "bgm_mood": "upbeat_tech",
        "bgm_volume": 0.17,
        "subtitle_style": "bold_reels",
        "palette_theme": "tech_neon",
        "crossfade_sec": 0.25,
        "speech_rate": "+6%",
        "default_pause_ms": 240,
        "target_scene_count": 5,
        "preferred_visual_modes": ["motion_slide", "motion_svg", "ai_image", "ai_video"],
        "hybrid_policy": "cinematic_hybrid",
    },
    "entertainment": {
        "aspect_ratio": "9:16",
        "bgm_mood": "energetic_promo",
        "bgm_volume": 0.18,
        "subtitle_style": "bold_reels",
        "palette_theme": "warm_cinema",
        "crossfade_sec": 0.20,
        "speech_rate": "+7%",
        "default_pause_ms": 220,
        "target_scene_count": 4,
        "preferred_visual_modes": ["ai_image", "verified_media", "motion_slide", "ai_video"],
        "hybrid_policy": "cinematic_hybrid",
    },
}


class VideoChartData(BaseModel):
    chart_type: Literal["bar", "line", "pie"] = "bar"
    title: str = ""
    labels: list[str] = Field(default_factory=list)
    values: list[float] = Field(default_factory=list)
    unit: str = ""


class VideoSceneSpec(BaseModel):
    scene_id: str = ""
    role: SceneRoleLiteral = "explain"
    title: str = ""
    narration_text: str = Field(min_length=2)
    pause_after_ms: int = Field(default=350, ge=0, le=2500)
    visual_mode: VisualModeLiteral = "motion_slide"
    visual_prompt: str = ""
    on_screen_points: list[str] = Field(default_factory=list)
    formula_latex: str = ""
    svg_diagram_type: str = ""
    svg_nodes: list[str] = Field(default_factory=list)
    chart_data: VideoChartData | None = None
    camera_motion: CameraMotionLiteral = "ken_burns_in"
    accent_badge: str = ""


class VideoProjectSpec(BaseModel):
    title: str = Field(min_length=2)
    topic: str = ""
    style: VideoStyleLiteral = "educational"
    aspect_ratio: AspectRatioLiteral = "16:9"
    language: str = "ru"
    voice: str = "ru-RU-DmitryNeural"
    speech_rate: str = "+0%"
    bgm_mood: BgmMoodLiteral = "calm_academic"
    bgm_volume: float = Field(default=0.14, ge=0.0, le=0.5)
    subtitle_style: SubtitleStyleLiteral = "clean_modern"
    highlight_words: bool = True
    crossfade_sec: float = Field(default=0.3, ge=0.0, le=1.0)
    fps: int = Field(default=24, ge=15, le=60)
    palette_theme: str = "dark_editorial"
    scenes: list[VideoSceneSpec] = Field(min_length=2, max_length=14)

    @model_validator(mode="after")
    def _normalize_scenes_and_defaults(self) -> VideoProjectSpec:
        if not str(self.topic or "").strip():
            self.topic = self.title
        if self.palette_theme not in VIDEO_PALETTES:
            self.palette_theme = STYLE_DEFAULTS.get(self.style, {}).get(
                "palette_theme", "dark_editorial"
            )
        seen: set[str] = set()
        for idx, sc in enumerate(self.scenes, start=1):
            raw_id = re.sub(r"[^A-Za-z0-9_\-]+", "_", str(sc.scene_id or "").strip()).strip("_")
            if not raw_id or raw_id in seen:
                candidate = f"s{idx}"
                while candidate in seen:
                    candidate = f"{candidate}_{idx}"
                raw_id = candidate
            sc.scene_id = raw_id
            seen.add(raw_id)
        return self


def resolve_dimensions(aspect_ratio: str, quality: str = "hd") -> tuple[int, int]:
    """Resolves pixel dimensions (width, height) for 16:9 or 9:16 at hd or fast/720p quality."""
    ar = "9:16" if str(aspect_ratio or "").strip() == "9:16" else "16:9"
    q = str(quality or "hd").strip().lower()
    is_fast = q in ("fast", "720p", "preview", "draft")
    if ar == "9:16":
        return (720, 1280) if is_fast else (1080, 1920)
    return (1280, 720) if is_fast else (1920, 1080)


def _detect_language(text: str, explicit: str = "") -> str:
    raw_exp = str(explicit or "").strip().lower()
    if raw_exp.startswith("kk") or raw_exp.startswith("kz"):
        return "kk"
    if raw_exp.startswith("en"):
        return "en"
    if raw_exp.startswith("ru"):
        return "ru"

    sample = str(text or "")
    if re.search(r"[әіңғүұқөһӘІҢҒҮҰҚӨҺ]", sample):
        return "kk"
    if re.search(r"[а-яА-ЯёЁ]", sample):
        return "ru"
    if re.search(r"[a-zA-Z]", sample):
        return "en"
    return "ru"


def detect_video_intent_defaults(
    prompt: str,
    *,
    style: str | None = None,
    aspect_ratio: str | None = None,
    language: str = "",
) -> dict[str, Any]:
    """Classifies video style, aspect ratio (16:9 / 9:16), language, and preset defaults."""
    low = str(prompt or "").lower()

    detected_style: str = str(style or "").strip().lower()
    if detected_style not in STYLE_DEFAULTS:
        if any(
            k in low
            for k in (
                "launch video",
                "product launch",
                "лаунч видео",
                "лаунч-видео",
                "продукт лаунч",
                "запуск продукт",
                "презентационный ролик",
                "анонс продукта",
                "релиз",
            )
        ):
            detected_style = "launch_video"
        elif any(
            k in low
            for k in (
                "реклам",
                "промо",
                "promo",
                "commercial",
                "advertisement",
                "баннер-видео",
                "продай",
            )
        ):
            detected_style = "ad"
        elif any(
            k in low
            for k in (
                "manim",
                "motion graphics",
                "моушн",
                "анимационн",
                "инфографика-видео",
                "схематичн",
                "векторн",
            )
        ):
            detected_style = "motion_graphics"
        elif any(
            k in low
            for k in (
                "сторителлинг",
                "история",
                "storytelling",
                "сказк",
                "притч",
                "сюжет",
                "легенда",
            )
        ):
            detected_style = "story"
        elif any(
            k in low
            for k in (
                "разбор",
                "детальный анализ",
                "кейс",
                "walkthrough",
                "breakdown",
                "решени",
            )
        ):
            detected_style = "breakdown"
        elif any(
            k in low
            for k in (
                "развлекат",
                "фан",
                "мем",
                "топ-5",
                "топ 5",
                "интересные факты",
                "шоу",
                "entertainment",
            )
        ):
            detected_style = "entertainment"
        elif any(
            k in low
            for k in (
                "информатив",
                "сводка",
                "дайджест",
                "обзор новост",
                "экспресс-обзор",
                "факты",
            )
        ):
            detected_style = "informative"
        else:
            detected_style = "educational"

    preset = dict(STYLE_DEFAULTS[detected_style])

    eff_aspect = str(aspect_ratio or "").strip()
    if eff_aspect not in ("16:9", "9:16"):
        if any(
            k in low
            for k in (
                "9:16",
                "reels",
                "shorts",
                "tiktok",
                "тикток",
                "рилс",
                "шортс",
                "вертикаль",
                "vertical",
                "stories",
                "сторис",
            )
        ):
            eff_aspect = "9:16"
        elif any(
            k in low
            for k in (
                "16:9",
                "youtube",
                "ютуб",
                "горизонталь",
                "widescreen",
                "landscape",
            )
        ):
            eff_aspect = "16:9"
        else:
            eff_aspect = str(preset["aspect_ratio"])

    eff_lang = _detect_language(prompt, explicit=language)
    eff_subtitle = preset["subtitle_style"]
    if eff_aspect == "9:16" and eff_subtitle == "clean_modern":
        eff_subtitle = "bold_reels"

    return {
        "style": detected_style,
        "aspect_ratio": eff_aspect,
        "language": eff_lang,
        "bgm_mood": preset["bgm_mood"],
        "bgm_volume": preset["bgm_volume"],
        "subtitle_style": eff_subtitle,
        "palette_theme": preset["palette_theme"],
        "crossfade_sec": preset["crossfade_sec"],
        "speech_rate": preset["speech_rate"],
        "default_pause_ms": preset["default_pause_ms"],
        "target_scene_count": preset["target_scene_count"],
        "preferred_visual_modes": list(preset["preferred_visual_modes"]),
        "hybrid_policy": preset["hybrid_policy"],
    }
