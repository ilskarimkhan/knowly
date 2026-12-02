"""app/video_agent/schemas.py - Strictly typed contracts shared between Python & Remotion Zod."""

from __future__ import annotations

import re
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

VisualPresetId = Literal[
    "apple_obsidian",
    "anthropic_editorial",
    "google_clean",
    "linear_monochrome",
]
VisualWorldId = Literal[
    "obsidian_cinema",
    "swiss_editorial",
    "kinetic_bold",
    "clean_studio_light",
    "precision_mono",
]
StoryArcId = Literal[
    "manifesto_fast",
    "tension_to_clarity",
    "editorial_showcase",
    "high_energy_reel",
]
PacingProfileId = Literal["hyper", "balanced_keynote", "cinematic"]
LayoutVariant = Literal[
    "centered_minimal",
    "split_50_50",
    "framed_cinema",
    "swiss_asymmetric",
    "full_bleed_montage",
    "masked_word_zoom",
    "ui_stage",
    "kinetic_grid",
    "full_curtain",
]
TextAnimationType = Literal[
    "masked_rise",
    "tracking_resolve",
    "word_spotlight",
    "opposing_split",
    "beat_punch",
    "vertical_stack",
]
EmphasisStyle = Literal[
    "weight_contrast",
    "accent_color",
    "editorial_italic",
    "clean_monochrome",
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
    "studio_clean",
]
SurfaceMode = Literal["light", "dark", "accent", "media"]
AudioMode = Literal["music_and_sfx_only", "with_voiceover"]
AspectRatio = Literal["16:9", "9:16", "1:1"]
SceneType = Literal[
    "KineticHookScene",
    "BrollCutawayScene",
    "SplitEditorialScene",
    "FramedCinemaScene",
    "SwissAsymmetricScene",
    "RapidBrollMontageScene",
    "MaskedTypeScene",
    "FluidAuraScene",
    "AbstractRevealScene",
    "UiMorphStageScene",
    "RapidKineticBeatsScene",
    "BentoFeatureGridScene",
    "MetricProofScene",
    "ContrastSplitScene",
    "BrandLockupScene",
    "Continuous3DUiWorld",
    "AppleKineticTypeScene",
    "FullBleedMotionBrollScene",
    "staccato_stutter",
    "subsecond_macro_montage",
    "wireframe_split_ui",
]
BrollMode = Literal["pure_3d_motion", "motion_video_only"]
LetterboxMode = Literal["none", "cinema_punch", "always_239"]
BackdropStyle = Literal["silky_cloth", "liquid_mesh", "solid"]
FocusPullTarget = Literal["none", "input", "code", "preview", "button"]
TransitionType = Literal[
    "cut",
    "hard_cut",
    "shutter_wipe",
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
    subject_type: Literal["product", "concept_or_trend"] = "product"
    product_name: str = ""
    topic_title: str = ""
    one_line_pitch: str = ""
    key_features: list[str] = Field(default_factory=list, max_length=4)
    verified_metrics: list[VerifiedMetric] = Field(default_factory=list)
    cta_text: str = ""
    aspect_ratio: AspectRatio = "16:9"
    duration_sec: int = Field(default=26, ge=16, le=40)
    visual_preset: VisualPresetId = "apple_obsidian"
    explicit_visual_world: VisualWorldId | None = None
    explicit_style_set: bool = False
    explicit_audio_set: bool = False
    font_pair: FontPairId | None = None
    audio_mode: AudioMode = "music_and_sfx_only"
    language: str = "ru"
    skip_confirmation: bool = False
    attachments: list[str] = Field(default_factory=list)
    user_notes: list[str] = Field(default_factory=list)

    @field_validator("product_name", "topic_title", mode="before")
    @classmethod
    def _clean_title_field(cls, value: Any) -> str:
        raw = re.sub(r"\s+", " ", str(value or "")).strip(" .,:;\"'«»—-")
        # Strip trailing numbered-list spillover tokens like "Anthropic 3" or "Vibe-coding 2."
        raw = re.sub(r"(?:\s+\d+[.)]?)+$", "", raw).strip(" .,:;\"'«»—-")
        if not raw or re.fullmatch(r"[\d\W_]+", raw):
            return ""
        return raw[:64]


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
    clarification_rounds: int = 0
    messages: list[str] = Field(default_factory=list)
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
    durationInFrames: int = Field(default=36, ge=22)


class MontageClipSpec(BaseModel):
    mediaType: Literal["none", "video", "image"] = "none"
    mediaFile: str | None = None
    caption: str = ""
    accentWord: str = ""
    durationInFrames: int = Field(default=26, ge=18)


class TimelineSceneSpec(BaseModel):
    id: str
    type: SceneType
    durationInFrames: int = Field(ge=22)
    surfaceMode: SurfaceMode = "dark"
    layoutVariant: LayoutVariant = "centered_minimal"
    textAnimation: TextAnimationType = "masked_rise"
    emphasisStyle: EmphasisStyle = "weight_contrast"
    splitPosition: Literal["left", "right"] = "left"
    markerLabel: str = ""
    transitionType: TransitionType = "hard_cut"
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
    montageClips: list[MontageClipSpec] = Field(default_factory=list)
    focusPullTarget: FocusPullTarget = "none"
    shortcutHud: str = ""
    backdropStyle: BackdropStyle = "solid"
    staccatoWords: list[str] = Field(default_factory=list)
    macroHorizonMode: Literal["center", "horizon"] = "horizon"
    typingEndFrameOffset: int = Field(default=86, ge=10)
    clickFrameOffset: int = Field(default=108, ge=12)


class SfxEventSpec(BaseModel):
    id: str
    file: str
    startFrame: int = Field(ge=0)
    volume: float = Field(default=0.75, ge=0.0, le=1.0)
    peakOffsetFrames: int = Field(default=0, ge=0)


class BreathGapSpec(BaseModel):
    startFrame: int = Field(ge=0)
    endFrame: int = Field(ge=1)
    duckDb: float = Field(default=-28.0, ge=-60.0, le=0.0)
    fadeFrames: int = Field(default=4, ge=1, le=12)


class VideoTimelineSpec(BaseModel):
    jobId: str
    fps: int = Field(default=30, ge=24, le=60)
    width: int = 1920
    height: int = 1080
    aspectRatio: AspectRatio = "16:9"
    visualWorld: VisualWorldId = "obsidian_cinema"
    storyArc: StoryArcId = "manifesto_fast"
    pacingProfile: PacingProfileId = "balanced_keynote"
    referenceBlueprintId: str = ""
    playbookId: str = "apple_dont_blink"
    visualPreset: VisualPresetId = "apple_obsidian"
    letterboxMode: LetterboxMode = "none"
    brollMode: BrollMode = "motion_video_only"
    textAccentHex: str = ""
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
    breathGaps: list[BreathGapSpec] = Field(default_factory=list)
    breathGapFrames: list[int] = Field(default_factory=list)
    transientFlashFrames: list[int] = Field(default_factory=list)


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


class BrollAssetSpec(BaseModel):
    slot_id: str
    query: str
    media_file: str  # relative inside remotion_studio/public/, forward slashes
    duration_sec: float = 0.0
    width: int = 1920
    height: int = 1080
    source: str = "pixabay_video"
    motion_score: float = 0.0
    sharpness_score: float = 0.0


KineticPrimitiveType = Literal[
    "StaccatoBeatFlash",
    "SlotMachineWordRoll",
    "WordKickSwap",
    "ZDepthSlamIn",
    "ZDepthFlyThrough",
    "InlineObjectPop",
    "KineticEchoStack",
    "MaskedWipeInvert",
    "TrackingSnapResolve",
    "KineticBrollOverlay",
    "PunchLockupFinale",
    "MetricCounterPunch",
    "ProductFrameTilt",
    "LogoLockupFinale",
]


class FreeformScenePlan(BaseModel):
    id: str
    title: str = ""
    visual_concept: str = ""
    layout_archetype: str = "editorial_split"
    kinetic_primitive: KineticPrimitiveType = "ZDepthSlamIn"
    kinetic_payload: dict[str, Any] = Field(default_factory=dict)
    text_beat_count: int = Field(default=1, ge=1, le=12)
    sfx_events: list[dict[str, Any]] = Field(default_factory=list)
    surface_mode: SurfaceMode = "dark"
    beat_count: int = Field(default=4, ge=2, le=16)
    duration_sec: float = Field(default=2.2, ge=0.8, le=8.0)
    duration_frames: int = Field(default=66, ge=20, le=300)
    start_frame: int = Field(default=0, ge=0)
    kicker: str = ""
    headline: str
    accent_word: str = ""
    subline: str = ""
    bullets: list[str] = Field(default_factory=list)
    broll_query: str | None = None
    broll_mode: Literal["none", "full_bleed", "split_frame", "cinema_frame"] = "none"
    broll_asset: BrollAssetSpec | None = None
    transition_in: Literal["hard_cut", "whip_cut", "clean_mask_wipe"] = "hard_cut"
    sfx_cue: Literal["none", "soft_whoosh", "clean_sub", "ui_click", "gentle_rise"] = "none"
    ui_snippet: list[str] = Field(default_factory=list)


class FreeformStoryboard(BaseModel):
    job_id: str
    topic_summary: str
    dramaturgy_thesis: str
    visual_world: VisualWorldId = "obsidian_cinema"
    story_arc: str = "bespoke_arc"
    font_pair_id: FontPairId = "apple_precision"
    palette: dict[str, str] = Field(default_factory=dict)
    bpm: float = 120.0
    best_start_sec: float = 0.0
    drop_frame: int = 240
    beat_frames: list[int] = Field(default_factory=list)
    bar_frames: list[int] = Field(default_factory=list)
    total_frames: int = 750
    total_text_beats: int = 0
    distinct_primitives: list[str] = Field(default_factory=list)
    breath_gap_start_frame: int = 0
    breath_gap_end_frame: int = 9
    scenes: list[FreeformScenePlan] = Field(default_factory=list)


class BespokeAudioCue(BaseModel):
    id: str
    cue_type: str
    file: str
    event_frame: int = Field(ge=0)
    peak_offset_frames: int = Field(default=0, ge=0)
    from_frame: int = Field(ge=0)
    duration_frames: int = Field(default=45, ge=6)
    volume: float = Field(default=0.35, ge=0.0, le=1.0)


class BespokeRenderManifest(BaseModel):
    job_id: str
    generated_dir: str
    entry_point: str
    composition_id: str = "BespokeLaunch"
    aspect_ratio: AspectRatio = "16:9"
    width: int = 1920
    height: int = 1080
    fps: int = 30
    total_frames: int = 750
    music_file: str
    music_volume: float = 0.45
    best_start_sec: float = 0.0
    storyboard: FreeformStoryboard
    audio_cues: list[BespokeAudioCue] = Field(default_factory=list)
    broll_assets: list[BrollAssetSpec] = Field(default_factory=list)
    voiceover_file: str = ""
    voiceover_duration_sec: float = 0.0
    user_logo_file: str = ""
    user_ui_media_file: str = ""
    user_ui_media_kind: Literal["image", "video", ""] = ""
    tsc_attempts: int = 1
    lint_warnings: list[str] = Field(default_factory=list)


_DANGLING_PREPOSITIONS = {
    "в",
    "во",
    "с",
    "со",
    "и",
    "а",
    "на",
    "по",
    "о",
    "об",
    "к",
    "ко",
    "у",
    "от",
    "до",
    "за",
    "из",
    "для",
    "при",
    "под",
    "над",
    "между",
    "через",
    "без",
    "перед",
    "чтобы",
    "когда",
    "если",
    "или",
    "но",
    "твоей",
    "твоего",
    "твой",
    "вашей",
    "вашего",
    "ваш",
    "своей",
    "свой",
    "нашей",
    "наш",
    "один",
    "одна",
    "одно",
    "два",
    "две",
    "три",
    "всех",
    "всей",
    "всего",
    "этот",
    "этого",
    "каждой",
    "каждом",
    "каждого",
    "каждую",
    "любой",
    "любом",
    "любого",
    "нашем",
    "вашем",
    "твоём",
    "своём",
    "новом",
    "чистом",
    "первом",
}


def is_grammatically_complete_phrase(text: str) -> bool:
    """Returns False if phrase ends on a preposition, conjunction, or dangling numeral/pronoun."""
    words = [w for w in str(text or "").strip().split() if w]
    if not words:
        return False
    tail = words[-1].lower().strip(".,!?:;—-«»\"'")
    return bool(tail) and tail not in _DANGLING_PREPOSITIONS


def tighten_headline(text: str, max_words: int = 5) -> str:
    """Clamps a scene headline cleanly to <= max_words without trailing dangling words."""
    words = [w for w in str(text or "").strip().split() if w]
    if len(words) > max_words:
        words = words[:max_words]
    while len(words) > 1 and words[-1].lower().strip(".,!?:;—-«»\"'") in _DANGLING_PREPOSITIONS:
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
    """Enforces editorial word-count caps, 1-word 3-9 char MaskedTypeScene, and crisp cuts."""
    min_lockup = int(round(2.4 * spec.fps))
    for idx, scene in enumerate(spec.scenes):
        if scene.type == "MaskedTypeScene":
            first_w = re.sub(
                r"[^A-Za-zА-Яа-яЁё0-9-]",
                "",
                (scene.headline or "").split()[0] if (scene.headline or "").split() else "КОД",
            )
            if len(first_w) < 3 or len(first_w) > 9:
                first_w = "КОД"
            scene.headline = first_w.upper()
        else:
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

AI_SLOP_STOPWORDS = (
    "нейросеть",
    "интеллектуальн",
    "мозг в облаке",
    "секрет раскрыт",
    "новый уровень",
    "клавиши в действии",
    "наш интеллект",
    "будущее уже здесь",
    "революция",
    "магия",
    "традиционный vs",
    "инновация",
    "код живёт в темноте",
    "код живет в темноте",
    "клавиши летят",
    "тесты бегут",
    "клавиши ускоряют",
    "код в тёмном мониторе",
    "код в темном мониторе",
    "система видит весь проект",
    "только проверенный код",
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
    "PULSE",
    "SYNC",
    "FLOW",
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
    """Audits every text field for AI-slop, English leaks, dangling endings, and word-zoom bounds."""
    issues: list[str] = []
    texts: list[tuple[str, str]] = []
    for idx, sc in enumerate(spec.scenes, start=1):
        for field_name in (
            "eyebrow",
            "headline",
            "subline",
            "markerLabel",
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
        for mc_i, mc in enumerate(sc.montageClips):
            if mc.caption:
                texts.append((f"scene_{idx}.montageClips[{mc_i}].caption", mc.caption))
        for ln_i, ln in enumerate(sc.beforeLines + sc.afterLines):
            texts.append((f"scene_{idx}.splitLine[{ln_i}]", ln))
        for sw_i, sw in enumerate(sc.staccatoWords):
            if sw:
                texts.append((f"scene_{idx}.staccatoWords[{sw_i}]", sw))

        if sc.type == "MaskedTypeScene":
            words = sc.headline.strip().split()
            clean_w = re.sub(r"[^A-Za-zА-Яа-яЁё0-9-]", "", sc.headline.strip())
            if len(words) != 1 or not (3 <= len(clean_w) <= 9):
                issues.append(
                    f"MaskedTypeScene word must be 1 word (3-9 chars), got {sc.headline!r}"
                )
        if sc.headline and not is_grammatically_complete_phrase(sc.headline):
            issues.append(f"Incomplete trailing word in scene_{idx}.headline: {sc.headline!r}")

    prod_low = (spec.productName or "").strip().lower()
    prod_has_ai = bool(re.search(r"\b(?:ai|ии)\b", prod_low))
    is_ru = spec.language.lower().startswith("ru")

    for loc, txt in texts:
        low = txt.lower()
        for pat in _FILLER_PATTERNS:
            if pat.search(txt):
                issues.append(f"Raw speech filler in {loc}: {txt!r}")
        for stop in AI_SLOP_STOPWORDS:
            if stop in low:
                issues.append(f"AI-slop stopword ({stop}) in {loc}: {txt!r}")
        if not prod_has_ai and (
            re.search(r"(?<![a-z])ai(?![a-z])", low) or re.search(r"(?<![а-яё])ии(?![а-яё])", low)
        ):
            issues.append(f"Banned AI/ИИ cliche outside brand name in {loc}: {txt!r}")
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
