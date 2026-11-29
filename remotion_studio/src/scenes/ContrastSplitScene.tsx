import React from 'react';
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';
import { CameraRig } from '../components/CameraRig';
import { KineticText } from '../components/KineticText';
import { resolveSurfaceTheme, VisualPresetTheme } from '../presets';
import { TimelineScene } from '../schema';

interface SceneProps {
  scene: TimelineScene;
  theme: VisualPresetTheme;
  musicFile?: string;
}

/** Full-screen dynamic Before -> After curtain sweep (replaces flat two-card slide). */
export const ContrastSplitScene: React.FC<SceneProps> = ({ scene, theme }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isVertical = height > width;
  const sceneDur = Math.max(30, scene.durationInFrames || 90);

  const darkTheme = resolveSurfaceTheme(theme.id, 'dark', { visualWorld: theme.visualWorld });
  const lightTheme = resolveSurfaceTheme(theme.id, 'light', { visualWorld: theme.visualWorld });

  const wipeFrame = Math.max(18, Math.floor(sceneDur * 0.42));
  const wipeProg = spring({
    frame: Math.max(0, frame - wipeFrame),
    fps,
    config: { damping: 19, stiffness: 145, mass: 0.85 },
  });
  // Clean solid full-screen curtain sweeping up from 100% down to 0%
  const afterTopPct = interpolate(wipeProg, [0, 1], [100, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const beforeLines =
    scene.beforeLines.length > 0 ? scene.beforeLines : ['Долгий разбор чужого кода', 'Ручная сборка шаблонного кода', 'Потерянный контекст проекта'];
  const afterLines =
    scene.afterLines.length > 0 ? scene.afterLines : ['Чистый код без рутины', 'Понимает весь репозиторий', 'Тесты готовы сразу'];

  return (
    <AbsoluteFill style={{ backgroundColor: darkTheme.bg, overflow: 'hidden' }}>
      {/* PHASE 1: Full-screen cluttered dark 'Before' world */}
      <CameraRig startScale={1.0} endScale={1.04} panY={5} cameraBoost={scene.cameraBoost ?? 1.0} durationInFrames={scene.durationInFrames}>
        <AbsoluteFill
          style={{
            backgroundColor: darkTheme.bg,
            padding: `${isVertical ? 120 : 84}px ${isVertical ? 72 : 136}px`,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
          }}
        >
          <div
            style={{
              fontFamily: darkTheme.sansFont,
              fontSize: 28,
              fontWeight: 700,
              letterSpacing: '0.06em',
              color: '#F87171',
              textTransform: 'uppercase',
              marginBottom: 24,
            }}
          >
            {scene.beforeLabel || 'Раньше'}
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 28, maxWidth: isVertical ? 900 : 1200 }}>
            {beforeLines.slice(0, 3).map((ln, idx) => {
              const op = spring({ frame: Math.max(0, frame - idx * 4), fps, config: { damping: 18, stiffness: 180 } });
              return (
                <div
                  key={idx}
                  style={{
                    opacity: op,
                    fontFamily: darkTheme.displayFont,
                    fontSize: isVertical ? 54 : 68,
                    fontWeight: 600,
                    color: darkTheme.mutedText,
                    textDecoration: 'line-through',
                    textDecorationColor: 'rgba(239,68,68,0.65)',
                    lineHeight: 1.2,
                  }}
                >
                  {ln}
                </div>
              );
            })}
          </div>
        </AbsoluteFill>
      </CameraRig>

      {/* PHASE 2: Clean opaque full-screen light curtain sweeping UP cleanly into the 'After' solution */}
      <AbsoluteFill
        style={{
          backgroundColor: lightTheme.bg,
          transform: `translateY(${afterTopPct.toFixed(2)}%)`,
          borderTop: `3px solid ${lightTheme.accent}`,
          overflow: 'hidden',
        }}
      >
        <CameraRig startScale={1.0} endScale={1.045} panY={-5} cameraBoost={scene.cameraBoost ?? 1.0} durationInFrames={scene.durationInFrames}>
          <AbsoluteFill
            style={{
              padding: `${isVertical ? 120 : 84}px ${isVertical ? 72 : 136}px`,
              display: 'flex',
              flexDirection: 'column',
              justifyContent: 'center',
            }}
          >
            <div
              style={{
                fontFamily: lightTheme.sansFont,
                fontSize: 28,
                letterSpacing: '0.06em',
                color: lightTheme.accent,
                fontWeight: 800,
                textTransform: 'uppercase',
                marginBottom: 18,
              }}
            >
              {scene.afterLabel || 'Теперь'}
            </div>
            <div style={{ marginBottom: 34 }}>
              <KineticText
                text={scene.headline}
                accentWord={scene.accentWord}
                theme={lightTheme}
                fontSize={isVertical ? 68 : 82}
                lineHeight={1.18}
                align="left"
                startFrame={wipeFrame}
                textAnimation="beat_punch"
                emphasisStyle="accent_color"
              />
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 22, maxWidth: isVertical ? 900 : 1160 }}>
              {afterLines.slice(0, 3).map((ln, idx) => {
                const rowProg = spring({
                  frame: Math.max(0, frame - (wipeFrame + 6 + idx * 5)),
                  fps,
                  config: { damping: 16, stiffness: 185 },
                });
                const rowX = interpolate(rowProg, [0, 1], [32, 0], {
                  extrapolateLeft: 'clamp',
                  extrapolateRight: 'clamp',
                });
                return (
                  <div
                    key={idx}
                    style={{
                      opacity: rowProg,
                      transform: `translateX(${rowX.toFixed(1)}px)`,
                      display: 'flex',
                      alignItems: 'center',
                      gap: 18,
                      fontFamily: lightTheme.sansFont,
                      fontSize: isVertical ? 34 : 38,
                      fontWeight: 600,
                      color: lightTheme.text,
                      paddingBottom: 14,
                      borderBottom: `1px solid ${lightTheme.hairline}`,
                    }}
                  >
                    <span style={{ color: lightTheme.accent, fontWeight: 800 }}>+</span>
                    <span>{ln}</span>
                  </div>
                );
              })}
            </div>
          </AbsoluteFill>
        </CameraRig>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
