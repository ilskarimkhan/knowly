import React from 'react';
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';
import { AbstractNoiseCanvas } from '../components/AbstractNoiseCanvas';
import { CameraRig } from '../components/CameraRig';
import { MaskedKineticText } from '../components/MaskedKineticText';
import { VisualPresetTheme } from '../presets';
import { TimelineScene } from '../schema';

interface SceneProps {
  scene: TimelineScene;
  theme: VisualPresetTheme;
  musicFile?: string;
}

export const AbstractRevealScene: React.FC<SceneProps> = ({ scene, theme, musicFile }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isVertical = height > width;

  const badgeSpring = spring({
    frame,
    fps,
    config: { damping: 14, stiffness: 160, mass: 0.7 },
  });
  const badgeScale = interpolate(badgeSpring, [0, 1], [0.88, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const subOpacity = interpolate(frame, [10, 26], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      <AbstractNoiseCanvas theme={theme} variant={scene.noiseVariant || 'orbits'} musicFile={musicFile} intensity={1.35} />

      <CameraRig startScale={0.99} endScale={1.045}>
        <AbsoluteFill
          style={{
            padding: `${isVertical ? 140 : 90}px ${isVertical ? 76 : 140}px`,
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
                transform: `scale(${badgeScale.toFixed(4)})`,
                padding: '9px 20px',
                borderRadius: 999,
                border: `1px solid ${theme.hairline}`,
                backgroundColor: theme.surface,
                fontFamily: theme.monoFont,
                fontSize: isVertical ? 18 : 16,
                letterSpacing: '0.20em',
                color: theme.accent,
                marginBottom: 34,
                textTransform: 'uppercase',
              }}
            >
              {scene.eyebrow}
            </div>
          ) : null}

          <MaskedKineticText
            text={scene.headline}
            accentWord={scene.accentWord}
            theme={theme}
            fontSize={isVertical ? 84 : 104}
            lineHeight={1.04}
            align="center"
            staggerFrames={3}
            startFrame={2}
            maxWidth={isVertical ? 880 : 1400}
          />

          {scene.subline ? (
            <div
              style={{
                marginTop: 32,
                opacity: subOpacity,
                fontFamily: theme.sansFont,
                fontSize: isVertical ? 31 : 29,
                color: theme.mutedText,
                maxWidth: isVertical ? 820 : 940,
                lineHeight: 1.42,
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
