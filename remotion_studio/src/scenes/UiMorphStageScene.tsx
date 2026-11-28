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
import { CameraRig } from '../components/CameraRig';
import { MaskedKineticText } from '../components/MaskedKineticText';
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

export const UiMorphStageScene: React.FC<SceneProps> = ({ scene, theme }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isVertical = height > width;

  // Window enters with 3D perspective tilt and smoothly settles forward
  const entry = spring({ frame, fps, config: { damping: 18, stiffness: 130, mass: 0.9 } });
  const settle = interpolate(frame, [28, 72], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const rotX = interpolate(settle, [0, 1], [11, 2.5]);
  const rotY = interpolate(settle, [0, 1], [-10, -1.5]);
  const winScale = interpolate(entry, [0, 1], [0.91, 1.0]);

  // Typing ONLY allowed inside the live prompt input field!
  const promptText = scene.uiPrompt || 'Разбери домашку и сделай конспект с графиками';
  const typeProg = interpolate(frame, [10, 44], [0, promptText.length], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const visibleChars = Math.floor(typeProg);
  const typedPrompt = promptText.slice(0, visibleChars);
  const caretBlink = Math.floor(frame / 10) % 2 === 0;

  // Bezier cursor sweeps from bottom-right toward Generate button around frames 34..52
  const cursorT = interpolate(frame, [22, 48], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const winW = isVertical ? 900 : 1220;
  const startX = winW * 0.78;
  const startY = 470;
  const btnX = winW - 96;
  const btnY = 122;
  const curX = cubicBezier(startX, startX - 180, btnX + 40, btnX, cursorT);
  const curY = cubicBezier(startY, startY - 120, btnY + 140, btnY, cursorT);

  const clickPulse =
    frame >= 48 && frame <= 55
      ? interpolate(frame, [48, 51, 55], [1, 0.86, 1], {
          extrapolateLeft: 'clamp',
          extrapolateRight: 'clamp',
        })
      : 1;

  // Structured result cards & mini chart morph in right after click (frame >= 52)
  const outputReveal = spring({
    frame: Math.max(0, frame - 52),
    fps,
    config: { damping: 16, stiffness: 150, mass: 0.75 },
  });
  const outOpacity = interpolate(outputReveal, [0, 1], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const outY = interpolate(outputReveal, [0, 1], [24, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const bullets =
    scene.uiOutputBullets.length > 0
      ? scene.uiOutputBullets.slice(0, 3)
      : ['Пошаговое решение', 'Ключевые определения и формулы', 'Аналитический график'];
  const chartVals = scene.uiChartValues.length > 0 ? scene.uiChartValues.slice(0, 5) : [36, 58, 72, 86, 95];

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      <CameraRig startScale={1.0} endScale={1.035}>
        <AbsoluteFill
          style={{
            padding: `${isVertical ? 116 : 64}px ${isVertical ? 76 : 120}px`,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
            alignItems: 'center',
          }}
        >
          <div style={{ marginBottom: isVertical ? 36 : 28, textAlign: 'center' }}>
            {scene.eyebrow ? (
              <div
                style={{
                  fontFamily: theme.monoFont,
                  fontSize: 16,
                  letterSpacing: '0.2em',
                  color: theme.accent,
                  marginBottom: 12,
                }}
              >
                {scene.eyebrow}
              </div>
            ) : null}
            <MaskedKineticText
              text={scene.headline}
              accentWord={scene.accentWord}
              theme={theme}
              fontSize={isVertical ? 60 : 64}
              align="center"
              staggerFrames={2}
              startFrame={0}
            />
          </div>

          {/* 3D Perspective Stage */}
          <div style={{ perspective: 1400, width: winW, maxWidth: '100%' }}>
            <div
              style={{
                position: 'relative',
                backgroundColor: theme.surfaceElevated,
                border: `1px solid ${theme.hairline}`,
                borderRadius: 24,
                padding: isVertical ? 28 : 34,
                transform: `scale(${winScale.toFixed(4)}) rotateX(${rotX.toFixed(2)}deg) rotateY(${rotY.toFixed(2)}deg)`,
                boxShadow: theme.isDark
                  ? '0 32px 90px rgba(0, 0, 0, 0.65)'
                  : '0 26px 70px rgba(17, 19, 24, 0.12)',
              }}
            >
              {/* Window Top Chrome */}
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  paddingBottom: 20,
                  marginBottom: 22,
                  borderBottom: `1px solid ${theme.hairline}`,
                }}
              >
                <div style={{ display: 'flex', gap: 10 }}>
                  <div style={{ width: 12, height: 12, borderRadius: 6, backgroundColor: theme.hairline }} />
                  <div style={{ width: 12, height: 12, borderRadius: 6, backgroundColor: theme.hairline }} />
                  <div style={{ width: 12, height: 12, borderRadius: 6, backgroundColor: theme.hairline }} />
                </div>
                <div
                  style={{
                    fontFamily: theme.monoFont,
                    fontSize: 15,
                    color: theme.mutedText,
                  }}
                >
                  workspace / studio
                </div>
              </div>

              {/* Prompt Input Field */}
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 16,
                  padding: '16px 20px',
                  borderRadius: 14,
                  backgroundColor: theme.surface,
                  border: `1px solid ${theme.hairline}`,
                  marginBottom: 24,
                }}
              >
                <div
                  style={{
                    fontFamily: theme.monoFont,
                    fontSize: isVertical ? 22 : 21,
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
                    padding: '10px 20px',
                    borderRadius: 10,
                    backgroundColor: theme.accent,
                    color: '#FFFFFF',
                    fontFamily: theme.sansFont,
                    fontWeight: 600,
                    fontSize: 17,
                    whiteSpace: 'nowrap',
                  }}
                >
                  Собрать
                </div>
              </div>

              {/* Either User Screenshot w/ Callout Zoom or Structured Output Cards */}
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
                  <Img
                    src={staticFile(scene.uiScreenshotFile)}
                    style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                  />
                </div>
              ) : (
                <div
                  style={{
                    opacity: outOpacity,
                    transform: `translateY(${outY.toFixed(1)}px)`,
                    display: 'grid',
                    gridTemplateColumns: isVertical ? '1fr' : '1.25fr 1fr',
                    gap: 20,
                  }}
                >
                  {/* Structured Output Notes Card */}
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
                        fontSize: 22,
                        fontWeight: 600,
                        color: theme.text,
                        marginBottom: 16,
                      }}
                    >
                      {scene.uiOutputTitle || 'Структурированный разбор'}
                    </div>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                      {bullets.map((b, i) => {
                        const rowProg = spring({
                          frame: Math.max(0, frame - (56 + i * 5)),
                          fps,
                          config: { damping: 18, stiffness: 170 },
                        });
                        return (
                          <div
                            key={i}
                            style={{
                              opacity: rowProg,
                              display: 'flex',
                              alignItems: 'center',
                              gap: 12,
                              padding: '10px 14px',
                              borderRadius: 10,
                              backgroundColor: theme.surfaceElevated,
                              border: `1px solid ${theme.hairline}`,
                              fontFamily: theme.sansFont,
                              fontSize: 18,
                              color: theme.text,
                            }}
                          >
                            <div
                              style={{
                                width: 8,
                                height: 8,
                                borderRadius: 4,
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

                  {/* Animated Bar Chart Card */}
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
                    <div
                      style={{
                        fontFamily: theme.monoFont,
                        fontSize: 15,
                        color: theme.mutedText,
                        marginBottom: 12,
                      }}
                    >
                      VISUAL CHART OUTPUT
                    </div>
                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'flex-end',
                        gap: 14,
                        height: 175,
                        paddingTop: 12,
                      }}
                    >
                      {chartVals.map((val, idx) => {
                        const barProg = spring({
                          frame: Math.max(0, frame - (58 + idx * 4)),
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
                </div>
              )}

              {/* Smooth Bezier Cursor */}
              {frame >= 18 && frame <= 68 ? (
                <div
                  style={{
                    position: 'absolute',
                    left: curX,
                    top: curY,
                    pointerEvents: 'none',
                    transform: `scale(${clickPulse.toFixed(3)})`,
                    opacity: interpolate(frame, [56, 68], [1, 0], {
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
      </CameraRig>
    </AbsoluteFill>
  );
};
