import React from 'react';
import { evolvePath } from '@remotion/paths';
import { AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig } from 'remotion';
import { ChoreographedCursor } from '../components/ChoreographedCursor';
import { KeycapHud } from '../components/KeycapHud';
import { AmbientLightMesh } from '../kit/AmbientLightMesh';
import { VisualPresetTheme } from '../presets';
import { TimelineScene } from '../schema';
import { ensureWcagTextContrast, expoInOut, quartOut, secondaryDelay } from '../utils/easing';

interface SceneProps {
  scene: TimelineScene;
  theme: VisualPresetTheme;
  musicFile?: string;
}

const DEFAULT_CODE_LINES = [
  'export const runWorkflow = async (input: TaskSpec) => {',
  '  const plan = await buildPlan(input.goal);',
  '  const verified = await verifyOutput(plan);',
  '  return { status: "ready", score: verified.score };',
  '};',
];

function sanitizeCodeLines(rawLines: string[]): string[] {
  const out: string[] = [];
  for (const raw of rawLines) {
    const clean = String(raw || '')
      .replace(/\\r\\n/g, '\n')
      .replace(/\\n/g, '\n')
      .replace(/\r\n/g, '\n');
    for (const part of clean.split('\n')) {
      if (part.trimEnd()) {
        out.push(part.trimEnd());
      }
    }
  }
  return out.length > 0 ? out : DEFAULT_CODE_LINES;
}

/** 7-9s continuous 3D camera flight: angled entrance -> input zoom & DoF -> 100% typed prompt -> click -> split result. */
export const Continuous3DUiWorld: React.FC<SceneProps> = ({ scene, theme, musicFile }) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const isVertical = height > width;
  const dur = Math.max(180, scene.durationInFrames || 240);

  const phase2Start = 30;
  const typingEnd = Math.min(scene.typingEndFrameOffset || 88, Math.floor(dur * 0.43));
  const clickF = Math.max(typingEnd + 8, Math.min(scene.clickFrameOffset || 108, Math.floor(dur * 0.54)));
  const resultFocusStart = clickF + 10;
  const pullBackStart = Math.max(resultFocusStart + 44, dur - 38);

  // Phase 1: 3D angled entrance along expoInOut curve (rotateX 22deg, rotateY -12deg -> 0deg)
  const enterProg = interpolate(frame, [0, phase2Start], [0, 1], {
    easing: expoInOut,
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const enterRotX = interpolate(enterProg, [0, 1], [22, 0]);
  const enterRotY = interpolate(enterProg, [0, 1], [-12, 0]);
  const enterZ = interpolate(enterProg, [0, 1], [-220, 0]);
  const enterOpacity = interpolate(frame, [0, 12], [0.25, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  // Specular rim sheen sweeping diagonally across glass top bezel
  const sheenX = interpolate(frame, [6, phase2Start + 28], [-260, 1280], {
    easing: quartOut,
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  // Continuous camera rig choreography across all 3 phases
  const zoomInProg = interpolate(frame, [phase2Start, phase2Start + 26], [0, 1], {
    easing: expoInOut,
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const panResultProg = interpolate(frame, [resultFocusStart, resultFocusStart + 26], [0, 1], {
    easing: expoInOut,
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const pullBackProg = interpolate(frame, [pullBackStart, dur - 4], [0, 1], {
    easing: quartOut,
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const camScale = isVertical
    ? 1.0 + zoomInProg * 0.16 - panResultProg * 0.06 - pullBackProg * 0.06
    : 1.0 + zoomInProg * 0.40 - panResultProg * 0.22 - pullBackProg * 0.14;
  const camX = isVertical ? 0 : zoomInProg * 145 - panResultProg * 280 + pullBackProg * 135;
  const camY = isVertical
    ? zoomInProg * 40 - panResultProg * 65 + pullBackProg * 25
    : zoomInProg * 24 - panResultProg * 42 + pullBackProg * 18;

  // Depth-of-Field blur per pane based on active phase
  const focusZone: 'all' | 'left' | 'right' =
    frame < phase2Start + 6 ? 'all' : frame < resultFocusStart ? 'left' : frame < pullBackStart ? 'right' : 'all';

  const leftBlur = focusZone === 'right' ? 4.0 : 0;
  const rightBlur = focusZone === 'left' ? 4.2 : 0;
  const leftOp = focusZone === 'right' ? 0.56 : 1;
  const rightOp = focusZone === 'left' ? 0.54 : 1;

  // 100% prompt typing strictly before clickFrameOffset
  const promptText = scene.uiPrompt || scene.headline || 'Запустить рабочий сценарий';
  const typeFrac = interpolate(frame, [phase2Start + 6, typingEnd], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const typedLen = frame >= typingEnd ? promptText.length : Math.floor(typeFrac * promptText.length);
  const visiblePrompt = promptText.slice(0, typedLen);
  const cursorBlink = frame < clickF && Math.floor(frame / 8) % 2 === 0;

  // Button press compression at clickFrame
  const btnScale =
    frame >= clickF - 2 && frame <= clickF + 6
      ? interpolate(frame, [clickF - 2, clickF + 2, clickF + 6], [1.0, 0.94, 1.0], {
          extrapolateLeft: 'clamp',
          extrapolateRight: 'clamp',
        })
      : 1.0;

  const codeLines = sanitizeCodeLines(scene.uiCodeLines);
  const bullets =
    scene.uiOutputBullets.length > 0
      ? scene.uiOutputBullets
      : ['Роуты собраны', 'Типы проверены', 'Тесты пройдены'];
  const chartVals = scene.uiChartValues.length > 0 ? scene.uiChartValues : [36, 54, 72, 86, 98];
  const isCodeMode = scene.uiOutputMode === 'code_preview';

  // Animated checkmark SVG path in Phase 3 (@remotion/paths)
  const checkProg = interpolate(frame, [resultFocusStart + 18, resultFocusStart + 36], [0, 1], {
    easing: quartOut,
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const checkEvo = evolvePath(checkProg, 'M5 13l4 4L19 7');

  const safeAccent = ensureWcagTextContrast(theme.accent, theme.bg || '#050507', 4.5);
  const titleDrop = secondaryDelay(frame, 4, 18);

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      <AmbientLightMesh
        palette={{
          bg: theme.bg,
          primary: theme.accent,
          secondary: theme.accentSecondary,
          accent: safeAccent,
          ink: theme.text,
        }}
        mode={theme.isDark ? 'dark' : 'light'}
        showGrid={true}
        musicFile={musicFile}
        intensity={0.72}
      />

      <AbsoluteFill
        style={{
          padding: `${isVertical ? 88 : 42}px ${isVertical ? 40 : 72}px`,
          display: 'flex',
          flexDirection: 'column',
          justifyContent: 'center',
          alignItems: 'center',
        }}
      >
        {/* Clean single headline above OS stage, >= 48px */}
        <div
          style={{
            opacity: titleDrop * interpolate(zoomInProg, [0, 0.8], [1, 0.18]),
            transform: `translateY(${interpolate(titleDrop, [0, 1], [18, 0]).toFixed(1)}px)`,
            fontFamily: theme.displayFont,
            fontSize: isVertical ? 52 : 58,
            fontWeight: 800,
            color: theme.text,
            lineHeight: 1.18,
            letterSpacing: '-0.03em',
            marginBottom: isVertical ? 26 : 22,
            textAlign: 'center',
          }}
        >
          {scene.headline}
        </div>

        {/* Continuous 3D Camera Container */}
        <div
          style={{
            width: isVertical ? '100%' : 1240,
            maxWidth: '100%',
            perspective: 1600,
            opacity: enterOpacity,
          }}
        >
          <div
            style={{
              position: 'relative',
              transformOrigin: 'center center',
              transform: `translate3d(${camX.toFixed(1)}px, ${camY.toFixed(1)}px, ${enterZ.toFixed(1)}px) scale(${camScale.toFixed(3)}) rotateX(${enterRotX.toFixed(2)}deg) rotateY(${enterRotY.toFixed(2)}deg)`,
              backgroundColor: 'rgba(15, 17, 23, 0.94)',
              borderRadius: 24,
              border: '1px solid rgba(255,255,255,0.16)',
              padding: isVertical ? 22 : 30,
              boxShadow:
                '0 48px 120px rgba(0,0,0,0.82), 0 18px 42px rgba(0,0,0,0.55), inset 0 1px 0 rgba(255,255,255,0.18)',
              overflow: 'hidden',
            }}
          >
            {/* Moving specular rim highlight */}
            <div
              style={{
                position: 'absolute',
                top: 0,
                left: sheenX,
                width: 240,
                height: 3,
                background: `linear-gradient(90deg, transparent, ${safeAccent}, #FFFFFF, transparent)`,
                opacity: 0.78,
                pointerEvents: 'none',
              }}
            />

            {/* Minimal macOS traffic lights */}
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                paddingBottom: 14,
                marginBottom: 18,
                borderBottom: '1px solid rgba(255,255,255,0.10)',
              }}
            >
              <div style={{ display: 'flex', gap: 10 }}>
                <div style={{ width: 12, height: 12, borderRadius: 6, backgroundColor: 'rgba(255,255,255,0.28)' }} />
                <div style={{ width: 12, height: 12, borderRadius: 6, backgroundColor: 'rgba(255,255,255,0.18)' }} />
                <div style={{ width: 12, height: 12, borderRadius: 6, backgroundColor: 'rgba(255,255,255,0.12)' }} />
              </div>
              <div
                style={{
                  fontFamily: theme.sansFont,
                  fontSize: 28,
                  fontWeight: 700,
                  color: '#E4E4E7',
                  letterSpacing: '-0.01em',
                }}
              >
                {scene.uiWorkspaceLabel || scene.uiOutputTitle || 'Рабочая среда'}
              </div>
            </div>

            {/* Split-pane workspace */}
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: isVertical ? '1fr' : '0.96fr 1.18fr',
                gap: 22,
                alignItems: 'stretch',
              }}
            >
              {/* LEFT PANE: Prompt Input + Action Button */}
              <div
                style={{
                  opacity: leftOp,
                  filter: leftBlur > 0.2 ? `blur(${leftBlur.toFixed(1)}px)` : undefined,
                  borderRadius: 18,
                  padding: 22,
                  backgroundColor: 'rgba(255,255,255,0.04)',
                  border: `1px solid ${focusZone === 'left' ? safeAccent : 'rgba(255,255,255,0.12)'}`,
                  display: 'flex',
                  flexDirection: 'column',
                  justifyContent: 'space-between',
                  minHeight: isVertical ? 220 : 320,
                }}
              >
                <div>
                  <div
                    style={{
                      fontFamily: theme.sansFont,
                      fontSize: 30,
                      fontWeight: 700,
                      color: '#FAFAFA',
                      lineHeight: 1.32,
                      minHeight: 118,
                      padding: 18,
                      borderRadius: 14,
                      backgroundColor: 'rgba(5,5,7,0.72)',
                      border: '1px solid rgba(255,255,255,0.14)',
                    }}
                  >
                    {visiblePrompt}
                    {cursorBlink ? (
                      <span
                        style={{
                          display: 'inline-block',
                          width: 3,
                          height: '0.95em',
                          marginLeft: 4,
                          verticalAlign: 'middle',
                          backgroundColor: safeAccent,
                        }}
                      />
                    ) : null}
                  </div>
                </div>

                <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 20 }}>
                  <div
                    style={{
                      transform: `scale(${btnScale.toFixed(3)})`,
                      padding: '14px 28px',
                      borderRadius: 12,
                      backgroundColor: frame >= clickF ? safeAccent : '#FFFFFF',
                      color: '#050507',
                      fontFamily: theme.sansFont,
                      fontSize: 28,
                      fontWeight: 800,
                      letterSpacing: '-0.01em',
                    }}
                  >
                    {scene.uiActionLabel || 'Запустить'}
                  </div>
                </div>
              </div>

              {/* RIGHT PANE: Real Multiline Code Preview or Bar Proof + Vector Checkmark */}
              <div
                style={{
                  opacity: rightOp,
                  filter: rightBlur > 0.2 ? `blur(${rightBlur.toFixed(1)}px)` : undefined,
                  borderRadius: 18,
                  padding: 22,
                  backgroundColor: 'rgba(10,12,18,0.88)',
                  border: `1px solid ${focusZone === 'right' ? '#34D399' : 'rgba(255,255,255,0.12)'}`,
                  display: 'flex',
                  flexDirection: 'column',
                  justifyContent: 'space-between',
                  minHeight: isVertical ? 260 : 320,
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 14 }}>
                  <div
                    style={{
                      fontFamily: theme.sansFont,
                      fontSize: 28,
                      fontWeight: 700,
                      color: '#FAFAFA',
                    }}
                  >
                    {scene.uiOutputTitle || bullets[0]}
                  </div>
                  <div
                    style={{
                      opacity: interpolate(frame, [resultFocusStart + 14, resultFocusStart + 26], [0, 1], {
                        extrapolateLeft: 'clamp',
                        extrapolateRight: 'clamp',
                      }),
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 10,
                      padding: '8px 16px',
                      borderRadius: 999,
                      backgroundColor: 'rgba(16, 185, 129, 0.18)',
                      border: '1px solid #34D399',
                      fontFamily: theme.sansFont,
                      fontSize: 28,
                      fontWeight: 700,
                      color: '#6EE7B7',
                      whiteSpace: 'nowrap',
                    }}
                  >
                    <svg width="24" height="24" viewBox="0 0 24 24" fill="none">
                      <path
                        d="M5 13l4 4L19 7"
                        stroke="#6EE7B7"
                        strokeWidth="2.8"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeDasharray={checkEvo.strokeDasharray}
                        strokeDashoffset={checkEvo.strokeDashoffset}
                      />
                    </svg>
                    <span>{scene.uiStatusBadge ? scene.uiStatusBadge.replace(/^✓\s*/, '') : 'Готово'}</span>
                  </div>
                </div>

                {isCodeMode ? (
                  <div
                    style={{
                      fontFamily: theme.monoFont,
                      fontSize: isVertical ? 22 : 20,
                      lineHeight: 1.55,
                      color: '#E2E8F0',
                      backgroundColor: 'rgba(5,6,10,0.85)',
                      borderRadius: 14,
                      padding: '16px 20px',
                      border: '1px solid rgba(255,255,255,0.08)',
                      whiteSpace: 'pre-wrap',
                    }}
                  >
                    {codeLines.slice(0, 6).map((ln, idx) => {
                      const lineOp = secondaryDelay(frame, resultFocusStart + idx * 5, 12);
                      const lineY = interpolate(lineOp, [0, 1], [10, 0]);
                      const isKw = /^(from|def|return|router|@router)/.test(ln.trim());
                      return (
                        <div
                          key={idx}
                          style={{
                            opacity: lineOp,
                            transform: `translateY(${lineY.toFixed(1)}px)`,
                            color: isKw ? safeAccent : '#E2E8F0',
                          }}
                        >
                          {ln}
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'flex-end',
                      gap: 16,
                      height: 170,
                      padding: '18px 20px',
                      borderRadius: 14,
                      backgroundColor: 'rgba(5,6,10,0.85)',
                    }}
                  >
                    {chartVals.slice(0, 5).map((v, idx) => {
                      const barProg = secondaryDelay(frame, resultFocusStart + idx * 4, 16, quartOut);
                      const hPct = Math.max(16, Math.min(100, v)) * barProg;
                      return (
                        <div
                          key={idx}
                          style={{
                            flex: 1,
                            height: `${hPct.toFixed(1)}%`,
                            borderRadius: 10,
                            background: idx === chartVals.length - 1 ? safeAccent : 'rgba(255,255,255,0.22)',
                          }}
                        />
                      );
                    })}
                  </div>
                )}
              </div>
            </div>

            {/* Choreographed Cursor clicking into action button at clickF */}
            <ChoreographedCursor
              startFrame={Math.max(10, typingEnd - 12)}
              arriveFrame={clickF - 4}
              clickFrame={clickF}
              fadeOutFrame={clickF + 16}
              startX={isVertical ? 240 : 420}
              startY={isVertical ? 320 : 220}
              endX={isVertical ? 540 : 475}
              endY={isVertical ? 540 : 372}
              accentColor={safeAccent}
            />

            <KeycapHud
              shortcut={scene.shortcutHud || '⌘ ⏎'}
              triggerFrame={Math.max(12, clickF - 14)}
              theme={theme}
              durationFrames={24}
            />
          </div>
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
