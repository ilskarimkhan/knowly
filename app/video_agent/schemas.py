"""app/video_agent/schemas.py - Strictly typed contracts shared between Python & Remotion Zod."""

from __future__ import annotations

import re
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field

VisualPresetId = Literal[
    "apple_obsidian",
    "anthropic_editorial",
    "google_clean",
    "linear_monochrome",
]
FontPairId = Literal[
    "editorial_luxury",
    "anthropic_editorial",
    "apple_precision",
    "bold_launch",
    "bold_tech",
    "dev_minimal",
    "linear_dev",
    "magazine_contrast",
    "luxury_contrast",
    "nordic_clean",
]
SurfaceMode = Literal["light", "dark", "accent", "media"]
AudioMode = Literal["music_and_sfx_only", "with_voiceover"]
AspectRatio = Literal["16:9", "9:16", "1:1"]
SceneType = Literal[
    "KineticHookScene",
    "BrollCutawayScene",
    "MaskedTypeScene",
    "FluidAuraScene",
    "AbstractRevealScene",
    "UiMorphStageScene",
    "RapidKineticBeatsScene",
    "BentoFeatureGridScene",
    "MetricProofScene",
    "ContrastSplitScene",
    "BrandLockupScene",
]
TransitionType = Literal[
    "cut",
    "hard_cut",
    "wipe",
    "zoom_cut",
    "whip_pan",
    "zoom_blur",
    "fade",
    "slide",
]
NoiseVariant = Literal["ribbons", "orbits", "dot_grid", "fluid_mesh", "grid_3d"]


class IntakeSessionState(str, Enum):
    ANALYZING = "ANALYZING"
    NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION"
    AWAITING_PLAN_APPROVAL = "AWAITING_PLAN_APPROVAL"
    RENDERING = "RENDERING"
    DONE = "DONE"


PRESET_META: dict[str, dict[str, str]] = {
    "apple_obsidian": {
        "label": "Apple Obsidian (глубокий тёмный + контрастные светлые вспышки)",
        "palette": "Dark #050507 ↔ Light #F4F5F7, акцент #2997FF",
        "font_pair": "Apple Precision (Onest + Inter)",
    },
    "anthropic_editorial": {
        "label": "Anthropic Editorial (тёплый редакционный + глубокие тёмные сцены)",
        "palette": "Light #F4EFE6 ↔ Dark #161513, акцент #C8643B",
        "font_pair": "Editorial Luxury (Cormorant Garamond Italic + Golos Text)",
    },
    "google_clean": {
        "label": "Google Clean (чистый светлый + динамичные акценты)",
        "palette": "Light #FAFAFC ↔ Dark #111318, акцент #1A73E8",
        "font_pair": "Bold Launch (Unbounded + Manrope)",
    },
    "linear_monochrome": {
        "label": "Linear Monochrome (строгий тех-минимализм)",
        "palette": "Dark #08090A ↔ Light #F5F6F8, акцент #5E6AD2",
        "font_pair": "Dev Minimal (IBM Plex Sans + JetBrains Mono)",
    },
}


class VerifiedMetric(BaseModel):
    value: str
    suffix: str = ""
    label: str
    source: str = ""


class CreativeBrief(BaseModel):
    product_name: str = ""
    one_line_pitch: str = ""
    key_features: list[str] = Field(default_factory=list, max_length=4)
    verified_metrics: list[VerifiedMetric] = Field(default_factory=list)
    cta_text: str = ""
    aspect_ratio: AspectRatio = "16:9"
    duration_sec: int = Field(default=28, ge=25, le=40)
    visual_preset: VisualPresetId = "apple_obsidian"
    font_pair: FontPairId | None = None
    audio_mode: AudioMode = "music_and_sfx_only"
    language: str = "ru"
    skip_confirmation: bool = False
    attachments: list[str] = Field(default_factory=list)
    user_notes: list[str] = Field(default_factory=list)


class PlanScenePreview(BaseModel):
    index: int
    scene_type: SceneType
    start_sec: float
    duration_sec: float
    headline: str
    subtext: str = ""
    surface_mode: SurfaceMode = "dark"
    broll_query: str | None = None
    sfx_cues: list[str] = Field(default_factory=list)


class CreativePlan(BaseModel):
    brief: CreativeBrief
    preset_summary: str
    palette_summary: str
    font_pair: str
    scenes: list[PlanScenePreview]
    broll_notes: str
    sfx_notes: str
    formatted_message: str


class IntakeSession(BaseModel):
    session_id: str
    state: IntakeSessionState = IntakeSessionState.ANALYZING
    brief: CreativeBrief = Field(default_factory=CreativeBrief)
    plan: CreativePlan | None = None
    missing_fields: list[str] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)
    history: list[dict[str, str]] = Field(default_factory=list)
    updated_at: float = 0.0


class IntakeTurnResult(BaseModel):
    session_id: str
    state: IntakeSessionState
    reply_text: str
    brief: CreativeBrief
    plan: CreativePlan | None = None
    should_render: bool = False


class BeatMapSpec(BaseModel):
    bpm: float = 120.0
    beatFrames: list[int] = Field(default_factory=list)
    dropFrame: int = 240


class FontFaceSpec(BaseModel):
    family: str
    weight: int = 400
    style: Literal["normal", "italic"] = "normal"
    file: str
    unicodeRange: str = ""


class BentoItemSpec(BaseModel):
    title: str
    detail: str
    icon: Literal["bolt", "layers", "chart", "spark", "check", "clock"] = "spark"
    metricTag: str = ""


class RapidBeatItem(BaseModel):
    text: str
    accentWord: str = ""
    surfaceMode: SurfaceMode = "dark"
    durationInFrames: int = Field(default=36, ge=24)


class TimelineSceneSpec(BaseModel):
    id: str
    type: SceneType
    durationInFrames: int = Field(ge=24)
    surfaceMode: SurfaceMode = "dark"
    transitionType: TransitionType = "cut"
    transitionDurationInFrames: int = Field(default=0, ge=0, le=24)
    cameraBoost: float = Field(default=1.0, ge=0.8, le=2.0)
    eyebrow: str = ""
    headline: str
    accentWord: str = ""
    subline: str = ""
    mediaType: Literal["none", "video", "image"] = "none"
    mediaFile: str | None = None
    brollFile: str | None = None
    brollQuery: str | None = None
    noiseVariant: NoiseVariant = "fluid_mesh"
    uiWorkspaceLabel: str = ""
    uiActionLabel: str = ""
    uiChartLabel: str = ""
    uiPrompt: str = ""
    uiOutputTitle: str = ""
    uiOutputMode: Literal["code_preview", "chart_metrics"] = "chart_metrics"
    uiOutputBullets: list[str] = Field(default_factory=list)
    uiCodeLines: list[str] = Field(default_factory=list)
    uiStatusBadge: str = ""
    uiChartValues: list[int] = Field(default_factory=list)
    uiScreenshotFile: str | None = None
    rapidBeats: list[RapidBeatItem] = Field(default_factory=list)
    bentoItems: list[BentoItemSpec] = Field(default_factory=list)
    metricValue: float = 0.0
    metricSuffix: str = ""
    metricLabel: str = ""
    metricSource: str = ""
    metricIsDemo: bool = False
    beforeLabel: str = "До"
    beforeLines: list[str] = Field(default_factory=list)
    afterLabel: str = "После"
    afterLines: list[str] = Field(default_factory=list)
    logoFile: str | None = None
    ctaText: str = ""
    ctaSubtext: str = ""


class SfxEventSpec(BaseModel):
    id: str
    file: str
    startFrame: int = Field(ge=0)
    volume: float = Field(default=0.75, ge=0.0, le=1.0)
    peakOffsetFrames: int = Field(default=0, ge=0)


class VideoTimelineSpec(BaseModel):
    jobId: str
    fps: int = Field(default=30, ge=24, le=60)
    width: int = 1920
    height: int = 1080
    aspectRatio: AspectRatio = "16:9"
    playbookId: str = "apple_dont_blink"
    visualPreset: VisualPresetId = "apple_obsidian"
    productName: str
    language: str = "ru"
    fontPairId: FontPairId = "editorial_luxury"
    displayFontFamily: str = ""
    bodyFontFamily: str = ""
    accentFontFamily: str = ""
    monoFontFamily: str = ""
    fontFaces: list[FontFaceSpec] = Field(default_factory=list)
    filmGrainOpacity: float = Field(default=0.038, ge=0.0, le=0.12)
    audioMode: AudioMode = "music_and_sfx_only"
    musicFile: str = "music/modern_launch_score.wav"
    musicVolume: float = Field(default=0.72, ge=0.0, le=1.0)
    voiceoverFile: str | None = None
    beatMap: BeatMapSpec = Field(default_factory=BeatMapSpec)
    scenes: list[TimelineSceneSpec]
    sfxEvents: list[SfxEventSpec] = Field(default_factory=list)


class QaIssue(BaseModel):
    scene_index: int
    issue: str
    fix_action: str = "shorten_text"
    shorter_headline: str = ""


class VisionQaReport(BaseModel):
    passed: bool = True
    summary: str = ""
    issues: list[QaIssue] = Field(default_factory=list)


class RenderOutputReport(BaseModel):
    job_id: str
    mp4_path: str
    props_path: str
    probe_sheet_path: str | None = None
    duration_sec: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    vcodec: str = ""
    pix_fmt: str = ""
    has_audio: bool = False
    acodec: str = ""
    file_size_bytes: int = 0
    qa_iterations: int = 0
    qa_report: dict[str, Any] = Field(default_factory=dict)
    motion_qa_report: dict[str, Any] = Field(default_factory=dict)
    anti_slop_issues: list[str] = Field(default_factory=list)


_DANGLING_PREPOSITIONS = {
    "в",
    "с",
    "со",
    "и",
    "а",
    "на",
    "по",
    "о",
    "об",
    "к",
    "у",
    "от",
    "до",
    "за",
    "из",
    "для",
    "твоей",
    "твоего",
    "вашей",
    "вашего",
    "своей",
    "нашей",
}


def tighten_headline(text: str, max_words: int = 5) -> str:
    """Clamps a scene headline cleanly to <= max_words without trailing prepositions."""
    words = [w for w in str(text or "").strip().split() if w]
    if len(words) > max_words:
        words = words[:max_words]
    while len(words) > 1 and words[-1].lower().strip(".,!?:;—-") in _DANGLING_PREPOSITIONS:
        words.pop()
    res = " ".join(words).strip(" ,;:-")
    if res and res[0].islower():
        res = res[0].upper() + res[1:]
    return res


def compute_total_duration_frames(spec: VideoTimelineSpec) -> int:
    """Computes total composition frames matching Remotion TransitionSeries overlap math."""
    if not spec.scenes:
        return 0
    total = sum(s.durationInFrames for s in spec.scenes)
    overlap = sum(
        (0 if s.transitionType in ("cut", "hard_cut", "zoom_cut") else s.transitionDurationInFrames)
        for s in spec.scenes[:-1]
    )
    return max(1, total - overlap)


def validate_no_cliches_and_word_limits(spec: VideoTimelineSpec) -> VideoTimelineSpec:
    """Enforces editorial word-count caps, zero dead transition overlap on cuts, and lockup hold."""
    min_lockup = 3 * spec.fps
    for idx, scene in enumerate(spec.scenes):
        cap = 5 if scene.type != "KineticHookScene" else 6
        scene.headline = tighten_headline(scene.headline, max_words=cap)
        if scene.subline:
            scene.subline = tighten_headline(scene.subline, max_words=9)
        if scene.transitionType in ("cut", "hard_cut", "zoom_cut") or idx == len(spec.scenes) - 1:
            scene.transitionDurationInFrames = 0
        if scene.type == "BrandLockupScene" and scene.durationInFrames < min_lockup:
            scene.durationInFrames = min_lockup
    return spec


_FILLER_PATTERNS = (
    re.compile(r"^\s*\d+[.)]\s+"),
    re.compile(r"\bто\s+как\b", re.IGNORECASE),
    re.compile(r"\bв\s+общем\b", re.IGNORECASE),
    re.compile(r"\bтипа\b", re.IGNORECASE),
    re.compile(r"\bкак\s+бы\b", re.IGNORECASE),
    re.compile(r"\bкороче\b", re.IGNORECASE),
    re.compile(r"\bда[её]т\s+воз\b", re.IGNORECASE),
    re.compile(r"\bопишите\s+задачу\b", re.IGNORECASE),
)

_COMPETITOR_BRANDS = (
    "claude",
    "anthropic",
    "openai",
    "chatgpt",
    "apple",
    "google",
)

_RU_ENGLISH_LEAKS = (
    "AUTO",
    "DOCS",
    "DATA",
    "PRODUCT LAUNCH",
    "VISUAL CHART OUTPUT",
    "workspace / studio",
    "WORKFLOW",
)

_STALE_KNOWLY_PHRASES = (
    "парсит домашки",
    "учебные конспекты с графиками",
)


def audit_spec_anti_slop(spec: VideoTimelineSpec) -> list[str]:
    """Audits every text field in VideoTimelineSpec for raw speech, English badge leaks, and stale text."""
    issues: list[str] = []
    texts: list[tuple[str, str]] = []
    for idx, sc in enumerate(spec.scenes, start=1):
        for field_name in (
            "eyebrow",
            "headline",
            "subline",
            "uiWorkspaceLabel",
            "uiActionLabel",
            "uiChartLabel",
            "uiPrompt",
            "uiOutputTitle",
            "beforeLabel",
            "afterLabel",
            "ctaText",
            "ctaSubtext",
        ):
            val = str(getattr(sc, field_name, "") or "").strip()
            if val:
                texts.append((f"scene_{idx}.{field_name}", val))
        for b_i, b_txt in enumerate(sc.uiOutputBullets):
            texts.append((f"scene_{idx}.uiOutputBullets[{b_i}]", b_txt))
        for rb_i, rb in enumerate(sc.rapidBeats):
            texts.append((f"scene_{idx}.rapidBeats[{rb_i}].text", rb.text))
        for ln_i, ln in enumerate(sc.beforeLines + sc.afterLines):
            texts.append((f"scene_{idx}.splitLine[{ln_i}]", ln))

    prod_low = (spec.productName or "").strip().lower()
    is_ru = spec.language.lower().startswith("ru")

    for loc, txt in texts:
        low = txt.lower()
        for pat in _FILLER_PATTERNS:
            if pat.search(txt):
                issues.append(f"Raw speech filler in {loc}: {txt!r}")
        if is_ru:
            for leak in _RU_ENGLISH_LEAKS:
                if leak.lower() in low:
                    issues.append(f"English badge leak ({leak}) in Russian {loc}: {txt!r}")
        if prod_low != "knowly":
            for stale in _STALE_KNOWLY_PHRASES:
                if stale in low:
                    issues.append(f"Stale Knowly copy ({stale}) in {loc}: {txt!r}")
        for brand in _COMPETITOR_BRANDS:
            if brand not in prod_low and re.search(rf"\b{re.escape(brand)}\b", low):
                issues.append(f"Competitor brand leak ({brand}) in {loc}: {txt!r}")
    return issues
