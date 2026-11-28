import React from 'react';
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';
import { CameraRig } from '../components/CameraRig';
import { FluidAuraCanvas } from '../components/FluidAuraCanvas';
import { MaskedKineticText } from '../components/MaskedKineticText';
import { VisualPresetTheme } from '../presets';
import { TimelineScene } from '../schema';

interface SceneProps {
  scene: TimelineScene;
  theme: VisualPresetTheme;
  musicFile?: string;
}

export const FluidAuraScene: React.FC<SceneProps> = ({ scene, theme, musicFile }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isVertical = height > width;

  const badgeProg = spring({ frame, fps, config: { damping: 16, stiffness: 170 } });
  const subOp = interpolate(frame, [6, 20], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      <FluidAuraCanvas
        theme={theme}
        variant={scene.noiseVariant === 'grid_3d' ? 'grid_3d' : 'fluid_mesh'}
        musicFile={musicFile}
        intensity={1.4}
      />

      <CameraRig startScale={0.99} endScale={1.045}>
        <AbsoluteFill
          style={{
            padding: `${isVertical ? 140 : 90}px ${isVertical ? 76 : 150}px`,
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
                opacity: badgeProg,
                padding: '10px 22px',
                borderRadius: 999,
                border: `1px solid ${theme.hairline}`,
                backgroundColor: theme.surface,
                fontFamily: theme.monoFont,
                fontSize: isVertical ? 22 : 22,
                letterSpacing: '0.14em',
                color: theme.accent,
                marginBottom: 30,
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
            fontSize={isVertical ? 88 : 108}
            lineHeight={1.04}
            align="center"
            staggerFrames={2}
            startFrame={1}
            blurDissolve={true}
            maxWidth={isVertical ? 880 : 1420}
          />

          {scene.subline ? (
            <div
              style={{
                marginTop: 30,
                opacity: subOp,
                fontFamily: theme.sansFont,
                fontSize: isVertical ? 32 : 30,
                color: theme.mutedText,
                maxWidth: isVertical ? 820 : 960,
                lineHeight: 1.4,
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
