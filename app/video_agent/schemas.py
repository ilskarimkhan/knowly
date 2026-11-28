"""app/video_agent/schemas.py - Strictly typed contracts shared between Python & Remotion Zod."""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field

VisualPresetId = Literal[
    "apple_obsidian",
    "anthropic_editorial",
    "google_clean",
    "linear_monochrome",
]
AudioMode = Literal["music_and_sfx_only", "with_voiceover"]
AspectRatio = Literal["16:9", "9:16"]
SceneType = Literal[
    "KineticHookScene",
    "BrollCutawayScene",
    "AbstractRevealScene",
    "UiMorphStageScene",
    "BentoFeatureGridScene",
    "MetricProofScene",
    "ContrastSplitScene",
    "BrandLockupScene",
]
TransitionType = Literal["fade", "slide", "wipe"]
NoiseVariant = Literal["ribbons", "orbits", "dot_grid"]


class IntakeSessionState(str, Enum):
    ANALYZING = "ANALYZING"
    NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION"
    AWAITING_PLAN_APPROVAL = "AWAITING_PLAN_APPROVAL"
    RENDERING = "RENDERING"
    DONE = "DONE"


PRESET_META: dict[str, dict[str, str]] = {
    "apple_obsidian": {
        "label": "Apple Obsidian (тёмный, кинематографичный)",
        "palette": "Фон #050507, текст #F5F5F7, акцент #2997FF",
        "font_pair": "Inter (жирный гротеск) + Cormorant Garamond Italic (редакционный акцент)",
    },
    "anthropic_editorial": {
        "label": "Anthropic Editorial (тёплый бумажный, премиум)",
        "palette": "Фон #F4EFE6, текст #191815, акцент #C8643B",
        "font_pair": "Inter + Cormorant Garamond Italic",
    },
    "google_clean": {
        "label": "Google Clean (светлый технологичный)",
        "palette": "Фон #FAFAFC, текст #111318, акцент #1A73E8",
        "font_pair": "Inter + Cormorant Garamond Italic",
    },
    "linear_monochrome": {
        "label": "Linear Monochrome (строгий тёмный UI-минимализм)",
        "palette": "Фон #08090A, текст #F7F8F8, акцент #5E6AD2",
        "font_pair": "Inter + JetBrains Mono / Cormorant Garamond Italic",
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
    duration_sec: int = Field(default=30, ge=25, le=40)
    visual_preset: VisualPresetId = "apple_obsidian"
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


class BentoItemSpec(BaseModel):
    title: str
    detail: str
    icon: Literal["bolt", "layers", "chart", "spark", "check", "clock"] = "spark"
    metricTag: str = ""


class TimelineSceneSpec(BaseModel):
    id: str
    type: SceneType
    durationInFrames: int = Field(ge=30)
    transitionType: TransitionType = "slide"
    transitionDurationInFrames: int = Field(default=12, ge=0, le=30)
    eyebrow: str = ""
    headline: str
    accentWord: str = ""
    subline: str = ""
    brollFile: str | None = None
    brollQuery: str | None = None
    noiseVariant: NoiseVariant = "ribbons"
    uiPrompt: str = ""
    uiOutputTitle: str = ""
    uiOutputBullets: list[str] = Field(default_factory=list)
    uiChartValues: list[int] = Field(default_factory=list)
    uiScreenshotFile: str | None = None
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
    visualPreset: VisualPresetId = "apple_obsidian"
    productName: str
    audioMode: AudioMode = "music_and_sfx_only"
    musicFile: str = "music/minimal_launch_pulse.wav"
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
}


def tighten_headline(text: str, max_words: int = 7) -> str:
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
    overlap = sum(s.transitionDurationInFrames for s in spec.scenes[:-1])
    return max(1, total - overlap)


def validate_no_cliches_and_word_limits(spec: VideoTimelineSpec) -> VideoTimelineSpec:
    """Enforces editorial word-count caps and minimum BrandLockup hold duration."""
    min_lockup = 3 * spec.fps
    for scene in spec.scenes:
        scene.headline = tighten_headline(scene.headline, max_words=7)
        if scene.subline:
            scene.subline = tighten_headline(scene.subline, max_words=11)
        if scene.type == "BrandLockupScene" and scene.durationInFrames < min_lockup:
            scene.durationInFrames = min_lockup
    return spec
