import React from 'react';
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';
import { CameraRig } from '../components/CameraRig';
import { MaskedKineticText } from '../components/MaskedKineticText';
import { VisualPresetTheme } from '../presets';
import { TimelineScene } from '../schema';

interface SceneProps {
  scene: TimelineScene;
  theme: VisualPresetTheme;
  musicFile?: string;
}

export const ContrastSplitScene: React.FC<SceneProps> = ({ scene, theme }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isVertical = height > width;

  // Clean whole-card spring entrance (NO clip-path cutting through letters!)
  const afterProg = spring({
    frame: Math.max(0, frame - 6),
    fps,
    config: { damping: 16, stiffness: 155, mass: 0.8 },
  });
  const afterOpacity = interpolate(afterProg, [0, 1], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const afterScale = interpolate(afterProg, [0, 1], [0.94, 1.0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const afterY = interpolate(afterProg, [0, 1], [24, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const beforeLines =
    scene.beforeLines.length > 0 ? scene.beforeLines : ['Разрозненные заметки', 'Ручная рутина', 'Потерянный контекст'];
  const afterLines =
    scene.afterLines.length > 0 ? scene.afterLines : ['Чёткий контекст', 'Быстрая генерация', 'Готовый результат'];

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      <CameraRig startScale={1.0} endScale={1.045} cameraBoost={scene.cameraBoost ?? 1.0}>
        <AbsoluteFill
          style={{
            padding: `${isVertical ? 110 : 60}px ${isVertical ? 68 : 96}px`,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
          }}
        >
          <div style={{ marginBottom: 40 }}>
            <MaskedKineticText
              text={scene.headline}
              accentWord={scene.accentWord}
              theme={theme}
              fontSize={isVertical ? 72 : 86}
              lineHeight={1.16}
              align="left"
              staggerFrames={2}
              startFrame={0}
              instantFirstFrame={true}
            />
          </div>

          <div
            style={{
              display: 'grid',
              gridTemplateColumns: isVertical ? '1fr' : '1fr 1fr',
              gap: isVertical ? 28 : 34,
              width: '100%',
            }}
          >
            {/* BEFORE panel */}
            <div
              style={{
                backgroundColor: theme.surface,
                border: `1px solid ${theme.hairline}`,
                borderRadius: 24,
                padding: isVertical ? 36 : 48,
                minHeight: isVertical ? undefined : 420,
                display: 'flex',
                flexDirection: 'column',
                justifyContent: 'space-between',
              }}
            >
              <div
                style={{
                  fontFamily: theme.monoFont,
                  fontSize: 22,
                  fontWeight: 600,
                  color: theme.mutedText,
                  letterSpacing: '0.12em',
                  marginBottom: 28,
                  textTransform: 'uppercase',
                }}
              >
                {scene.beforeLabel || 'Раньше'}
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 22, flex: 1, justifyContent: 'center' }}>
                {beforeLines.slice(0, 3).map((line, i) => (
                  <div
                    key={i}
                    style={{
                      fontFamily: theme.sansFont,
                      fontSize: isVertical ? 28 : 29,
                      color: theme.mutedText,
                      paddingBottom: 18,
                      borderBottom: `1px solid ${theme.hairline}`,
                    }}
                  >
                    — {line}
                  </div>
                ))}
              </div>
            </div>

            {/* AFTER panel: whole-card spring entrance + staggered highlighted '+' lines */}
            <div
              style={{
                opacity: afterOpacity,
                transform: `scale(${afterScale.toFixed(4)}) translateY(${afterY.toFixed(1)}px)`,
                backgroundColor: theme.surfaceElevated,
                border: `2px solid ${theme.accent}`,
                borderRadius: 24,
                padding: isVertical ? 36 : 48,
                minHeight: isVertical ? undefined : 420,
                display: 'flex',
                flexDirection: 'column',
                justifyContent: 'space-between',
                boxShadow: theme.isDark ? '0 24px 64px rgba(0,0,0,0.45)' : '0 18px 46px rgba(17,18,22,0.08)',
              }}
            >
              <div
                style={{
                  fontFamily: theme.monoFont,
                  fontSize: 22,
                  fontWeight: 700,
                  color: theme.accent,
                  letterSpacing: '0.12em',
                  marginBottom: 28,
                  textTransform: 'uppercase',
                }}
              >
                {scene.afterLabel || 'Теперь'}
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 18, flex: 1, justifyContent: 'center' }}>
                {afterLines.slice(0, 3).map((line, i) => {
                  const rowProg = spring({
                    frame: Math.max(0, frame - (14 + i * 7)),
                    fps,
                    config: { damping: 16, stiffness: 175, mass: 0.7 },
                  });
                  const rowY = interpolate(rowProg, [0, 1], [16, 0], {
                    extrapolateLeft: 'clamp',
                    extrapolateRight: 'clamp',
                  });
                  const glowActive = frame >= 18 + i * 7 && frame <= 38 + i * 7;
                  return (
                    <div
                      key={i}
                      style={{
                        opacity: rowProg,
                        transform: `translateY(${rowY.toFixed(1)}px)`,
                        fontFamily: theme.sansFont,
                        fontSize: isVertical ? 30 : 30,
                        fontWeight: 600,
                        color: theme.text,
                        padding: '12px 16px',
                        borderRadius: 12,
                        backgroundColor: glowActive ? theme.accentSoft : 'transparent',
                        borderBottom: `1px solid ${theme.hairline}`,
                      }}
                    >
                      <span style={{ color: theme.accent, marginRight: 10 }}>+</span>
                      {line}
                    </div>
                  );
                })}
              </div>
            </div>
          </div>
        </AbsoluteFill>
      </CameraRig>
    </AbsoluteFill>
  );
};
