import React from 'react';
import { AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig } from 'remotion';
import { CameraRig } from '../components/CameraRig';
import { MaskedKineticText } from '../components/MaskedKineticText';
import { VisualPresetTheme } from '../presets';
import { TimelineScene } from '../schema';

interface SceneProps {
  scene: TimelineScene;
  theme: VisualPresetTheme;
  musicFile?: string;
}

export const KineticHookScene: React.FC<SceneProps> = ({ scene, theme }) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const isVertical = height > width;
  const padX = isVertical ? 84 : 150;
  const headlineSize = isVertical ? 88 : 108;

  const eyebrowOpacity = interpolate(frame, [0, 12], [0.72, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const subOpacity = interpolate(frame, [4, 20], [0.25, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const subY = interpolate(frame, [4, 20], [14, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const ruleW = interpolate(frame, [0, 22], [36, 96], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      <CameraRig startScale={1.0} endScale={1.045}>
        {/* Subtle structural corner hairline frame — no neon glow */}
        <AbsoluteFill
          style={{
            padding: `${isVertical ? 140 : 88}px ${padX}px`,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
            alignItems: 'center',
            textAlign: 'center',
          }}
        >
          {scene.eyebrow ? (
            <div
              style={{
                opacity: eyebrowOpacity,
                fontFamily: theme.monoFont,
                fontSize: isVertical ? 20 : 18,
                fontWeight: 500,
                letterSpacing: '0.24em',
                textTransform: 'uppercase',
                color: theme.accent,
                marginBottom: 28,
              }}
            >
              {scene.eyebrow}
            </div>
          ) : null}

          <MaskedKineticText
            text={scene.headline}
            accentWord={scene.accentWord}
            theme={theme}
            fontSize={headlineSize}
            lineHeight={1.04}
            align="center"
            staggerFrames={3}
            instantFirstFrame={true}
            maxWidth={isVertical ? 900 : 1480}
          />

          <div
            style={{
              width: ruleW,
              height: 2,
              backgroundColor: theme.accent,
              marginTop: 40,
              marginBottom: 32,
              opacity: 0.9,
            }}
          />

          {scene.subline ? (
            <div
              style={{
                opacity: subOpacity,
                transform: `translateY(${subY}px)`,
                fontFamily: theme.sansFont,
                fontSize: isVertical ? 32 : 30,
                fontWeight: 400,
                lineHeight: 1.4,
                color: theme.mutedText,
                maxWidth: isVertical ? 840 : 1020,
              }}
            >
              {scene.subline}
            </div>
          ) : null}
        </AbsoluteFill>
      </CameraRig>
    </AbsoluteFill>
  );
};
