"""app/video_agent/scene_coder.py - Stage 3 BespokeSceneCoder, static TSX linter & tsc self-heal loop."""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from pathlib import Path

from pydantic import BaseModel, Field

from app.video_agent.schemas import (
    BespokeAudioCue,
    BespokeRenderManifest,
    FontFaceSpec,
    FreeformScenePlan,
    FreeformStoryboard,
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
        ):
            issues.append(
                f"{tsx.name}: missing frame-driven motion hook (useCurrentFrame/useGsapTimeline)"
            )
        if tsx.name.startswith("Scene"):
            display_matches = re.findall(r"variant\s*[:=]\s*['\"](?:display|headline)['\"]", text)
            if len(display_matches) > 1:
                issues.append(
                    f"{tsx.name}: >1 display/headline variants break typographic hierarchy ({len(display_matches)})"
                )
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


def _synthesize_bespoke_scene_tsx(
    scene: FreeformScenePlan,
    scene_index: int,
    storyboard: FreeformStoryboard,
    *,
    music_file: str,
) -> str:
    """Deterministic multi-archetype bespoke TSX generator using Studio Motion Kit + GSAP + Lucide + Paths."""
    comp_name = f"Scene{scene_index + 1:02d}"
    bg, ink, muted_ink, accent, amb_mode = _surface_palette_expr(
        scene.surface_mode, storyboard.palette
    )
    has_broll = bool(scene.broll_asset and scene.broll_asset.media_file)
    broll_src = scene.broll_asset.media_file if scene.broll_asset else ""
    broll_mode = scene.broll_mode if has_broll else "none"

    hl_json = json.dumps(scene.headline, ensure_ascii=False)
    acc_json = json.dumps(scene.accent_word, ensure_ascii=False)
    sub_json = json.dumps(scene.subline, ensure_ascii=False)
    kicker_json = json.dumps(scene.kicker, ensure_ascii=False)
    bullets_json = json.dumps(scene.bullets[:3], ensure_ascii=False)
    snippet_json = json.dumps(scene.ui_snippet[:5], ensure_ascii=False)
    broll_json = json.dumps(broll_src, ensure_ascii=False)
    music_json = json.dumps(music_file, ensure_ascii=False)
    beats_json = json.dumps(
        [
            b - scene.start_frame
            for b in storyboard.beat_frames
            if scene.start_frame <= b <= scene.start_frame + scene.duration_frames
        ]
    )

    # Pick distinctly different layout implementation based on archetype / broll_mode / scene index
    if broll_mode == "full_bleed" and has_broll:
        return f"""import React from 'react';
import {{ AbsoluteFill, interpolate, useCurrentFrame }} from 'remotion';
import {{
  BespokeSceneProps,
  CinematicBroll,
  CleanStageCamera,
  EditorialType,
  useGsapTimeline,
}} from '../../kit';

const HEADLINE = {hl_json};
const ACCENT_WORD = {acc_json};
const SUBLINE = {sub_json};
const BROLL_SRC = {broll_json};

export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, fonts }}) => {{
  const frame = useCurrentFrame();
  const rootRef = useGsapTimeline((tl) => {{
    tl.fromTo('.broll-bar', {{ scaleX: 0 }}, {{ scaleX: 1, duration: 0.45, ease: 'power3.out' }}, 0.05);
    tl.fromTo('.broll-sub', {{ y: 18, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.45, ease: 'power2.out' }}, 0.18);
  }}, []);

  const lineShift = interpolate(frame, [0, durationInFrames], [0, -14], {{
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  }});

  return (
    <AbsoluteFill ref={{rootRef}} style={{{{ backgroundColor: '#06070B', overflow: 'hidden' }}}}>
      <CinematicBroll
        src={{BROLL_SRC}}
        mode="full_bleed"
        sceneDurationFrames={{durationInFrames}}
        zoomFrom={{1.0}}
        zoomTo={{1.09}}
        scrimOpacity={{0.58}}
        scrimDirection="bottom"
      />
      <CleanStageCamera
        durationFrames={{durationInFrames}}
        phases={{[
          {{ at: 0, x: -10, y: 14, scale: 0.98 }},
          {{ at: 0.5, x: 0, y: 0, scale: 1.0 }},
          {{ at: 1, x: 8, y: -10, scale: 1.02 }},
        ]}}
      >
        <AbsoluteFill
          style={{{{
            padding: '72px 96px',
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'flex-end',
            alignItems: 'flex-start',
            transform: `translate3d(0, ${{lineShift.toFixed(1)}}px, 0)`,
          }}}}
        >
          <div
            className="broll-bar"
            style={{{{
              width: 84,
              height: 4,
              borderRadius: 2,
              backgroundColor: {json.dumps(accent)},
              marginBottom: 18,
              transformOrigin: 'left center',
            }}}}
          />
          <EditorialType
            text={{HEADLINE}}
            variant="display"
            color="#FFFFFF"
            accentWord={{ACCENT_WORD}}
            accentColor={json.dumps(accent)}
            fontFamily={{fonts.display}}
            accentFontFamily={{fonts.accent}}
            align="left"
            maxWidthPx={{1340}}
            animation="mask_rise"
            durationFrames={{24}}
          />
          {{SUBLINE ? (
            <div className="broll-sub">
              <EditorialType
                text={{SUBLINE}}
                variant="subline"
                color="rgba(248, 250, 252, 0.88)"
                fontFamily={{fonts.body}}
                align="left"
                maxWidthPx={{1080}}
                animation="word_spotlight"
                delayFrames={{8}}
                durationFrames={{20}}
              />
            </div>
          ) : null}}
        </AbsoluteFill>
      </CleanStageCamera>
    </AbsoluteFill>
  );
}};
"""

    if broll_mode == "split_frame" and has_broll:
        split_side = "right" if scene_index % 2 == 0 else "left"
        text_side_style = (
            "left: 80, right: '52%'" if split_side == "right" else "left: '52%', right: 80"
        )
        return f"""import React from 'react';
import {{ AbsoluteFill, interpolate, useCurrentFrame }} from 'remotion';
import {{ Sparkles, CheckCircle2 }} from 'lucide-react';
import {{
  AmbientLightMesh,
  BespokeSceneProps,
  CinematicBroll,
  CleanStageCamera,
  EditorialType,
  useGsapTimeline,
}} from '../../kit';

const HEADLINE = {hl_json};
const ACCENT_WORD = {acc_json};
const SUBLINE = {sub_json};
const BULLETS: string[] = {bullets_json};
const BROLL_SRC = {broll_json};
const BEAT_FRAMES: number[] = {beats_json};

export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, palette, fonts }}) => {{
  const frame = useCurrentFrame();
  const rootRef = useGsapTimeline((tl) => {{
    tl.fromTo(
      '.split-bullet',
      {{ x: -24, opacity: 0 }},
      {{ x: 0, opacity: 1, stagger: 0.12, duration: 0.4, ease: 'power3.out' }},
      0.16
    );
  }}, []);

  const panelSlide = interpolate(frame, [0, 18], [28, 0], {{
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  }});

  return (
    <AbsoluteFill ref={{rootRef}} style={{{{ backgroundColor: {json.dumps(bg)}, overflow: 'hidden' }}}}>
      <AmbientLightMesh
        palette={{{{ ...palette, bg: {json.dumps(bg)}, ink: {json.dumps(ink)}, accent: {json.dumps(accent)} }}}}
        mode={json.dumps(amb_mode)}
        showGrid={{true}}
        musicFile={music_json}
        beatFrames={{BEAT_FRAMES}}
        intensity={{0.8}}
      />
      <CinematicBroll
        src={{BROLL_SRC}}
        mode="split_frame"
        splitSide={json.dumps(split_side)}
        sceneDurationFrames={{durationInFrames}}
        zoomFrom={{1.01}}
        zoomTo={{1.08}}
        scrimOpacity={{0.24}}
        scrimDirection="radial"
        borderRadius={{26}}
      />
      <CleanStageCamera
        durationFrames={{durationInFrames}}
        phases={{[
          {{ at: 0, y: 12, scale: 0.985 }},
          {{ at: 0.5, y: 0, scale: 1.0 }},
          {{ at: 1, y: -8, scale: 1.02 }},
        ]}}
      >
        <div
          style={{{{
            position: 'absolute',
            top: 72,
            bottom: 72,
            {text_side_style},
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
            transform: `translate3d(0, ${{panelSlide.toFixed(1)}}px, 0)`,
          }}}}
        >
          <div style={{{{ display: 'inline-flex', alignItems: 'center', gap: 10, marginBottom: 14, color: {json.dumps(accent)} }}}}>
            <Sparkles size={{24}} strokeWidth={{2.2}} />
          </div>
          <EditorialType
            text={{HEADLINE}}
            variant="headline"
            color={json.dumps(ink)}
            accentWord={{ACCENT_WORD}}
            accentColor={json.dumps(accent)}
            fontFamily={{fonts.display}}
            accentFontFamily={{fonts.accent}}
            align="left"
            maxWidthPx={{760}}
            animation="focus_blur"
            durationFrames={{22}}
          />
          {{SUBLINE ? (
            <EditorialType
              text={{SUBLINE}}
              variant="subline"
              color={json.dumps(muted_ink)}
              fontFamily={{fonts.body}}
              align="left"
              maxWidthPx={{740}}
              animation="mask_rise"
              delayFrames={{6}}
              durationFrames={{18}}
            />
          ) : null}}
          <div style={{{{ display: 'flex', flexDirection: 'column', gap: 14, marginTop: 18 }}}}>
            {{BULLETS.map((b, i) => (
              <div
                key={{i}}
                className="split-bullet"
                style={{{{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 12,
                  padding: '14px 20px',
                  borderRadius: 14,
                  backgroundColor: {json.dumps("rgba(255,255,255,0.06)" if amb_mode == "dark" else "rgba(15,23,42,0.05)")},
                  border: `1px solid {("rgba(255,255,255,0.12)" if amb_mode == "dark" else "rgba(15,23,42,0.1)")}`,
                  fontFamily: fonts.body,
                  fontSize: 28,
                  fontWeight: 500,
                  color: {json.dumps(ink)},
                }}}}
              >
                <CheckCircle2 size={{22}} color={json.dumps(accent)} />
                <span>{{b}}</span>
              </div>
            ))}}
          </div>
        </div>
      </CleanStageCamera>
    </AbsoluteFill>
  );
}};
"""

    if broll_mode == "cinema_frame" and has_broll:
        return f"""import React from 'react';
import {{ AbsoluteFill, interpolate, useCurrentFrame }} from 'remotion';
import {{
  AmbientLightMesh,
  BespokeSceneProps,
  CinematicBroll,
  CleanStageCamera,
  EditorialType,
}} from '../../kit';

const HEADLINE = {hl_json};
const ACCENT_WORD = {acc_json};
const SUBLINE = {sub_json};
const BROLL_SRC = {broll_json};

export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, palette, fonts }}) => {{
  const frame = useCurrentFrame();
  const rise = interpolate(frame, [0, 20], [22, 0], {{
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  }});

  return (
    <AbsoluteFill style={{{{ backgroundColor: {json.dumps(bg)}, overflow: 'hidden' }}}}>
      <AmbientLightMesh
        palette={{{{ ...palette, bg: {json.dumps(bg)}, ink: {json.dumps(ink)}, accent: {json.dumps(accent)} }}}}
        mode={json.dumps(amb_mode)}
        musicFile={music_json}
        intensity={{0.75}}
      />
      <CleanStageCamera
        durationFrames={{durationInFrames}}
        phases={{[
          {{ at: 0, scale: 0.96, y: 10 }},
          {{ at: 0.55, scale: 1.0, y: 0 }},
          {{ at: 1, scale: 1.03, y: -6 }},
        ]}}
      >
        <CinematicBroll
          src={{BROLL_SRC}}
          mode="cinema_frame"
          sceneDurationFrames={{durationInFrames}}
          zoomFrom={{1.0}}
          zoomTo={{1.07}}
          scrimOpacity={{0.52}}
          scrimDirection="bottom"
          borderRadius={{28}}
        />
        <AbsoluteFill
          style={{{{
            padding: '10% 11%',
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'flex-end',
            transform: `translate3d(0, ${{rise.toFixed(1)}}px, 0)`,
          }}}}
        >
          <EditorialType
            text={{HEADLINE}}
            variant="headline"
            color="#FFFFFF"
            accentWord={{ACCENT_WORD}}
            accentColor={json.dumps(accent)}
            fontFamily={{fonts.display}}
            accentFontFamily={{fonts.accent}}
            align="left"
            maxWidthPx={{1180}}
            animation="mask_rise"
            durationFrames={{22}}
          />
          {{SUBLINE ? (
            <EditorialType
              text={{SUBLINE}}
              variant="subline"
              color="rgba(248, 250, 252, 0.88)"
              fontFamily={{fonts.body}}
              align="left"
              maxWidthPx={{980}}
              animation="focus_blur"
              delayFrames={{7}}
              durationFrames={{18}}
            />
          ) : null}}
        </AbsoluteFill>
      </CleanStageCamera>
    </AbsoluteFill>
  );
}};
"""

    # Non-B-Roll scenes: switch across 3 completely different visual topologies
    if "curve" in scene.layout_archetype or "svg" in scene.layout_archetype or scene_index % 3 == 1:
        # Evolved SVG Bezier Trajectory + Interactive Feature Pills
        return f"""import React from 'react';
import {{ evolvePath }} from '@remotion/paths';
import {{ AbsoluteFill, Easing, interpolate, useCurrentFrame }} from 'remotion';
import {{ Activity, ArrowUpRight, Layers }} from 'lucide-react';
import {{
  AmbientLightMesh,
  BespokeSceneProps,
  CleanStageCamera,
  EditorialType,
  useGsapTimeline,
}} from '../../kit';

const HEADLINE = {hl_json};
const ACCENT_WORD = {acc_json};
const SUBLINE = {sub_json};
const BULLETS: string[] = {bullets_json};
const SNIPPET: string[] = {snippet_json};
const BEAT_FRAMES: number[] = {beats_json};
const CURVE_PATH = 'M 60 320 C 260 310, 380 180, 560 190 C 740 200, 860 70, 1080 56';

export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, palette, fonts }}) => {{
  const frame = useCurrentFrame();
  const rootRef = useGsapTimeline((tl) => {{
    tl.fromTo(
      '.svg-card',
      {{ y: 26, opacity: 0, scale: 0.96 }},
      {{ y: 0, opacity: 1, scale: 1, stagger: 0.1, duration: 0.45, ease: 'power3.out' }},
      0.15
    );
  }}, []);

  const pathProg = interpolate(frame, [6, Math.max(24, durationInFrames * 0.72)], [0, 1], {{
    easing: Easing.out(Easing.cubic),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  }});
  const evolved = evolvePath(pathProg, CURVE_PATH);
  const icons = [Activity, Layers, ArrowUpRight];

  return (
    <AbsoluteFill ref={{rootRef}} style={{{{ backgroundColor: {json.dumps(bg)}, overflow: 'hidden' }}}}>
      <AmbientLightMesh
        palette={{{{ ...palette, bg: {json.dumps(bg)}, ink: {json.dumps(ink)}, accent: {json.dumps(accent)} }}}}
        mode={json.dumps(amb_mode)}
        showGrid={{true}}
        musicFile={music_json}
        beatFrames={{BEAT_FRAMES}}
      />
      <CleanStageCamera
        durationFrames={{durationInFrames}}
        phases={{[
          {{ at: 0, x: -12, y: 14, scale: 0.97 }},
          {{ at: 0.5, x: 0, y: 0, scale: 1.0 }},
          {{ at: 1, x: 10, y: -10, scale: 1.03 }},
        ]}}
      >
        <AbsoluteFill style={{{{ padding: '68px 96px', justifyContent: 'space-between' }}}}>
          <div>
            <EditorialType
              text={{HEADLINE}}
              variant="headline"
              color={json.dumps(ink)}
              accentWord={{ACCENT_WORD}}
              accentColor={json.dumps(accent)}
              fontFamily={{fonts.display}}
              accentFontFamily={{fonts.accent}}
              align="left"
              maxWidthPx={{1240}}
              animation="opposing_split"
              durationFrames={{22}}
            />
            {{SUBLINE ? (
              <EditorialType
                text={{SUBLINE}}
                variant="subline"
                color={json.dumps(muted_ink)}
                fontFamily={{fonts.body}}
                align="left"
                maxWidthPx={{1080}}
                animation="mask_rise"
                delayFrames={{6}}
              />
            ) : null}}
          </div>

          <div style={{{{ display: 'grid', gridTemplateColumns: '1.15fr 0.85fr', gap: 36, alignItems: 'center' }}}}>
            <div
              style={{{{
                borderRadius: 24,
                padding: 28,
                backgroundColor: {json.dumps("rgba(255,255,255,0.04)" if amb_mode == "dark" else "rgba(15,23,42,0.04)")},
                border: `1px solid {("rgba(255,255,255,0.12)" if amb_mode == "dark" else "rgba(15,23,42,0.10)")}`,
              }}}}
            >
              <svg viewBox="0 0 1140 360" style={{{{ width: '100%', height: 280 }}}}>
                <path
                  d={{CURVE_PATH}}
                  fill="none"
                  stroke={json.dumps("rgba(255,255,255,0.10)" if amb_mode == "dark" else "rgba(15,23,42,0.10)")}
                  strokeWidth={{4}}
                />
                <path
                  d={{CURVE_PATH}}
                  fill="none"
                  stroke={json.dumps(accent)}
                  strokeWidth={{6}}
                  strokeLinecap="round"
                  strokeDasharray={{evolved.strokeDasharray}}
                  strokeDashoffset={{evolved.strokeDashoffset}}
                />
              </svg>
            </div>

            <div style={{{{ display: 'flex', flexDirection: 'column', gap: 16 }}}}>
              {{(BULLETS.length > 0 ? BULLETS : SNIPPET).slice(0, 3).map((item, idx) => {{
                const IconComp = icons[idx % icons.length];
                return (
                  <div
                    key={{idx}}
                    className="svg-card"
                    style={{{{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 14,
                      padding: '18px 22px',
                      borderRadius: 18,
                      backgroundColor: {json.dumps("rgba(255,255,255,0.06)" if amb_mode == "dark" else "rgba(255,255,255,0.86)")},
                      border: `1px solid {("rgba(255,255,255,0.14)" if amb_mode == "dark" else "rgba(15,23,42,0.10)")}`,
                      fontFamily: SNIPPET.length > 0 && BULLETS.length === 0 ? fonts.mono : fonts.body,
                      fontSize: SNIPPET.length > 0 && BULLETS.length === 0 ? 22 : 28,
                      fontWeight: 600,
                      color: {json.dumps(ink)},
                    }}}}
                  >
                    <IconComp size={{24}} color={json.dumps(accent)} />
                    <span>{{item}}</span>
                  </div>
                );
              }})}}
            </div>
          </div>
        </AbsoluteFill>
      </CleanStageCamera>
    </AbsoluteFill>
  );
}};
"""

    if len(scene.bullets) >= 2:
        # Tactile Pillar Horizon Grid with Lucide icons
        return f"""import React from 'react';
import {{ AbsoluteFill, interpolate, useCurrentFrame }} from 'remotion';
import {{ Compass, Flame, Gauge, Zap }} from 'lucide-react';
import {{
  AmbientLightMesh,
  BespokeSceneProps,
  CleanStageCamera,
  EditorialType,
  useGsapTimeline,
}} from '../../kit';

const HEADLINE = {hl_json};
const ACCENT_WORD = {acc_json};
const SUBLINE = {sub_json};
const BULLETS: string[] = {bullets_json};
const BEAT_FRAMES: number[] = {beats_json};

export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, palette, fonts }}) => {{
  const frame = useCurrentFrame();
  const rootRef = useGsapTimeline((tl) => {{
    tl.fromTo(
      '.pillar-card',
      {{ y: 34, opacity: 0 }},
      {{ y: 0, opacity: 1, stagger: 0.11, duration: 0.44, ease: 'power3.out' }},
      0.14
    );
  }}, []);

  const drift = interpolate(frame, [0, durationInFrames], [0, -16], {{
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  }});
  const icons = [Zap, Compass, Gauge, Flame];

  return (
    <AbsoluteFill ref={{rootRef}} style={{{{ backgroundColor: {json.dumps(bg)}, overflow: 'hidden' }}}}>
      <AmbientLightMesh
        palette={{{{ ...palette, bg: {json.dumps(bg)}, ink: {json.dumps(ink)}, accent: {json.dumps(accent)} }}}}
        mode={json.dumps(amb_mode)}
        showGrid={{true}}
        musicFile={music_json}
        beatFrames={{BEAT_FRAMES}}
      />
      <CleanStageCamera
        durationFrames={{durationInFrames}}
        phases={{[
          {{ at: 0, y: 14, scale: 0.97 }},
          {{ at: 0.5, y: 0, scale: 1.0 }},
          {{ at: 1, y: -10, scale: 1.025 }},
        ]}}
      >
        <AbsoluteFill
          style={{{{
            padding: '76px 96px',
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
            gap: 28,
            transform: `translate3d(0, ${{drift.toFixed(1)}}px, 0)`,
          }}}}
        >
          <EditorialType
            text={{HEADLINE}}
            variant="headline"
            color={json.dumps(ink)}
            accentWord={{ACCENT_WORD}}
            accentColor={json.dumps(accent)}
            fontFamily={{fonts.display}}
            accentFontFamily={{fonts.accent}}
            align="left"
            maxWidthPx={{1320}}
            animation="mask_rise"
          />
          {{SUBLINE ? (
            <EditorialType
              text={{SUBLINE}}
              variant="subline"
              color={json.dumps(muted_ink)}
              fontFamily={{fonts.body}}
              align="left"
              maxWidthPx={{1120}}
              animation="word_spotlight"
              delayFrames={{6}}
            />
          ) : null}}
          <div
            style={{{{
              display: 'grid',
              gridTemplateColumns: `repeat(${{Math.max(1, BULLETS.length)}}, minmax(0, 1fr))`,
              gap: 24,
              marginTop: 8,
            }}}}
          >
            {{BULLETS.map((item, idx) => {{
              const Icon = icons[idx % icons.length];
              return (
                <div
                  key={{idx}}
                  className="pillar-card"
                  style={{{{
                    padding: '32px 28px',
                    borderRadius: 24,
                    backgroundColor: {json.dumps("rgba(255,255,255,0.08)" if amb_mode == "dark" else "rgba(255,255,255,0.88)")},
                    border: `1px solid {("rgba(255,255,255,0.16)" if amb_mode == "dark" else "rgba(15,23,42,0.10)")}`,
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 18,
                  }}}}
                >
                  <Icon size={{32}} color={json.dumps(accent)} />
                  <div
                    style={{{{
                      fontFamily: fonts.body,
                      fontSize: 32,
                      fontWeight: 600,
                      lineHeight: 1.25,
                      color: {json.dumps(ink)},
                    }}}}
                  >
                    {{item}}
                  </div>
                </div>
              );
            }})}}
          </div>
        </AbsoluteFill>
      </CleanStageCamera>
    </AbsoluteFill>
  );
}};
"""

    # Default Opener / Finale clean architectural typography scene
    is_centered = scene_index == 0 or scene_index == len(storyboard.scenes) - 1
    align_str = "center" if is_centered else "left"
    effective_sub = scene.subline or (scene.bullets[0] if scene.bullets else "")
    sub_json = json.dumps(effective_sub, ensure_ascii=False)
    return f"""import React from 'react';
import {{ AbsoluteFill, interpolate, useCurrentFrame }} from 'remotion';
import {{
  AmbientLightMesh,
  BespokeSceneProps,
  CleanStageCamera,
  EditorialType,
  useGsapTimeline,
}} from '../../kit';

const KICKER = {kicker_json};
const HEADLINE = {hl_json};
const ACCENT_WORD = {acc_json};
const SUBLINE = {sub_json};
const BEAT_FRAMES: number[] = {beats_json};

export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, palette, fonts }}) => {{
  const frame = useCurrentFrame();
  const rootRef = useGsapTimeline((tl) => {{
    tl.fromTo('.hero-rule', {{ scaleX: 0 }}, {{ scaleX: 1, duration: 0.5, ease: 'power3.out' }}, 0.04);
  }}, []);

  const zLift = interpolate(frame, [0, durationInFrames], [0.97, 1.04], {{
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  }});

  return (
    <AbsoluteFill ref={{rootRef}} style={{{{ backgroundColor: {json.dumps(bg)}, overflow: 'hidden' }}}}>
      <AmbientLightMesh
        palette={{{{ ...palette, bg: {json.dumps(bg)}, ink: {json.dumps(ink)}, accent: {json.dumps(accent)} }}}}
        mode={json.dumps(amb_mode)}
        showGrid={{true}}
        musicFile={music_json}
        beatFrames={{BEAT_FRAMES}}
        intensity={{0.95}}
      />
      <CleanStageCamera
        durationFrames={{durationInFrames}}
        phases={{[
          {{ at: 0, scale: 0.96, y: 12 }},
          {{ at: 0.5, scale: 1.0, y: 0 }},
          {{ at: 1, scale: zLift, y: -6 }},
        ]}}
      >
        <AbsoluteFill
          style={{{{
            padding: '88px 132px',
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
            alignItems: {json.dumps("center" if is_centered else "flex-start")},
            textAlign: {json.dumps(align_str)},
          }}}}
        >
          <div
            className="hero-rule"
            style={{{{
              width: 112,
              height: 3,
              backgroundColor: {json.dumps(accent)},
              marginBottom: 26,
              transformOrigin: {json.dumps("center" if is_centered else "left")},
            }}}}
          />
          {{KICKER ? (
            <EditorialType
              text={{KICKER}}
              variant="kicker"
              color={json.dumps(accent)}
              fontFamily={{fonts.body}}
              align={json.dumps(align_str)}
              maxWidthPx={{900}}
              animation="word_spotlight"
            />
          ) : null}}
          <EditorialType
            text={{HEADLINE}}
            variant="display"
            color={json.dumps(ink)}
            accentWord={{ACCENT_WORD}}
            accentColor={json.dumps(accent)}
            fontFamily={{fonts.display}}
            accentFontFamily={{fonts.accent}}
            align={json.dumps(align_str)}
            maxWidthPx={{1360}}
            animation="mask_rise"
            durationFrames={{24}}
          />
          {{SUBLINE ? (
            <EditorialType
              text={{SUBLINE}}
              variant="subline"
              color={json.dumps(muted_ink)}
              fontFamily={{fonts.body}}
              align={json.dumps(align_str)}
              maxWidthPx={{1080}}
              animation="focus_blur"
              delayFrames={{7}}
              durationFrames={{20}}
            />
          ) : null}}
        </AbsoluteFill>
      </CleanStageCamera>
    </AbsoluteFill>
  );
}};
"""


async def _llm_generate_scene_tsx(
    scene: FreeformScenePlan,
    scene_index: int,
    storyboard: FreeformStoryboard,
    *,
    music_file: str,
) -> str | None:
    """Asks FreeAIRouter to craft bespoke, topic-specific TSX code using Studio Motion Kit."""
    if os.getenv("KNOWLY_OFFLINE") == "1" or (
        not os.getenv("GEMINI_API_KEY") and not os.getenv("GROQ_API_KEY")
    ):
        return None

    comp_name = f"Scene{scene_index + 1:02d}"
    bg, ink, muted_ink, accent, amb_mode = _surface_palette_expr(
        scene.surface_mode, storyboard.palette
    )
    has_broll = bool(scene.broll_asset and scene.broll_asset.media_file)
    broll_src = scene.broll_asset.media_file if scene.broll_asset else ""

    kit_contract = f"""IMPORTS AVAILABLE (exact paths):
- `import React from 'react';`
- `import {{ AbsoluteFill, interpolate, spring, Easing, useCurrentFrame, useVideoConfig }} from 'remotion';`
- `import {{ evolvePath }} from '@remotion/paths';`
- `import {{ Sparkles, Zap, Compass, Layers, CheckCircle2, ArrowUpRight, Flame, Gauge, Coffee, Code2 }} from 'lucide-react';`
- `import {{ AmbientLightMesh, BespokeSceneProps, CinematicBroll, CleanStageCamera, EditorialType, useGsapTimeline, beatProgress }} from '../../kit';`

EXACT SIGNATURES:
- `export const {comp_name}: React.FC<BespokeSceneProps> = ({{ durationInFrames, beatFrames, palette, fonts }}) => {{ ... }}`
- `const rootRef = useGsapTimeline((tl) => {{ tl.fromTo('.cls', {{ y: 20, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.45, stagger: 0.1 }}, 0.1); }}, []);`
- `<AmbientLightMesh palette={{{{ ...palette, bg: {json.dumps(bg)}, accent: {json.dumps(accent)}, ink: {json.dumps(ink)} }}}} mode={json.dumps(amb_mode)} showGrid={{true}} musicFile={json.dumps(music_file)} beatFrames={{beatFrames}} />`
- `<EditorialType text={{...}} variant="display|headline" color={json.dumps(ink)} accentWord={{...}} accentColor={json.dumps(accent)} fontFamily={{fonts.display}} accentFontFamily={{fonts.accent}} align="left|center" maxWidthPx={{1200}} animation="mask_rise" />`
- `<CinematicBroll src={json.dumps(broll_src)} mode={json.dumps(scene.broll_mode if has_broll else "full_bleed")} splitSide="right" sceneDurationFrames={{durationInFrames}} scrimOpacity={{0.56}} scrimDirection="bottom" borderRadius={{24}} />`
- `<CleanStageCamera durationFrames={{durationInFrames}} phases={{[{{ at: 0, scale: 0.97, y: 12 }}, {{ at: 0.5, scale: 1.0, y: 0 }}, {{ at: 1, scale: 1.03, y: -8 }}]}}>...</CleanStageCamera>`"""

    prompt = (
        f"Write `{comp_name}.tsx` for scene #{scene_index + 1} of a bespoke Product Launch film.\n"
        f"TOPIC: {storyboard.topic_summary}\n"
        f"SCENE CONCEPT: {scene.visual_concept}\n"
        f"LAYOUT ARCHETYPE: {scene.layout_archetype} | SURFACE: {scene.surface_mode} (bg={bg}, ink={ink}, accent={accent})\n"
        f"COPY:\n"
        f"- headline: {json.dumps(scene.headline, ensure_ascii=False)}\n"
        f"- accentWord: {json.dumps(scene.accent_word, ensure_ascii=False)}\n"
        f"- subline: {json.dumps(scene.subline, ensure_ascii=False)}\n"
        f"- kicker: {json.dumps(scene.kicker, ensure_ascii=False)}\n"
        f"- bullets: {json.dumps(scene.bullets, ensure_ascii=False)}\n"
        f"- hasBroll: {has_broll}, brollSrc: {json.dumps(broll_src)}, brollMode: {scene.broll_mode}\n\n"
        f"{kit_contract}\n\n"
        "STRICT VISUAL & TS RULES:\n"
        "1. NEVER redefine `useGsapTimeline` locally or write `as any` — import `useGsapTimeline` directly from `../../kit`.\n"
        "2. TYPOGRAPHY HIERARCHY: Use `EditorialType` with `variant='display'` or `'headline'` ONLY ONCE for the main `headline`. NEVER render `bullets` with `EditorialType variant='display'|'headline'` — render bullets at 26–30px clean font inside sleek cards/rows.\n"
        "3. If `hasBroll` is true, render `<CinematicBroll />` cleanly with high-contrast readable text.\n"
        "4. NEVER use Math.random(), CSS @keyframes, CSS transition/animation, raw <img>/<video>, or Three.js. Output ONLY TSX code."
    )
    try:
        from app.ai_router import FreeAIRouter

        router = FreeAIRouter()
        raw = await router.chat_or_code(
            prompt=prompt,
            system_prompt="You are a Principal Remotion + TypeScript Engineer. Output ONLY valid compiling TSX code.",
            role="reasoning_code",
            max_tokens=2600,
        )
        code = _sanitize_tsx_deterministic(_strip_code_fences(raw))
        if f"export const {comp_name}" not in code or "from '../../kit'" not in code:
            return None
        return code
    except Exception as exc:
        _log.debug("LLM Scene TSX generation fell back on %s: %s", comp_name, exc)
        return None


class _GeneratedSceneEntry(BaseModel):
    scene_index: int = Field(ge=1)
    tsx_code: str


class _GeneratedSceneBatch(BaseModel):
    scenes: list[_GeneratedSceneEntry] = Field(default_factory=list)


async def _llm_generate_scene_batch(
    storyboard: FreeformStoryboard,
    *,
    music_file: str,
) -> dict[int, str]:
    """Generates bespoke TSX for non-trivial scenes in 1 batch LLM call to avoid 429 rate-limit bursts."""
    if os.getenv("KNOWLY_OFFLINE") == "1" or (
        not os.getenv("GEMINI_API_KEY") and not os.getenv("GROQ_API_KEY")
    ):
        return {}

    scene_specs = []
    for idx, sc in enumerate(storyboard.scenes, start=1):
        bg, ink, muted_ink, accent, amb_mode = _surface_palette_expr(
            sc.surface_mode, storyboard.palette
        )
        broll_src = sc.broll_asset.media_file if sc.broll_asset else ""
        scene_specs.append(
            {
                "scene_index": idx,
                "component_name": f"Scene{idx:02d}",
                "layout_archetype": sc.layout_archetype,
                "visual_concept": sc.visual_concept,
                "surface_mode": sc.surface_mode,
                "colors": {
                    "bg": bg,
                    "ink": ink,
                    "muted": muted_ink,
                    "accent": accent,
                    "ambient_mode": amb_mode,
                },
                "kicker": sc.kicker,
                "headline": sc.headline,
                "accent_word": sc.accent_word,
                "subline": sc.subline,
                "bullets": sc.bullets[:3],
                "has_broll": bool(broll_src),
                "broll_src": broll_src,
                "broll_mode": sc.broll_mode if broll_src else "none",
            }
        )

    prompt = (
        f"Generate bespoke React TSX files for up to 3 signature scenes of `{storyboard.topic_summary}` "
        f"(specifically scene_index 1, 2, 3) using the Remotion Studio Motion Kit (`../../kit`).\n"
        f"MUSIC FILE: {json.dumps(music_file)}\n"
        f"SCENES SPEC:\n{json.dumps(scene_specs[:3], ensure_ascii=False, indent=2)}\n\n"
        "STRICT CONTRACT:\n"
        "- Imports: `import React from 'react';`, `import { AbsoluteFill, interpolate, useCurrentFrame } from 'remotion';`, "
        "`import { evolvePath } from '@remotion/paths';`, `import { Sparkles, Zap, Compass, Layers, CheckCircle2, ArrowUpRight, Coffee } from 'lucide-react';`, "
        "`import { AmbientLightMesh, BespokeSceneProps, CinematicBroll, CleanStageCamera, EditorialType, useGsapTimeline } from '../../kit';`\n"
        "- Export `export const SceneXX: React.FC<BespokeSceneProps> = ({ durationInFrames, beatFrames, palette, fonts }) => { ... }`\n"
        "- NEVER redefine `useGsapTimeline` locally! NEVER use `as any`! NEVER put `EditorialType variant='display'|'headline'` inside `.map()` for bullets (bullets MUST be 26–30px body font)! NEVER use Math.random, @keyframes, CSS transition, raw <img>/<video>, or Three.js!\n"
        "- If `has_broll` is true, you MUST include `<CinematicBroll src={...} mode={...} sceneDurationFrames={durationInFrames} />`."
    )
    try:
        from app.ai_router import FreeAIRouter

        router = FreeAIRouter()
        batch = await router.chat_structured(
            _GeneratedSceneBatch,
            prompt=prompt,
            system_prompt="Principal Remotion Motion Designer & TypeScript Engineer. Output clean strictly-typed TSX scenes.",
            role="reasoning_code",
            max_tokens=5500,
        )
        out: dict[int, str] = {}
        for item in batch.scenes:
            code = _sanitize_tsx_deterministic(_strip_code_fences(item.tsx_code))
            comp = f"Scene{item.scene_index:02d}"
            if f"export const {comp}" in code and "from '../../kit'" in code:
                out[item.scene_index] = code
        return out
    except Exception as exc:
        _log.debug("Batch bespoke LLM scene generation fell back: %s", exc)
        return {}


def _build_composition_tsx(
    storyboard: FreeformStoryboard,
    audio_cues: list[BespokeAudioCue],
    music_file: str,
    font_faces: list[FontFaceSpec],
    font_families: dict[str, str],
    *,
    fps: int = 30,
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
    return base * inEnv * outEnv * gapMult;
  }};

  return (
    <AbsoluteFill style={{{{ backgroundColor: PALETTE.bg }}}}>
      <style>{{fontCss}}</style>
      <Audio src={{staticFile(MUSIC_FILE)}} startFrom={{{music_start_frame}}} volume={{musicVolume}} />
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
                    from app.ai_router import FreeAIRouter

                    router = FreeAIRouter()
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
    fname = f"Scene{scene_index_1_based:02d}.tsx"
    fpath = job_dir / fname
    if not fpath.is_file():
        return False

    cur = fpath.read_text(encoding="utf-8")
    if os.getenv("KNOWLY_OFFLINE") == "1":
        return False

    try:
        from app.ai_router import FreeAIRouter

        router = FreeAIRouter()
        raw = await router.chat_or_code(
            prompt=(
                f"Modify `{fname}` to fix this Visual/Motion QA issue: {issue_instruction}\n"
                "Keep all studio motion kit imports and strict TypeScript types.\n"
                f"Current file:\n```tsx\n{cur}\n```\nReturn ONLY updated TSX code."
            ),
            system_prompt="You are a Remotion Motion QA fixer. Output ONLY compiling TSX code.",
            role="reasoning_code",
            max_tokens=2600,
        )
        patched = _sanitize_tsx_deterministic(_strip_code_fences(raw))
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
) -> BespokeRenderManifest:
    """Stage 3: generates bespoke Scene01..SceneNN.tsx + Composition.tsx + index.ts and heals TS."""
    job_dir = GENERATED_ROOT_DIR / storyboard.job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    for old_tsx in job_dir.glob("Scene*.tsx"):
        old_tsx.unlink(missing_ok=True)

    llm_batch = await _llm_generate_scene_batch(storyboard, music_file=music_file)
    broll_assets = []
    for idx, sc in enumerate(storyboard.scenes):
        if sc.broll_asset:
            broll_assets.append(sc.broll_asset)
        llm_code = llm_batch.get(idx + 1)
        if not llm_code and idx == 0:
            llm_code = await _llm_generate_scene_tsx(sc, idx, storyboard, music_file=music_file)
        code = llm_code or _synthesize_bespoke_scene_tsx(sc, idx, storyboard, music_file=music_file)
        scene_path = job_dir / f"Scene{idx + 1:02d}.tsx"
        scene_path.write_text(code, encoding="utf-8")

        # Immediate per-scene lint check -> replace with clean synthesized TSX if LLM broke rules
        if lint_generated_tsx(job_dir):
            fb = _synthesize_bespoke_scene_tsx(sc, idx, storyboard, music_file=music_file)
            scene_path.write_text(fb, encoding="utf-8")

    comp_tsx = _build_composition_tsx(
        storyboard, audio_cues, music_file, font_faces, font_families, fps=fps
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
        tsc_attempts=tsc_attempts,
        lint_warnings=lint_warnings,
    )
