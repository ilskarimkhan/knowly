"""app/video_agent/scene_coder.py - Stage 3 BespokeSceneCoder, static TSX linter & tsc self-heal loop."""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from pathlib import Path

from app.video_agent.schemas import (
    BespokeAudioCue,
    BespokeRenderManifest,
    BrollAssetSpec,
    FontFaceSpec,
    FreeformScenePlan,
    FreeformStoryboard,
    tighten_headline,
)

_log = logging.getLogger("knowly.video_agent.scene_coder")

REPO_ROOT = Path(__file__).resolve().parents[2]
REMOTION_STUDIO_DIR = REPO_ROOT / "remotion_studio"
GENERATED_ROOT_DIR = REMOTION_STUDIO_DIR / "src" / "generated"

_BANNED_TSX_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Math.random() is non-deterministic in Remotion", re.compile(r"\bMath\.random\s*\(")),
    ("CSS @keyframes is forbidden (use Remotion/GSAP frame seek)", re.compile(r"@keyframes\b")),
    (
        "CSS transition property is forbidden (use frame-driven GSAP/interpolate)",
        re.compile(r"(?i)\btransition\s*:\s*['\"`][a-z]"),
    ),
    (
        "CSS animation property is forbidden (use frame-driven GSAP/interpolate)",
        re.compile(r"(?i)(?<![A-Za-z])animation\s*:\s*['\"`][a-z]"),
    ),
    ("Raw HTML <img> is forbidden (use Remotion <Img> or <CinematicBroll>)", re.compile(r"<img\b")),
    (
        "Raw HTML <video> is forbidden (use <CinematicBroll> or <OffthreadVideo>)",
        re.compile(r"<video\b"),
    ),
    (
        "Three.js 3D blob primitives are forbidden",
        re.compile(
            r"ThreeAbstractWorld|@react-three|torusKnotGeometry|icosahedronGeometry|TorusKnotGeometry|IcosahedronGeometry"
        ),
    ),
    (
        "Hardcoded placeholder strings are forbidden",
        re.compile(r"(?i)#\s*pytest placeholder|lorem ipsum"),
    ),
    (
        "Local useGsapTimeline stub is forbidden (import directly from '../../kit')",
        re.compile(r"\b(?:function|const|let)\s+useGsapTimeline\b"),
    ),
    (
        "TypeScript `as any` cast is forbidden in generated scenes",
        re.compile(r"\bas\s+any\b"),
    ),
    (
        "Rendering display/headline EditorialType inside .map() breaks visual hierarchy",
        re.compile(
            r"\.map\([\s\S]{0,240}EditorialType[\s\S]{0,140}variant=['\"](?:display|headline)['\"]"
        ),
    ),
]


def _tsc_cmd() -> list[str]:
    win_tsc = REMOTION_STUDIO_DIR / "node_modules" / ".bin" / "tsc.cmd"
    if os.name == "nt" and win_tsc.is_file():
        return [str(win_tsc), "--noEmit"]
    unix_tsc = REMOTION_STUDIO_DIR / "node_modules" / ".bin" / "tsc"
    if unix_tsc.is_file():
        return [str(unix_tsc), "--noEmit"]
    return ["npx", "tsc", "--noEmit"]


_KINETIC_PRIMITIVE_NAMES = (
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
)


def lint_generated_tsx(job_dir: Path) -> list[str]:
    """Static pre-compile regex linter banning non-deterministic/CSS/raw-media/3D-blob patterns."""
    issues: list[str] = []
    if not job_dir.is_dir():
        return [f"Missing generated directory: {job_dir}"]
    for tsx in sorted(job_dir.glob("*.tsx")):
        text = tsx.read_text(encoding="utf-8", errors="replace")
        for label, pat in _BANNED_TSX_PATTERNS:
            if pat.search(text):
                issues.append(f"{tsx.name}: {label}")
        if (
            tsx.name.startswith("Scene")
            and "useCurrentFrame" not in text
            and "useGsapTimeline" not in text
            and not any(prim in text for prim in _KINETIC_PRIMITIVE_NAMES)
        ):
            issues.append(
                f"{tsx.name}: missing frame-driven motion hook (useCurrentFrame/useGsapTimeline/kinetic)"
            )
        if tsx.name.startswith("Scene"):
            display_matches = re.findall(r"variant\s*[:=]\s*['\"](?:display|headline)['\"]", text)
            if len(display_matches) > 1:
                issues.append(
                    f"{tsx.name}: >1 display/headline variants break typographic hierarchy ({len(display_matches)})"
                )
            for broll_rel in re.findall(r"['\"](broll/[A-Za-z0-9_./-]+\.mp4)['\"]", text):
                if not (REMOTION_STUDIO_DIR / "public" / broll_rel).is_file():
                    issues.append(f"{tsx.name}: missing public B-Roll file `{broll_rel}`")
    return issues


def _strip_code_fences(raw: str) -> str:
    txt = str(raw or "").strip()
    m = re.search(r"```(?:tsx|ts|typescript|jsx)?\s*\n(.*?)```", txt, re.DOTALL | re.IGNORECASE)
    if m:
        return m.group(1).strip()
    return txt


def _sanitize_tsx_deterministic(code: str) -> str:
    """Applies safe cleanups if LLM slipped minor forbidden syntax."""
    clean = code.replace("Math.random()", "0.5")
    clean = re.sub(r"<img\b", "<Img", clean)
    clean = re.sub(r"<video\b", "<OffthreadVideo", clean)
    return clean


def _surface_palette_expr(
    surface_mode: str, palette: dict[str, str]
) -> tuple[str, str, str, str, str]:
    """Returns (bg, ink, mutedInk, accent, ambientMode) for a scene's surface polarity."""
    dark_bg = palette.get("bg", "#06070B")
    if not dark_bg.startswith("#") or dark_bg.upper() in ("#F6F3EC", "#F8FAFC", "#FFFFFF"):
        dark_bg = "#0E1015"
    light_bg = palette.get("light_bg", "#F6F4EF")
    light_ink = palette.get("light_ink", "#111318")
    accent = palette.get("accent", "#3B82F6")
    dark_ink = "#F8FAFC"

    if surface_mode == "light":
        return light_bg, light_ink, "#475569", accent, "light"
    if surface_mode == "accent":
        return accent, "#FFFFFF", "rgba(255,255,255,0.88)", "#FFFFFF", "dark"
    if surface_mode == "media":
        return "#06070B", "#FFFFFF", "#D4D8E1", accent, "dark"
    return dark_bg, dark_ink, "#94A3B8", accent, "dark"


def _scene_bg_ink_accent(scene: FreeformScenePlan, palette: dict[str, str]) -> tuple[str, str, str]:
    """Computes surface bg, ink, and accent respecting contrast polarity."""
    bg, ink, _, accent, _ = _surface_palette_expr(scene.surface_mode, palette)
    payload = scene.kinetic_payload or {}
    if isinstance(payload.get("bg"), str) and str(payload["bg"]).startswith("#"):
        bg = str(payload["bg"])
    if isinstance(payload.get("ink"), str) and str(payload["ink"]).startswith("#"):
        ink = str(payload["ink"])
    return bg, ink, accent


def _synthesize_bespoke_scene_tsx(
    scene: FreeformScenePlan,
    scene_index: int,
    storyboard: FreeformStoryboard,
    *,
    music_file: str,
) -> str:
    """Deterministic Kinetic Engine synthesizer mapping each storyboard act to Remotion kinetic primitives."""
    comp_name = f"Scene{scene_index + 1:02d}"
    bg, ink, accent = _scene_bg_ink_accent(scene, storyboard.palette)
    payload = dict(scene.kinetic_payload or {})
    prim = str(scene.kinetic_primitive or "").strip() or "TrackingSnapResolve"
    has_broll = bool(scene.broll_asset and scene.broll_asset.media_file)
    broll_src = scene.broll_asset.media_file.replace("\\", "/") if scene.broll_asset else ""

    # Guard: KineticBrollOverlay requires verified B-Roll; fallback to high-contrast kinetic drop if absent
    if prim == "KineticBrollOverlay" and not has_broll:
        prim = "ZDepthSlamIn"

    if prim == "StaccatoBeatFlash":
        words = [str(w).strip() for w in (payload.get("words") or []) if str(w).strip()]
        if not words:
            words = [w for w in scene.headline.split() if w][:4] or ["БЫСТРЕЕ", "ЧИЩЕ", "ТОЧНЕЕ"]
        offsets = [int(x) for x in (payload.get("beat_offsets") or [])]
        return f"""import React from 'react';
import {{ BespokeSceneProps, StaccatoBeatFlash }} from '../../kit';

const WORDS: string[] = {json.dumps(words[:5], ensure_ascii=False)};
const BEAT_OFFSETS: number[] = {json.dumps(offsets)};

export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, fonts }}) => {{
  return (
    <StaccatoBeatFlash
      words={{WORDS}}
      beatOffsets={{BEAT_OFFSETS}}
      durationInFrames={{durationInFrames}}
      brandAccent={json.dumps(accent)}
      displayFont={{fonts.display}}
      accentFont={{fonts.accent}}
    />
  );
}};
"""

    if prim == "SlotMachineWordRoll":
        anchor = str(
            payload.get("anchor_word")
            or (scene.headline.split()[0] if scene.headline else "Скорость")
        ).strip()
        roll_words = [str(w).strip() for w in (payload.get("roll_words") or []) if str(w).strip()]
        if not roll_words:
            roll_words = ["секундах", "деталях", "тишине", "форме"]
        offsets = [int(x) for x in (payload.get("beat_offsets") or [])]
        return f"""import React from 'react';
import {{ BespokeSceneProps, SlotMachineWordRoll }} from '../../kit';

const ANCHOR_WORD = {json.dumps(anchor, ensure_ascii=False)};
const ROLL_WORDS: string[] = {json.dumps(roll_words[:5], ensure_ascii=False)};
const BEAT_OFFSETS: number[] = {json.dumps(offsets)};

export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, fonts }}) => {{
  return (
    <SlotMachineWordRoll
      anchorWord={{ANCHOR_WORD}}
      rollWords={{ROLL_WORDS}}
      beatOffsets={{BEAT_OFFSETS}}
      durationInFrames={{durationInFrames}}
      bg={json.dumps(bg)}
      ink={json.dumps(ink)}
      accent={json.dumps(accent)}
      displayFont={{fonts.display}}
      accentFont={{fonts.accent}}
    />
  );
}};
"""

    if prim == "WordKickSwap":
        phrase_a = str(payload.get("phrase_a") or scene.subline or "Прошлое требует усилий").strip()
        phrase_b = str(payload.get("phrase_b") or scene.headline).strip()
        swap_frame = int(payload.get("swap_frame") or max(14, int(scene.duration_frames * 0.45)))
        direction = str(payload.get("direction") or ("left" if scene_index % 2 == 0 else "up"))
        if direction not in ("left", "up"):
            direction = "left"
        acc_a = str(payload.get("accent_word_a") or "").strip()
        acc_b = str(payload.get("accent_word_b") or scene.accent_word or "").strip()
        return f"""import React from 'react';
import {{ BespokeSceneProps, WordKickSwap }} from '../../kit';

const PHRASE_A = {json.dumps(phrase_a, ensure_ascii=False)};
const PHRASE_B = {json.dumps(phrase_b, ensure_ascii=False)};
const ACCENT_A = {json.dumps(acc_a, ensure_ascii=False)};
const ACCENT_B = {json.dumps(acc_b, ensure_ascii=False)};

export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, fonts }}) => {{
  return (
    <WordKickSwap
      phraseA={{PHRASE_A}}
      phraseB={{PHRASE_B}}
      swapFrame={{{swap_frame}}}
      direction={json.dumps(direction)}
      durationInFrames={{durationInFrames}}
      bg={json.dumps(bg)}
      ink={json.dumps(ink)}
      accent={json.dumps(accent)}
      accentWordA={{ACCENT_A || undefined}}
      accentWordB={{ACCENT_B || undefined}}
      displayFont={{fonts.display}}
      accentFont={{fonts.accent}}
    />
  );
}};
"""

    if prim == "ZDepthFlyThrough":
        return f"""import React from 'react';
import {{ BespokeSceneProps, ZDepthFlyThrough }} from '../../kit';

const HEADLINE = {json.dumps(scene.headline, ensure_ascii=False)};
const ACCENT_WORD = {json.dumps(scene.accent_word, ensure_ascii=False)};

export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, fonts }}) => {{
  return (
    <ZDepthFlyThrough
      headline={{HEADLINE}}
      accentWord={{ACCENT_WORD || undefined}}
      durationInFrames={{durationInFrames}}
      bg={json.dumps(bg)}
      ink={json.dumps(ink)}
      accent={json.dumps(accent)}
      displayFont={{fonts.display}}
      accentFont={{fonts.accent}}
    />
  );
}};
"""

    if prim == "InlineObjectPop":
        left_text = str(
            payload.get("left_text") or (scene.headline.split()[0] if scene.headline else "Форма")
        ).strip()
        right_text = str(
            payload.get("right_text") or " ".join(scene.headline.split()[1:]) or "и ритм"
        ).strip()
        pop_frame = int(payload.get("pop_frame") or max(12, int(scene.duration_frames * 0.38)))
        req_kind = str(payload.get("object_kind") or ("broll" if has_broll else "icon")).strip()
        if req_kind == "broll" and not has_broll:
            req_kind = "icon"
        if req_kind not in ("icon", "badge", "broll"):
            req_kind = "icon"
        icon_name = str(payload.get("icon_name") or "sparkles").strip()
        badge_text = str(payload.get("badge_text") or "").strip()
        return f"""import React from 'react';
import {{ BespokeSceneProps, InlineObjectPop }} from '../../kit';

const LEFT_TEXT = {json.dumps(left_text, ensure_ascii=False)};
const RIGHT_TEXT = {json.dumps(right_text, ensure_ascii=False)};
const BADGE_TEXT = {json.dumps(badge_text, ensure_ascii=False)};
const BROLL_SRC = {json.dumps(broll_src, ensure_ascii=False)};

export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, fonts }}) => {{
  return (
    <InlineObjectPop
      leftText={{LEFT_TEXT}}
      rightText={{RIGHT_TEXT}}
      popFrame={{{pop_frame}}}
      objectKind={json.dumps(req_kind)}
      iconName={json.dumps(icon_name)}
      badgeText={{BADGE_TEXT || undefined}}
      brollSrc={{BROLL_SRC || undefined}}
      durationInFrames={{durationInFrames}}
      bg={json.dumps(bg)}
      ink={json.dumps(ink)}
      accent={json.dumps(accent)}
      displayFont={{fonts.display}}
      bodyFont={{fonts.body}}
    />
  );
}};
"""

    if prim == "KineticEchoStack":
        lines = [str(x).strip() for x in (payload.get("lines") or []) if str(x).strip()]
        if not lines:
            lines = ["СКОРОСТЬ", "ТОЧНОСТЬ", "КОНТРОЛЬ", "СВОБОДА"]
        offsets = [int(x) for x in (payload.get("beat_offsets") or [])]
        return f"""import React from 'react';
import {{ BespokeSceneProps, KineticEchoStack }} from '../../kit';

const LINES: string[] = {json.dumps(lines[:5], ensure_ascii=False)};
const BEAT_OFFSETS: number[] = {json.dumps(offsets)};

export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, fonts }}) => {{
  return (
    <KineticEchoStack
      lines={{LINES}}
      beatOffsets={{BEAT_OFFSETS}}
      durationInFrames={{durationInFrames}}
      bg={json.dumps(bg)}
      ink={json.dumps(ink)}
      accent={json.dumps(accent)}
      displayFont={{fonts.display}}
    />
  );
}};
"""

    if prim == "MaskedWipeInvert":
        dark_bg = storyboard.palette.get("bg", "#0B0D12")
        light_bg = storyboard.palette.get("light_bg", "#F6F4EF")
        light_ink = storyboard.palette.get("light_ink", "#111318")
        phrase_a = str(payload.get("phrase_a") or scene.subline or "Сложный путь").strip()
        phrase_b = str(payload.get("phrase_b") or scene.headline).strip()
        wipe_frame = int(payload.get("wipe_frame") or max(14, int(scene.duration_frames * 0.46)))
        direction = str(payload.get("direction") or "left")
        if direction not in ("left", "right", "up"):
            direction = "left"
        bg_a = str(payload.get("bg_a") or light_bg)
        ink_a = str(payload.get("ink_a") or light_ink)
        bg_b = str(payload.get("bg_b") or dark_bg)
        ink_b = str(payload.get("ink_b") or "#F8FAFC")
        acc_a = str(payload.get("accent_word_a") or "").strip()
        acc_b = str(payload.get("accent_word_b") or scene.accent_word or "").strip()
        return f"""import React from 'react';
import {{ BespokeSceneProps, MaskedWipeInvert }} from '../../kit';

const PHRASE_A = {json.dumps(phrase_a, ensure_ascii=False)};
const PHRASE_B = {json.dumps(phrase_b, ensure_ascii=False)};
const ACCENT_A = {json.dumps(acc_a, ensure_ascii=False)};
const ACCENT_B = {json.dumps(acc_b, ensure_ascii=False)};

export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, fonts }}) => {{
  return (
    <MaskedWipeInvert
      phraseA={{PHRASE_A}}
      phraseB={{PHRASE_B}}
      wipeFrame={{{wipe_frame}}}
      direction={json.dumps(direction)}
      durationInFrames={{durationInFrames}}
      bgA={json.dumps(bg_a)}
      inkA={json.dumps(ink_a)}
      bgB={json.dumps(bg_b)}
      inkB={json.dumps(ink_b)}
      accent={json.dumps(accent)}
      accentWordA={{ACCENT_A || undefined}}
      accentWordB={{ACCENT_B || undefined}}
      displayFont={{fonts.display}}
      accentFont={{fonts.accent}}
    />
  );
}};
"""

    if prim == "KineticBrollOverlay" and has_broll:
        layout = str(payload.get("layout") or "giant_center")
        if layout not in ("giant_center", "split_bands", "video_in_text"):
            layout = "giant_center"
        scrim_op = float(payload.get("scrim_opacity") or 0.58)
        return f"""import React from 'react';
import {{ BespokeSceneProps, KineticBrollOverlay }} from '../../kit';

const BROLL_SRC = {json.dumps(broll_src, ensure_ascii=False)};
const HEADLINE = {json.dumps(scene.headline, ensure_ascii=False)};
const ACCENT_WORD = {json.dumps(scene.accent_word, ensure_ascii=False)};
const SUBLINE = {json.dumps(scene.subline, ensure_ascii=False)};

export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, fonts }}) => {{
  return (
    <KineticBrollOverlay
      src={{BROLL_SRC}}
      headline={{HEADLINE}}
      accentWord={{ACCENT_WORD || undefined}}
      subline={{SUBLINE || undefined}}
      layout={json.dumps(layout)}
      scrimOpacity={{{scrim_op:.2f}}}
      durationInFrames={{durationInFrames}}
      accent={json.dumps(accent)}
      displayFont={{fonts.display}}
      bodyFont={{fonts.body}}
      accentFont={{fonts.accent}}
    />
  );
}};
"""

    if prim == "MetricCounterPunch":
        m_val = str(payload.get("value") or "99").strip()
        m_suf = str(payload.get("suffix") or "").strip()
        m_lbl = str(payload.get("label") or scene.headline).strip()
        return f"""import React from 'react';
import {{ BespokeSceneProps, MetricCounterPunch }} from '../../kit';

const METRIC_VALUE = {json.dumps(m_val, ensure_ascii=False)};
const METRIC_SUFFIX = {json.dumps(m_suf, ensure_ascii=False)};
const METRIC_LABEL = {json.dumps(m_lbl, ensure_ascii=False)};
const SUBLINE = {json.dumps(scene.subline, ensure_ascii=False)};

export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, fonts }}) => {{
  return (
    <MetricCounterPunch
      value={{METRIC_VALUE}}
      suffix={{METRIC_SUFFIX || undefined}}
      label={{METRIC_LABEL}}
      subline={{SUBLINE || undefined}}
      durationInFrames={{durationInFrames}}
      bg={json.dumps(bg)}
      ink={json.dumps(ink)}
      accent={json.dumps(accent)}
      displayFont={{fonts.display}}
      bodyFont={{fonts.body}}
    />
  );
}};
"""

    if prim == "ProductFrameTilt":
        m_src = str(payload.get("media_src") or "").replace("\\", "/").strip()
        m_kind = str(payload.get("media_kind") or "image").strip()
        if m_kind not in ("image", "video"):
            m_kind = "image"
        cap_pill = str(payload.get("caption_pill") or "").strip()
        return f"""import React from 'react';
import {{ BespokeSceneProps, ProductFrameTilt }} from '../../kit';

const MEDIA_SRC = {json.dumps(m_src, ensure_ascii=False)};
const HEADLINE = {json.dumps(scene.headline, ensure_ascii=False)};
const SUBLINE = {json.dumps(scene.subline, ensure_ascii=False)};
const ACCENT_WORD = {json.dumps(scene.accent_word, ensure_ascii=False)};
const CAPTION_PILL = {json.dumps(cap_pill, ensure_ascii=False)};

export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, fonts }}) => {{
  return (
    <ProductFrameTilt
      mediaSrc={{MEDIA_SRC || undefined}}
      mediaKind={json.dumps(m_kind)}
      headline={{HEADLINE}}
      subline={{SUBLINE || undefined}}
      accentWord={{ACCENT_WORD || undefined}}
      captionPill={{CAPTION_PILL || undefined}}
      durationInFrames={{durationInFrames}}
      bg={json.dumps(bg)}
      ink={json.dumps(ink)}
      accent={json.dumps(accent)}
      displayFont={{fonts.display}}
      bodyFont={{fonts.body}}
      accentFont={{fonts.accent}}
    />
  );
}};
"""

    if prim == "LogoLockupFinale":
        brand_title = str(payload.get("brand_title") or scene.headline).strip()
        cta_text = str(payload.get("cta_text") or scene.subline or "Запуск уже открыт").strip()
        logo_src = str(payload.get("logo_src") or "").replace("\\", "/").strip()
        entry_style = str(payload.get("entry_style") or "tracking")
        if entry_style not in ("slam", "tracking"):
            entry_style = "tracking"
        gap_f = int(payload.get("breath_gap_frames") or 9)
        return f"""import React from 'react';
import {{ BespokeSceneProps, LogoLockupFinale }} from '../../kit';

const BRAND_TITLE = {json.dumps(brand_title, ensure_ascii=False)};
const CTA_TEXT = {json.dumps(cta_text, ensure_ascii=False)};
const LOGO_SRC = {json.dumps(logo_src, ensure_ascii=False)};

export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, fonts }}) => {{
  return (
    <LogoLockupFinale
      brandTitle={{BRAND_TITLE}}
      ctaText={{CTA_TEXT}}
      logoSrc={{LOGO_SRC || undefined}}
      entryStyle={json.dumps(entry_style)}
      breathGapFrames={{{gap_f}}}
      durationInFrames={{durationInFrames}}
      bg={json.dumps(bg)}
      ink={json.dumps(ink)}
      accent={json.dumps(accent)}
      displayFont={{fonts.display}}
      bodyFont={{fonts.body}}
      accentFont={{fonts.accent}}
    />
  );
}};
"""

    if prim == "PunchLockupFinale":
        brand_title = str(payload.get("brand_title") or scene.headline).strip()
        cta_text = str(payload.get("cta_text") or scene.subline or "Запуск уже открыт").strip()
        entry_style = str(payload.get("entry_style") or "slam")
        if entry_style not in ("slam", "tracking"):
            entry_style = "slam"
        gap_f = int(payload.get("breath_gap_frames") or 9)
        return f"""import React from 'react';
import {{ BespokeSceneProps, PunchLockupFinale }} from '../../kit';

const BRAND_TITLE = {json.dumps(brand_title, ensure_ascii=False)};
const CTA_TEXT = {json.dumps(cta_text, ensure_ascii=False)};

export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, fonts }}) => {{
  return (
    <PunchLockupFinale
      brandTitle={{BRAND_TITLE}}
      ctaText={{CTA_TEXT}}
      entryStyle={json.dumps(entry_style)}
      breathGapFrames={{{gap_f}}}
      durationInFrames={{durationInFrames}}
      bg={json.dumps(bg)}
      ink={json.dumps(ink)}
      accent={json.dumps(accent)}
      displayFont={{fonts.display}}
      bodyFont={{fonts.body}}
      accentFont={{fonts.accent}}
    />
  );
}};
"""

    if prim == "ZDepthSlamIn":
        return f"""import React from 'react';
import {{ BespokeSceneProps, ZDepthSlamIn }} from '../../kit';

const HEADLINE = {json.dumps(scene.headline, ensure_ascii=False)};
const SUBLINE = {json.dumps(scene.subline, ensure_ascii=False)};
const ACCENT_WORD = {json.dumps(scene.accent_word, ensure_ascii=False)};

export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, fonts }}) => {{
  return (
    <ZDepthSlamIn
      headline={{HEADLINE}}
      subline={{SUBLINE || undefined}}
      accentWord={{ACCENT_WORD || undefined}}
      durationInFrames={{durationInFrames}}
      bg={json.dumps(bg)}
      ink={json.dumps(ink)}
      accent={json.dumps(accent)}
      displayFont={{fonts.display}}
      bodyFont={{fonts.body}}
      accentFont={{fonts.accent}}
    />
  );
}};
"""

    # TrackingSnapResolve & clean editorial default
    return f"""import React from 'react';
import {{ BespokeSceneProps, TrackingSnapResolve }} from '../../kit';

const HEADLINE = {json.dumps(scene.headline, ensure_ascii=False)};
const SUBLINE = {json.dumps(scene.subline, ensure_ascii=False)};
const ACCENT_WORD = {json.dumps(scene.accent_word, ensure_ascii=False)};

export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, fonts }}) => {{
  return (
    <TrackingSnapResolve
      headline={{HEADLINE}}
      subline={{SUBLINE || undefined}}
      accentWord={{ACCENT_WORD || undefined}}
      durationInFrames={{durationInFrames}}
      bg={json.dumps(bg)}
      ink={json.dumps(ink)}
      accent={json.dumps(accent)}
      displayFont={{fonts.display}}
      bodyFont={{fonts.body}}
      accentFont={{fonts.accent}}
    />
  );
}};
"""


def _build_composition_tsx(
    storyboard: FreeformStoryboard,
    audio_cues: list[BespokeAudioCue],
    music_file: str,
    font_faces: list[FontFaceSpec],
    font_families: dict[str, str],
    *,
    fps: int = 30,
    voiceover_file: str = "",
    voiceover_duration_sec: float = 0.0,
) -> str:
    imports = "\n".join(
        f"import {{ Scene{i + 1:02d} }} from './Scene{i + 1:02d}';"
        for i in range(len(storyboard.scenes))
    )
    font_css_chunks: list[str] = []
    for ff in font_faces:
        u_range = f" unicode-range: {ff.unicodeRange};" if ff.unicodeRange else ""
        font_css_chunks.append(
            f"@font-face {{ font-family: '{ff.family}'; font-weight: {ff.weight}; font-style: {ff.style}; "
            f"src: url('${{staticFile({json.dumps(ff.file)})}}') format('woff2'); font-display: block;{u_range} }}"
        )
    font_css_template = "`\n" + "\n".join(font_css_chunks) + "\n`"

    fonts_obj = {
        "display": font_families.get("display_family") or "Inter, sans-serif",
        "body": font_families.get("body_family") or "Inter, sans-serif",
        "accent": font_families.get("accent_family") or "Georgia, serif",
        "mono": font_families.get("mono_family") or "monospace",
    }

    scene_blocks: list[str] = []
    for idx, sc in enumerate(storyboard.scenes):
        comp_name = f"Scene{idx + 1:02d}"
        local_beats = [
            b - sc.start_frame
            for b in storyboard.beat_frames
            if sc.start_frame <= b <= sc.start_frame + sc.duration_frames
        ]
        trans = sc.transition_in
        scene_blocks.append(
            f"""      <Sequence from={{{sc.start_frame}}} durationInFrames={{{sc.duration_frames}}}>
        <SceneTransitionWrapper kind={json.dumps(trans)} sceneDurationFrames={{{sc.duration_frames}}}>
          <{comp_name}
            durationInFrames={{{sc.duration_frames}}}
            beatFrames={{{json.dumps(local_beats)}}}
            palette={{PALETTE}}
            fonts={{FONTS}}
          />
        </SceneTransitionWrapper>
      </Sequence>"""
        )

    sfx_blocks: list[str] = []
    for cue in audio_cues:
        sfx_blocks.append(
            f"""      <Sequence from={{{cue.from_frame}}} durationInFrames={{{cue.duration_frames}}}>
        <Audio src={{staticFile({json.dumps(cue.file.replace(chr(92), "/"))})}} volume={{{cue.volume:.3f}}} />
      </Sequence>"""
        )

    music_start_frame = max(0, int(round(storyboard.best_start_sec * fps)))
    fade_in_f = max(8, int(round(0.5 * fps)))
    fade_out_f = max(24, int(round(1.5 * fps)))
    gap_start = storyboard.breath_gap_start_frame
    gap_end = storyboard.breath_gap_end_frame
    total_f = storyboard.total_frames
    clean_vo = str(voiceover_file or "").replace("\\", "/").strip()
    vo_end_frame = (
        min(total_f, max(30, int(round(voiceover_duration_sec * fps)) + 8))
        if (clean_vo and voiceover_duration_sec > 0.1)
        else total_f
    )
    vo_seq_block = (
        f"""      <Sequence from={{8}} durationInFrames={{{max(24, total_f - 8)}}}>
        <Audio src={{staticFile({json.dumps(clean_vo)})}} volume={{0.95}} />
      </Sequence>"""
        if clean_vo
        else ""
    )

    return f"""import React from 'react';
import {{ AbsoluteFill, Audio, Sequence, interpolate, staticFile }} from 'remotion';
import {{ SceneTransitionWrapper }} from '../../kit';
{imports}

const PALETTE = {{
  bg: {json.dumps(storyboard.palette.get("bg", "#06070B"))},
  primary: {json.dumps(storyboard.palette.get("primary", "#1E293B"))},
  secondary: {json.dumps(storyboard.palette.get("secondary", "#0F172A"))},
  accent: {json.dumps(storyboard.palette.get("accent", "#3B82F6"))},
  ink: {json.dumps(storyboard.palette.get("ink", "#F8FAFC"))},
}};

const FONTS = {json.dumps(fonts_obj, ensure_ascii=False)};
const MUSIC_FILE = {json.dumps(music_file.replace(chr(92), "/"))};
const TOTAL_FRAMES = {total_f};
const FADE_IN_FRAMES = {fade_in_f};
const FADE_OUT_FRAMES = {fade_out_f};
const BREATH_START = {gap_start};
const BREATH_END = {gap_end};
const HAS_VOICEOVER = {json.dumps(bool(clean_vo))};
const VOICEOVER_END = {vo_end_frame};

export const BespokeComposition: React.FC = () => {{
  const fontCss = {font_css_template};

  const musicVolume = (f: number): number => {{
    const base = 0.45;
    const inEnv = interpolate(f, [0, FADE_IN_FRAMES], [0, 1], {{
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    }});
    const outEnv = interpolate(f, [Math.max(0, TOTAL_FRAMES - FADE_OUT_FRAMES), TOTAL_FRAMES], [1, 0], {{
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    }});
    let gapMult = 1.0;
    if (BREATH_END > BREATH_START && f >= BREATH_START - 2 && f <= BREATH_END + 2) {{
      gapMult = interpolate(
        f,
        [BREATH_START - 2, BREATH_START + 2, BREATH_END - 2, BREATH_END + 2],
        [1.0, 0.126, 0.126, 1.0],
        {{ extrapolateLeft: 'clamp', extrapolateRight: 'clamp' }}
      );
    }}
    let voDuck = 1.0;
    if (HAS_VOICEOVER && f >= 6 && f <= VOICEOVER_END + 10) {{
      voDuck = interpolate(
        f,
        [6, 12, VOICEOVER_END, VOICEOVER_END + 10],
        [1.0, 0.28, 0.28, 1.0],
        {{ extrapolateLeft: 'clamp', extrapolateRight: 'clamp' }}
      );
    }}
    return base * inEnv * outEnv * gapMult * voDuck;
  }};

  return (
    <AbsoluteFill style={{{{ backgroundColor: PALETTE.bg }}}}>
      <style>{{fontCss}}</style>
      <Audio src={{staticFile(MUSIC_FILE)}} startFrom={{{music_start_frame}}} volume={{musicVolume}} />
{vo_seq_block}
{chr(10).join(sfx_blocks)}
{chr(10).join(scene_blocks)}
    </AbsoluteFill>
  );
}};
"""


def _build_index_ts(storyboard: FreeformStoryboard, *, width: int, height: int, fps: int) -> str:
    return f"""import React from 'react';
import {{ Composition, registerRoot }} from 'remotion';
import {{ BespokeComposition }} from './Composition';

export const BespokeRoot: React.FC = () => {{
  return React.createElement(Composition, {{
    id: 'BespokeLaunch',
    component: BespokeComposition,
    durationInFrames: {storyboard.total_frames},
    fps: {fps},
    width: {width},
    height: {height},
  }});
}};

registerRoot(BespokeRoot);
"""


def _run_tsc() -> tuple[int, str]:
    proc = subprocess.run(
        _tsc_cmd(),
        cwd=str(REMOTION_STUDIO_DIR),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120.0,
    )
    out = "\n".join([proc.stdout or "", proc.stderr or ""]).strip()
    return proc.returncode, out


async def compile_and_self_heal_tsc(
    job_dir: Path,
    storyboard: FreeformStoryboard,
    *,
    music_file: str,
    max_attempts: int = 3,
) -> tuple[bool, int, str]:
    """Runs `npx tsc --noEmit` and self-heals failing generated files up to max_attempts times."""
    rel_prefix = f"src/generated/{job_dir.name}/"
    attempts = 0

    for attempt in range(1, max_attempts + 1):
        attempts = attempt
        rc, out = _run_tsc()
        if rc == 0:
            return True, attempts, ""

        # Parse TS errors referencing files inside this job_dir
        job_errors: dict[str, list[str]] = {}
        for line in out.splitlines():
            norm_l = line.replace("\\", "/")
            if rel_prefix in norm_l:
                after = norm_l.split(rel_prefix, 1)[1]
                fname = after.split("(", 1)[0].strip()
                job_errors.setdefault(fname, []).append(line)

        if not job_errors:
            return False, attempts, out

        # Attempt LLM TS error repair for failing files; fallback to deterministic code if final attempt
        for fname, err_lines in job_errors.items():
            fpath = job_dir / fname
            if not fpath.is_file():
                continue
            healed = False
            if attempt < max_attempts and os.getenv("KNOWLY_OFFLINE") != "1":
                try:
                    from app.ai_router import get_ai_router

                    router = get_ai_router()
                    current_src = fpath.read_text(encoding="utf-8")
                    raw = await router.chat_or_code(
                        prompt=(
                            f"Fix ONLY the TypeScript compilation errors in `{fname}`.\n"
                            f"Errors:\n{chr(10).join(err_lines[:12])}\n\n"
                            f"Current file:\n```tsx\n{current_src}\n```\n"
                            "Return ONLY the fixed complete file contents."
                        ),
                        system_prompt="Fix TypeScript strict errors cleanly without adding banned patterns (no Math.random, no @keyframes, no raw <img>/<video>).",
                        role="reasoning_code",
                        max_tokens=2800,
                    )
                    fixed = _sanitize_tsx_deterministic(_strip_code_fences(raw))
                    if "export const " in fixed and len(fixed) > 100:
                        fpath.write_text(fixed, encoding="utf-8")
                        if lint_generated_tsx(job_dir):
                            healed = False
                        else:
                            healed = True
                except Exception as exc:
                    _log.debug("LLM tsc heal skipped on %s: %s", fname, exc)

            if not healed and fname.startswith("Scene") and fname.endswith(".tsx"):
                # Safe deterministic fallback ensures strict TS compile passes cleanly
                m = re.match(r"Scene(\d+)\.tsx", fname)
                s_idx = int(m.group(1)) - 1 if m else 0
                if 0 <= s_idx < len(storyboard.scenes):
                    fb_code = _synthesize_bespoke_scene_tsx(
                        storyboard.scenes[s_idx],
                        s_idx,
                        storyboard,
                        music_file=music_file,
                    )
                    fpath.write_text(fb_code, encoding="utf-8")

    rc, out = _run_tsc()
    return rc == 0, attempts + 1, out


async def patch_scene_tsx(
    job_dir: Path,
    scene_index_1_based: int,
    issue_instruction: str,
    storyboard: FreeformStoryboard,
    *,
    music_file: str,
) -> bool:
    """Patches a specific SceneXX.tsx based on Vision/Motion QA feedback and re-verifies lint + tsc."""
    s_idx = scene_index_1_based - 1
    if 0 <= s_idx < len(storyboard.scenes) and storyboard.scenes[s_idx].kinetic_primitive:
        # Kinetic scenes map deterministically to kit/kinetic primitives; never let LLM mutate props/colors.
        return False

    fname = f"Scene{scene_index_1_based:02d}.tsx"
    fpath = job_dir / fname
    if not fpath.is_file():
        return False

    cur = fpath.read_text(encoding="utf-8")
    if os.getenv("KNOWLY_OFFLINE") == "1":
        return False

    try:
        from app.ai_router import get_ai_router

        router = get_ai_router()
        raw = await router.chat_or_code(
            prompt=(
                f"Modify `{fname}` to fix this Visual/Motion QA issue: {issue_instruction}\n"
                "Keep all studio motion kit imports and strict TypeScript types.\n"
                "NEVER invent or alter BROLL_SRC file paths — keep all existing `broll/...` strings verbatim.\n"
                f"Current file:\n```tsx\n{cur}\n```\nReturn ONLY updated TSX code."
            ),
            system_prompt="You are a Remotion Motion QA fixer. Output ONLY compiling TSX code.",
            role="reasoning_code",
            max_tokens=2600,
        )
        patched = _sanitize_tsx_deterministic(_strip_code_fences(raw))
        orig_brolls = set(re.findall(r"['\"](broll/[A-Za-z0-9_./-]+\.mp4)['\"]", cur))
        new_brolls = set(re.findall(r"['\"](broll/[A-Za-z0-9_./-]+\.mp4)['\"]", patched))
        if not new_brolls.issubset(orig_brolls):
            _log.warning(
                "Rejected LLM patch on %s attempting to invent B-Roll path %s",
                fname,
                new_brolls - orig_brolls,
            )
            return False
        if f"export const Scene{scene_index_1_based:02d}" in patched:
            fpath.write_text(patched, encoding="utf-8")
            lint_issues = lint_generated_tsx(job_dir)
            if lint_issues:
                s_idx = scene_index_1_based - 1
                if 0 <= s_idx < len(storyboard.scenes):
                    fpath.write_text(
                        _synthesize_bespoke_scene_tsx(
                            storyboard.scenes[s_idx], s_idx, storyboard, music_file=music_file
                        ),
                        encoding="utf-8",
                    )
            ok, _, _ = await compile_and_self_heal_tsc(
                job_dir, storyboard, music_file=music_file, max_attempts=2
            )
            return ok
    except Exception as exc:
        _log.debug("patch_scene_tsx failed on %s: %s", fname, exc)
    return False


def cleanup_stale_generated_dirs(keep_job_id: str = "", max_age_hours: float = 2.0) -> int:
    """Removes old src/generated/<job> dirs so broken leftover files never break tsc --noEmit."""
    import shutil
    import time

    if not GENERATED_ROOT_DIR.is_dir():
        return 0
    cutoff = time.time() - max(0.05, max_age_hours) * 3600.0
    removed = 0
    for child in GENERATED_ROOT_DIR.iterdir():
        if not child.is_dir():
            continue
        if keep_job_id and child.name == keep_job_id:
            continue
        try:
            if child.stat().st_mtime < cutoff:
                shutil.rmtree(child, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed


async def apply_deterministic_kinetic_qa_fix(
    job_dir: Path,
    scene_index_1_based: int,
    issue_text: str,
    storyboard: FreeformStoryboard,
    *,
    shorter_headline: str = "",
    music_file: str = "",
    replacement_broll: BrollAssetSpec | None = None,
) -> bool:
    """Deterministically repairs clipped copy, low contrast, or B-Roll on a storyboard scene & re-synthesizes TSX."""
    s_idx = scene_index_1_based - 1
    if not (0 <= s_idx < len(storyboard.scenes)):
        return False

    sc = storyboard.scenes[s_idx]
    low = str(issue_text or "").lower()
    changed = False

    if replacement_broll is not None:
        sc.broll_asset = replacement_broll
        if not sc.broll_mode or sc.broll_mode == "none":
            sc.broll_mode = "full_bleed"
        changed = True

    if shorter_headline and shorter_headline.strip():
        sc.headline = tighten_headline(shorter_headline.strip(), max_words=4)
        changed = True
    elif any(
        k in low for k in ("clip", "cut", "trunc", "long", "overlap", "обреза", "длин", "перекры")
    ):
        if len(sc.headline.split()) > 3:
            sc.headline = tighten_headline(sc.headline, max_words=3)
            changed = True
        if sc.subline and len(sc.subline.split()) > 4:
            sc.subline = tighten_headline(sc.subline, max_words=4)
            changed = True

    if any(
        k in low
        for k in ("contrast", "unreadable", "dim", "dark ink", "контраст", "нечита", "темн")
    ):
        if sc.kinetic_primitive == "KineticBrollOverlay":
            sc.kinetic_payload["scrim_opacity"] = 0.74
            changed = True
        elif sc.surface_mode == "accent":
            sc.surface_mode = "dark"
            sc.kinetic_payload.pop("bg", None)
            sc.kinetic_payload.pop("ink", None)
            changed = True

    if not changed:
        return False

    fpath = job_dir / f"Scene{scene_index_1_based:02d}.tsx"
    code = _synthesize_bespoke_scene_tsx(sc, s_idx, storyboard, music_file=music_file)
    fpath.write_text(code, encoding="utf-8")
    if lint_generated_tsx(job_dir):
        return False
    ok, _, _ = await compile_and_self_heal_tsc(
        job_dir, storyboard, music_file=music_file, max_attempts=2
    )
    return ok


async def generate_bespoke_job_code(
    storyboard: FreeformStoryboard,
    audio_cues: list[BespokeAudioCue],
    music_file: str,
    font_faces: list[FontFaceSpec],
    font_families: dict[str, str],
    *,
    width: int = 1920,
    height: int = 1080,
    fps: int = 30,
    aspect_ratio: str = "16:9",
    voiceover_file: str = "",
    voiceover_duration_sec: float = 0.0,
    user_logo_file: str = "",
    user_ui_media_file: str = "",
    user_ui_media_kind: str = "",
) -> BespokeRenderManifest:
    """Stage 3: generates bespoke Scene01..SceneNN.tsx + Composition.tsx + index.ts and heals TS."""
    cleanup_stale_generated_dirs(keep_job_id=storyboard.job_id)
    job_dir = GENERATED_ROOT_DIR / storyboard.job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    for old_tsx in job_dir.glob("Scene*.tsx"):
        old_tsx.unlink(missing_ok=True)

    broll_assets = []
    for idx, sc in enumerate(storyboard.scenes):
        if sc.broll_asset:
            broll_assets.append(sc.broll_asset)
        code = _synthesize_bespoke_scene_tsx(sc, idx, storyboard, music_file=music_file)
        scene_path = job_dir / f"Scene{idx + 1:02d}.tsx"
        scene_path.write_text(code, encoding="utf-8")

    comp_tsx = _build_composition_tsx(
        storyboard,
        audio_cues,
        music_file,
        font_faces,
        font_families,
        fps=fps,
        voiceover_file=voiceover_file,
        voiceover_duration_sec=voiceover_duration_sec,
    )
    (job_dir / "Composition.tsx").write_text(comp_tsx, encoding="utf-8")
    index_ts = _build_index_ts(storyboard, width=width, height=height, fps=fps)
    (job_dir / "index.ts").write_text(index_ts, encoding="utf-8")

    lint_warnings = lint_generated_tsx(job_dir)
    ok, tsc_attempts, tsc_out = await compile_and_self_heal_tsc(
        job_dir, storyboard, music_file=music_file, max_attempts=3
    )
    if not ok:
        raise RuntimeError(f"Generated bespoke TSX failed TypeScript check:\n{tsc_out[-1200:]}")

    entry_rel = f"src/generated/{storyboard.job_id}/index.ts"
    return BespokeRenderManifest(
        job_id=storyboard.job_id,
        generated_dir=str(job_dir),
        entry_point=entry_rel,
        composition_id="BespokeLaunch",
        aspect_ratio=aspect_ratio,  # type: ignore[arg-type]
        width=width,
        height=height,
        fps=fps,
        total_frames=storyboard.total_frames,
        music_file=music_file,
        music_volume=0.45,
        best_start_sec=storyboard.best_start_sec,
        storyboard=storyboard,
        audio_cues=audio_cues,
        broll_assets=broll_assets,
        voiceover_file=voiceover_file,
        voiceover_duration_sec=voiceover_duration_sec,
        user_logo_file=user_logo_file,
        user_ui_media_file=user_ui_media_file,
        user_ui_media_kind=user_ui_media_kind,  # type: ignore[arg-type]
        tsc_attempts=tsc_attempts,
        lint_warnings=lint_warnings,
    )
