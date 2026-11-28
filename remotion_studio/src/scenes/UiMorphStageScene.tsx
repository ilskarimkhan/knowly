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
  const { fps, width, height, durationInFrames } = useVideoConfig();
  const isVertical = height > width;

  // 3-phase camera choreography:
  // Phase 1 (0..18): wide 3D perspective establish (scale 0.96 -> 1.0)
  // Phase 2 (18..62): zoom in to scale 1.24 focused on prompt bar + action button during typing & click
  // Phase 3 (62..end): smooth pull-back to scale 1.04 (gently drifting to 1.07) when result appears
  const boost = Math.max(0.8, scene.cameraBoost ?? 1.0);
  const entry = spring({ frame, fps, config: { damping: 18, stiffness: 160, mass: 0.8 } });
  const zoomInProg = interpolate(frame, [16, 36], [0, 1], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' });
  const pullBackProg = interpolate(frame, [60, 90], [0, 1], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' });
  const tailPush = interpolate(frame, [90, Math.max(91, durationInFrames - 1)], [0, 0.03 * boost], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const stageScale =
    interpolate(entry, [0, 1], [0.96, 1.0]) + zoomInProg * 0.24 * boost - pullBackProg * 0.2 * boost + tailPush;
  const stagePanY = zoomInProg * (isVertical ? 74 : 58) * boost - pullBackProg * (isVertical ? 74 : 58) * boost;

  const settle = interpolate(frame, [10, 66], [0, 1], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' });
  const rotX = interpolate(settle, [0, 1], [8.5, 1.4]);
  const rotY = interpolate(settle, [0, 1], [-7.5, -1.0]);

  const promptText = scene.uiPrompt || 'Собери FastAPI роут авторизации с JWT';
  const typeProg = interpolate(frame, [14, 52], [0, promptText.length], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const typedPrompt = promptText.slice(0, Math.floor(typeProg));
  const caretBlink = Math.floor(frame / 9) % 2 === 0;

  const winW = isVertical ? 910 : 1280;
  const cursorT = interpolate(frame, [24, 54], [0, 1], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' });
  const startX = winW * 0.72;
  const startY = 420;
  const btnX = winW - 96;
  const btnY = 128;
  const curX = cubicBezier(startX, startX - 180, btnX + 35, btnX, cursorT);
  const curY = cubicBezier(startY, startY - 110, btnY + 130, btnY, cursorT);

  const clickPulse =
    frame >= 54 && frame <= 62
      ? interpolate(frame, [54, 57, 62], [1, 0.86, 1], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' })
      : 1;

  const outputReveal = spring({
    frame: Math.max(0, frame - 58),
    fps,
    config: { damping: 16, stiffness: 165, mass: 0.75 },
  });
  const outOpacity = interpolate(outputReveal, [0, 1], [0, 1], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' });
  const outY = interpolate(outputReveal, [0, 1], [22, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' });

  const activeBulletIdx = frame < 86 ? -1 : Math.floor((frame - 86) / 16) % 3;

  const bullets =
    scene.uiOutputBullets.length > 0
      ? scene.uiOutputBullets.slice(0, 3)
      : ['Понимает архитектуру кода', 'Генерирует модули и тесты', 'Проверяет результат сразу'];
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

  const workspaceLabel = scene.uiWorkspaceLabel || `${scene.headline.split(' ')[0]} · среда работы`;
  const actionLabel = scene.uiActionLabel || 'Собрать';
  const chartLabel = scene.uiChartLabel || 'Динамика результата';

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      <AbsoluteFill
        style={{
          padding: `${isVertical ? 110 : 56}px ${isVertical ? 70 : 110}px`,
          display: 'flex',
          flexDirection: 'column',
          justifyContent: 'center',
          alignItems: 'center',
          transform: `scale(${stageScale.toFixed(4)}) translateY(${stagePanY.toFixed(1)}px)`,
          transformOrigin: 'center center',
        }}
      >
        <div style={{ marginBottom: isVertical ? 32 : 24, textAlign: 'center' }}>
          <MaskedKineticText
            text={scene.headline}
            accentWord={scene.accentWord}
            theme={theme}
            fontSize={isVertical ? 58 : 66}
            lineHeight={1.16}
            align="center"
            staggerFrames={2}
            startFrame={0}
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
              <div style={{ fontFamily: theme.monoFont, fontSize: 22, color: theme.mutedText }}>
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
                border: `1px solid ${zoomInProg > 0.3 && pullBackProg < 0.7 ? theme.accent : theme.hairline}`,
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
                  gridTemplateColumns: isVertical ? '1fr' : '1.08fr 1.12fr',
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
                        frame: Math.max(0, frame - (62 + i * 5)),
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
                          frame: Math.max(0, frame - (64 + idx * 4)),
                          fps,
                          config: { damping: 18, stiffness: 170 },
                        });
                        const isDeco = ln.trim().startsWith('@');
                        const isKw = ln.trim().startsWith('from ') || ln.trim().startsWith('async ') || ln.trim().startsWith('return ');
                        const col = isDeco ? '#60A5FA' : isKw ? '#C084FC' : '#E5E7EB';
                        return (
                          <div
                            key={idx}
                            style={{
                              opacity: lnProg,
                              color: col,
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
                    <div
                      style={{
                        fontFamily: theme.monoFont,
                        fontSize: 22,
                        color: theme.mutedText,
                        marginBottom: 12,
                      }}
                    >
                      {chartLabel}
                    </div>
                    <div style={{ display: 'flex', alignItems: 'flex-end', gap: 14, height: 180, paddingTop: 12 }}>
                      {chartVals.map((val, idx) => {
                        const barProg = spring({
                          frame: Math.max(0, frame - (64 + idx * 4)),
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

            {frame >= 20 && frame <= 74 ? (
              <div
                style={{
                  position: 'absolute',
                  left: curX,
                  top: curY,
                  pointerEvents: 'none',
                  transform: `scale(${clickPulse.toFixed(3)})`,
                  opacity: interpolate(frame, [62, 74], [1, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' }),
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
