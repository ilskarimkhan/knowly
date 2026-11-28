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

  // Curtain wipe moves from 18% to 52% cleanly comparing Before -> After
  const wipeSpring = spring({
    frame: Math.max(0, frame - 8),
    fps,
    config: { damping: 18, stiffness: 115, mass: 0.9 },
  });
  const revealPct = interpolate(wipeSpring, [0, 1], [0, 100], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const beforeLines = scene.beforeLines.length > 0 ? scene.beforeLines : ['Разрозненные заметки', 'Долгий поиск решений'];
  const afterLines = scene.afterLines.length > 0 ? scene.afterLines : ['Чёткий план за секунды', 'Единый формат с графиками'];

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      <CameraRig startScale={1.0} endScale={1.035}>
        <AbsoluteFill
          style={{
            padding: `${isVertical ? 120 : 80}px ${isVertical ? 76 : 130}px`,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
          }}
        >
          <div style={{ marginBottom: 38 }}>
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
              fontSize={isVertical ? 64 : 72}
              align="left"
              staggerFrames={3}
              startFrame={0}
            />
          </div>

          <div
            style={{
              display: 'grid',
              gridTemplateColumns: isVertical ? '1fr' : '1fr 1fr',
              gap: 24,
            }}
          >
            {/* BEFORE panel */}
            <div
              style={{
                backgroundColor: theme.surface,
                border: `1px solid ${theme.hairline}`,
                borderRadius: 22,
                padding: isVertical ? 30 : 38,
                opacity: 0.84,
              }}
            >
              <div
                style={{
                  fontFamily: theme.monoFont,
                  fontSize: 16,
                  color: theme.mutedText,
                  letterSpacing: '0.16em',
                  marginBottom: 24,
                  textTransform: 'uppercase',
                }}
              >
                {scene.beforeLabel || 'До'}
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                {beforeLines.slice(0, 3).map((line, i) => (
                  <div
                    key={i}
                    style={{
                      fontFamily: theme.sansFont,
                      fontSize: isVertical ? 26 : 25,
                      color: theme.mutedText,
                      paddingBottom: 14,
                      borderBottom: `1px solid ${theme.hairline}`,
                    }}
                  >
                    — {line}
                  </div>
                ))}
              </div>
            </div>

            {/* AFTER panel unveiled via clip-path curtain */}
            <div
              style={{
                backgroundColor: theme.surfaceElevated,
                border: `1px solid ${theme.accent}`,
                borderRadius: 22,
                padding: isVertical ? 30 : 38,
                clipPath: `inset(0 ${(100 - revealPct).toFixed(1)}% 0 0 round 22px)`,
              }}
            >
              <div
                style={{
                  fontFamily: theme.monoFont,
                  fontSize: 16,
                  color: theme.accent,
                  letterSpacing: '0.16em',
                  marginBottom: 24,
                  textTransform: 'uppercase',
                }}
              >
                {scene.afterLabel || 'После'}
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                {afterLines.slice(0, 3).map((line, i) => (
                  <div
                    key={i}
                    style={{
                      fontFamily: theme.sansFont,
                      fontSize: isVertical ? 27 : 26,
                      fontWeight: 600,
                      color: theme.text,
                      paddingBottom: 14,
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
