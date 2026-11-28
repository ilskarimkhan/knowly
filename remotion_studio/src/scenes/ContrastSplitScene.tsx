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

  const wipeSpring = spring({
    frame: Math.max(0, frame - 6),
    fps,
    config: { damping: 18, stiffness: 135, mass: 0.85 },
  });
  const revealPct = interpolate(wipeSpring, [0, 1], [0, 100], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const beforeLines = scene.beforeLines.length > 0 ? scene.beforeLines : ['Разрозненные заметки', 'Ручная рутина'];
  const afterLines = scene.afterLines.length > 0 ? scene.afterLines : ['Чёткий контекст', 'Быстрый результат'];

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      <CameraRig startScale={1.0} endScale={1.04}>
        <AbsoluteFill
          style={{
            padding: `${isVertical ? 120 : 80}px ${isVertical ? 76 : 130}px`,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
          }}
        >
          <div style={{ marginBottom: 42 }}>
            <MaskedKineticText
              text={scene.headline}
              accentWord={scene.accentWord}
              theme={theme}
              fontSize={isVertical ? 68 : 78}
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
              gap: 28,
            }}
          >
            {/* BEFORE panel */}
            <div
              style={{
                backgroundColor: theme.surface,
                border: `1px solid ${theme.hairline}`,
                borderRadius: 22,
                padding: isVertical ? 32 : 42,
              }}
            >
              <div
                style={{
                  fontFamily: theme.monoFont,
                  fontSize: 22,
                  fontWeight: 600,
                  color: theme.mutedText,
                  letterSpacing: '0.12em',
                  marginBottom: 26,
                  textTransform: 'uppercase',
                }}
              >
                {scene.beforeLabel || 'Раньше'}
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
                {beforeLines.slice(0, 3).map((line, i) => (
                  <div
                    key={i}
                    style={{
                      fontFamily: theme.sansFont,
                      fontSize: isVertical ? 26 : 26,
                      color: theme.mutedText,
                      paddingBottom: 16,
                      borderBottom: `1px solid ${theme.hairline}`,
                    }}
                  >
                    — {line}
                  </div>
                ))}
              </div>
            </div>

            {/* AFTER panel unveiled cleanly via clip-path curtain */}
            <div
              style={{
                backgroundColor: theme.surfaceElevated,
                border: `1.5px solid ${theme.accent}`,
                borderRadius: 22,
                padding: isVertical ? 32 : 42,
                clipPath: `inset(0 ${(100 - revealPct).toFixed(1)}% 0 0 round 22px)`,
              }}
            >
              <div
                style={{
                  fontFamily: theme.monoFont,
                  fontSize: 22,
                  fontWeight: 600,
                  color: theme.accent,
                  letterSpacing: '0.12em',
                  marginBottom: 26,
                  textTransform: 'uppercase',
                }}
              >
                {scene.afterLabel || 'Теперь'}
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
                {afterLines.slice(0, 3).map((line, i) => (
                  <div
                    key={i}
                    style={{
                      fontFamily: theme.sansFont,
                      fontSize: isVertical ? 28 : 28,
                      fontWeight: 600,
                      color: theme.text,
                      paddingBottom: 16,
                      borderBottom: `1px solid ${theme.hairline}`,
                    }}
                  >
                    + {line}
                  </div>
                ))}
              </div>
            </div>
          </div>
        </AbsoluteFill>
      </CameraRig>
    </AbsoluteFill>
  );
};
