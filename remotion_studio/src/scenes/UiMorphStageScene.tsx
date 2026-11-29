import React from 'react';
import {
  AbsoluteFill,
  Img,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import { KineticText } from '../components/KineticText';
import { VisualPresetTheme } from '../presets';
import { TimelineScene } from '../schema';

interface SceneProps {
  scene: TimelineScene;
  theme: VisualPresetTheme;
  musicFile?: string;
}

function cubicBezier(p0: number, p1: number, p2: number, p3: number, t: number): number {
  const u = 1 - t;
  return u * u * u * p0 + 3 * u * u * t * p1 + 3 * u * t * t * p2 + t * t * t * p3;
}

/** MultiPhaseUiStage with real 3-phase CameraRig (3D enter -> 1.32x input zoom -> 1.06x pull-back pan onto code). */
export const UiMorphStageScene: React.FC<SceneProps> = ({ scene, theme }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isVertical = height > width;
  const dur = Math.max(60, scene.durationInFrames || 120);

  // True percentage-based 3-phase CameraRig choreography:
  // Phase 1 (0..25%): 3D window entrance (rotateX 14deg->0deg, scale 0.92->1.0)
  // Phase 2 (25..60%): Smooth zoom-in scale 1.0 -> 1.32 anchored on input box + button (40% 25%)
  // Phase 3 (60..100%): Smooth pan & pull-back (1.32 -> 1.06) onto right code panel (72% 62%)
  const p25 = Math.floor(dur * 0.25);
  const p60 = Math.floor(dur * 0.6);
  const boost = Math.max(0.85, scene.cameraBoost ?? 1.0);

  const entryRotProg = interpolate(frame, [0, p25], [0, 1], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' });
  const rotX = interpolate(entryRotProg, [0, 1], [14, 0]);
  const rotY = interpolate(entryRotProg, [0, 1], [-8, 0]);

  const camScale = interpolate(
    frame,
    [0, p25, Math.floor(dur * 0.42), p60, Math.floor(dur * 0.8), dur - 1],
    [0.92, 1.0, 1.32 * boost, 1.32 * boost, 1.06 * boost, 1.09 * boost],
    { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' }
  );
  const originX = interpolate(frame, [p25, p60, Math.floor(dur * 0.78)], [50, 40, 70], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const originY = interpolate(frame, [p25, p60, Math.floor(dur * 0.78)], [50, 26, 62], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const promptText = scene.uiPrompt || 'Собери FastAPI роут авторизации с JWT';
  const typeEnd = Math.max(p25 + 8, p60 - 8);
  const typeProg = interpolate(frame, [Math.floor(dur * 0.14), typeEnd], [0, promptText.length], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const typedPrompt = promptText.slice(0, Math.floor(typeProg));
  const caretBlink = Math.floor(frame / 8) % 2 === 0;

  const winW = isVertical ? 910 : 1280;
  const cursorT = interpolate(frame, [p25 - 4, p60 - 4], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const startX = winW * 0.68;
  const startY = 420;
  const btnX = winW - 96;
  const btnY = 128;
  const curX = cubicBezier(startX, startX - 180, btnX + 35, btnX, cursorT);
  const curY = cubicBezier(startY, startY - 110, btnY + 130, btnY, cursorT);

  const clickFrame = p60 - 3;
  const clickPulse =
    frame >= clickFrame && frame <= clickFrame + 8
      ? interpolate(frame, [clickFrame, clickFrame + 3, clickFrame + 8], [1, 0.85, 1], {
          extrapolateLeft: 'clamp',
          extrapolateRight: 'clamp',
        })
      : 1;

  const outputReveal = spring({
    frame: Math.max(0, frame - p60),
    fps,
    config: { damping: 16, stiffness: 170, mass: 0.75 },
  });
  const outOpacity = interpolate(outputReveal, [0, 1], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const outY = interpolate(outputReveal, [0, 1], [20, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const badgeSpring = spring({
    frame: Math.max(0, frame - (p60 + 18)),
    fps,
    config: { damping: 14, stiffness: 210, mass: 0.6 },
  });

  const activeBulletIdx = frame < p60 + 14 ? -1 : Math.floor((frame - (p60 + 14)) / 14) % 3;
  const bullets =
    scene.uiOutputBullets.length > 0
      ? scene.uiOutputBullets.slice(0, 3)
      : ['Чистый код без рутины', 'Понимает весь репозиторий', 'Тесты готовы сразу'];
  const chartVals = scene.uiChartValues.length > 0 ? scene.uiChartValues.slice(0, 5) : [34, 52, 68, 84, 96];
  const codeLines =
    scene.uiCodeLines && scene.uiCodeLines.length > 0
      ? scene.uiCodeLines.slice(0, 6)
      : [
          '@router.post("/auth/login")',
          'async def login(payload: Credentials):',
          '    token = await verify_jwt(payload)',
          '    return {"access": token, "ok": True}',
        ];
  const isCodeMode = scene.uiOutputMode === 'code_preview';

  const workspaceLabel = scene.uiWorkspaceLabel || `${scene.headline.split(' ')[0]} · среда разработки`;
  const actionLabel = scene.uiActionLabel || 'Собрать';
  const chartLabel = scene.uiChartLabel || 'Динамика результата';

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      <AbsoluteFill
        style={{
          padding: `${isVertical ? 110 : 52}px ${isVertical ? 68 : 108}px`,
          display: 'flex',
          flexDirection: 'column',
          justifyContent: 'center',
          alignItems: 'center',
          transform: `scale(${camScale.toFixed(4)})`,
          transformOrigin: `${originX.toFixed(1)}% ${originY.toFixed(1)}%`,
        }}
      >
        <div style={{ marginBottom: isVertical ? 28 : 22, textAlign: 'center' }}>
          <KineticText
            text={scene.headline}
            accentWord={scene.accentWord}
            theme={theme}
            fontSize={isVertical ? 56 : 64}
            lineHeight={1.18}
            align="center"
            textAnimation={scene.textAnimation}
            emphasisStyle={scene.emphasisStyle}
          />
        </div>

        <div style={{ perspective: 1400, width: winW, maxWidth: '100%' }}>
          <div
            style={{
              position: 'relative',
              backgroundColor: theme.surfaceElevated,
              border: `1px solid ${theme.hairline}`,
              borderRadius: 24,
              padding: isVertical ? 28 : 34,
              transform: `rotateX(${rotX.toFixed(2)}deg) rotateY(${rotY.toFixed(2)}deg)`,
              boxShadow: theme.isDark ? '0 36px 96px rgba(0,0,0,0.68)' : '0 26px 70px rgba(17,18,22,0.14)',
            }}
          >
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                paddingBottom: 18,
                marginBottom: 22,
                borderBottom: `1px solid ${theme.hairline}`,
              }}
            >
              <div style={{ display: 'flex', gap: 10 }}>
                <div style={{ width: 12, height: 12, borderRadius: 6, backgroundColor: theme.hairline }} />
                <div style={{ width: 12, height: 12, borderRadius: 6, backgroundColor: theme.hairline }} />
                <div style={{ width: 12, height: 12, borderRadius: 6, backgroundColor: theme.hairline }} />
              </div>
              <div style={{ fontFamily: theme.monoFont, fontSize: 21, color: theme.mutedText }}>
                {workspaceLabel}
              </div>
            </div>

            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 16,
                padding: '16px 22px',
                borderRadius: 14,
                backgroundColor: theme.surface,
                border: `1px solid ${frame >= p25 && frame <= p60 ? theme.accent : theme.hairline}`,
                marginBottom: 24,
              }}
            >
              <div
                style={{
                  fontFamily: theme.monoFont,
                  fontSize: 22,
                  color: theme.text,
                  whiteSpace: 'nowrap',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                }}
              >
                {typedPrompt}
                <span style={{ opacity: caretBlink ? 1 : 0, color: theme.accent }}>|</span>
              </div>
              <div
                style={{
                  transform: `scale(${clickPulse.toFixed(3)})`,
                  padding: '12px 24px',
                  borderRadius: 10,
                  backgroundColor: theme.accent,
                  color: '#FFFFFF',
                  fontFamily: theme.sansFont,
                  fontWeight: 600,
                  fontSize: 22,
                  whiteSpace: 'nowrap',
                }}
              >
                {actionLabel}
              </div>
            </div>

            {scene.uiScreenshotFile ? (
              <div
                style={{
                  opacity: outOpacity,
                  transform: `translateY(${outY.toFixed(1)}px)`,
                  borderRadius: 16,
                  overflow: 'hidden',
                  border: `1px solid ${theme.hairline}`,
                  height: isVertical ? 480 : 350,
                }}
              >
                <Img src={staticFile(scene.uiScreenshotFile)} style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
              </div>
            ) : (
              <div
                style={{
                  opacity: outOpacity,
                  transform: `translateY(${outY.toFixed(1)}px)`,
                  display: 'grid',
                  gridTemplateColumns: isVertical ? '1fr' : '1.05fr 1.15fr',
                  gap: 20,
                }}
              >
                <div
                  style={{
                    backgroundColor: theme.surface,
                    border: `1px solid ${theme.hairline}`,
                    borderRadius: 16,
                    padding: 24,
                  }}
                >
                  <div
                    style={{
                      fontFamily: theme.sansFont,
                      fontSize: 24,
                      fontWeight: 700,
                      color: theme.text,
                      marginBottom: 16,
                    }}
                  >
                    {scene.uiOutputTitle || 'Готовый результат'}
                  </div>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                    {bullets.map((b, i) => {
                      const rowProg = spring({
                        frame: Math.max(0, frame - (p60 + 4 + i * 5)),
                        fps,
                        config: { damping: 18, stiffness: 170 },
                      });
                      const isLit = i === activeBulletIdx;
                      return (
                        <div
                          key={i}
                          style={{
                            opacity: rowProg,
                            display: 'flex',
                            alignItems: 'center',
                            gap: 14,
                            padding: '12px 16px',
                            borderRadius: 12,
                            backgroundColor: isLit ? theme.accentSoft : theme.surfaceElevated,
                            border: `1px solid ${isLit ? theme.accent : theme.hairline}`,
                            fontFamily: theme.sansFont,
                            fontSize: 22,
                            color: theme.text,
                          }}
                        >
                          <div
                            style={{
                              width: 9,
                              height: 9,
                              borderRadius: 5,
                              backgroundColor: theme.accent,
                              flexShrink: 0,
                            }}
                          />
                          <span>{b}</span>
                        </div>
                      );
                    })}
                  </div>
                </div>

                {isCodeMode ? (
                  <div
                    style={{
                      backgroundColor: '#0C0E14',
                      border: `1px solid ${theme.hairline}`,
                      borderRadius: 16,
                      padding: 22,
                      display: 'flex',
                      flexDirection: 'column',
                      justifyContent: 'space-between',
                      gap: 14,
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                      <span style={{ fontFamily: theme.monoFont, fontSize: 18, color: '#A1A1AA' }}>
                        auth_router.py
                      </span>
                      <span
                        style={{
                          transform: `scale(${interpolate(badgeSpring, [0, 1], [0.72, 1.0], {
                            extrapolateLeft: 'clamp',
                            extrapolateRight: 'clamp',
                          }).toFixed(3)})`,
                          opacity: badgeSpring,
                          padding: '6px 14px',
                          borderRadius: 999,
                          backgroundColor: 'rgba(16, 185, 129, 0.16)',
                          border: '1px solid rgba(52, 211, 153, 0.45)',
                          color: '#34D399',
                          fontFamily: theme.monoFont,
                          fontSize: 17,
                          fontWeight: 600,
                        }}
                      >
                        {scene.uiStatusBadge || '✓ Тесты пройдены'}
                      </span>
                    </div>
                    <div
                      style={{
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 7,
                        fontFamily: theme.monoFont,
                        fontSize: 18,
                        lineHeight: 1.45,
                      }}
                    >
                      {codeLines.map((ln, idx) => {
                        const lnProg = spring({
                          frame: Math.max(0, frame - (p60 + 4 + idx * 4)),
                          fps,
                          config: { damping: 18, stiffness: 170 },
                        });
                        const isDeco = ln.trim().startsWith('@');
                        const isKw =
                          ln.trim().startsWith('from ') || ln.trim().startsWith('async ') || ln.trim().startsWith('return ');
                        const col = isDeco ? '#60A5FA' : isKw ? '#C084FC' : '#E5E7EB';
                        const activeLine = Math.floor(Math.max(0, frame - (p60 + 6)) / 8) === idx;
                        return (
                          <div
                            key={idx}
                            style={{
                              opacity: lnProg,
                              color: col,
                              backgroundColor: activeLine ? 'rgba(59, 130, 246, 0.14)' : 'transparent',
                              borderRadius: 6,
                              padding: '2px 8px',
                              whiteSpace: 'pre',
                              overflow: 'hidden',
                              textOverflow: 'ellipsis',
                            }}
                          >
                            {ln || ' '}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                ) : (
                  <div
                    style={{
                      backgroundColor: theme.surface,
                      border: `1px solid ${theme.hairline}`,
                      borderRadius: 16,
                      padding: 24,
                      display: 'flex',
                      flexDirection: 'column',
                      justifyContent: 'space-between',
                    }}
                  >
                    <div style={{ fontFamily: theme.monoFont, fontSize: 22, color: theme.mutedText, marginBottom: 12 }}>
                      {chartLabel}
                    </div>
                    <div style={{ display: 'flex', alignItems: 'flex-end', gap: 14, height: 180, paddingTop: 12 }}>
                      {chartVals.map((val, idx) => {
                        const barProg = spring({
                          frame: Math.max(0, frame - (p60 + 4 + idx * 4)),
                          fps,
                          config: { damping: 15, stiffness: 150 },
                        });
                        const hPct = Math.max(12, Math.min(100, val)) * barProg;
                        return (
                          <div
                            key={idx}
                            style={{
                              flex: 1,
                              height: `${hPct.toFixed(1)}%`,
                              borderRadius: 8,
                              backgroundColor: idx === chartVals.length - 1 ? theme.accent : theme.accentSoft,
                              border: `1px solid ${theme.hairline}`,
                            }}
                          />
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            )}

            {frame >= p25 - 6 && frame <= p60 + 12 ? (
              <div
                style={{
                  position: 'absolute',
                  left: curX,
                  top: curY,
                  pointerEvents: 'none',
                  transform: `scale(${clickPulse.toFixed(3)})`,
                  opacity: interpolate(frame, [p60, p60 + 12], [1, 0], {
                    extrapolateLeft: 'clamp',
                    extrapolateRight: 'clamp',
                  }),
                }}
              >
                <svg width="28" height="28" viewBox="0 0 24 24" fill="none">
                  <path
                    d="M4 3L19.5 11.2L12.4 13.5L9.8 20.5L4 3Z"
                    fill="#FFFFFF"
                    stroke="#050507"
                    strokeWidth="1.6"
                    strokeLinejoin="round"
                  />
                </svg>
              </div>
            ) : null}
          </div>
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
