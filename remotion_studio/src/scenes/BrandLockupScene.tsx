import React from 'react';
import { AbsoluteFill, Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from 'remotion';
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

export const BrandLockupScene: React.FC<SceneProps> = ({ scene, theme, musicFile }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isVertical = height > width;

  const lineProg = spring({ frame, fps, config: { damping: 18, stiffness: 150, mass: 0.7 } });
  const lineW = interpolate(lineProg, [0, 1], [24, isVertical ? 140 : 180], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const ctaProg = spring({
    frame: Math.max(0, frame - 10),
    fps,
    config: { damping: 17, stiffness: 150 },
  });
  const ctaY = interpolate(ctaProg, [0, 1], [16, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      <FluidAuraCanvas theme={theme} variant="fluid_mesh" musicFile={musicFile} intensity={0.85} />

      <CameraRig startScale={0.99} endScale={1.035} durationInFrames={scene.durationInFrames}>
        <AbsoluteFill
          style={{
            padding: `${isVertical ? 140 : 90}px ${isVertical ? 80 : 160}px`,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
            alignItems: 'center',
            textAlign: 'center',
          }}
        >
          {/* Only render user logo image if uploaded; zero placeholder icons */}
          {scene.logoFile ? (
            <div style={{ marginBottom: 34, height: 84 }}>
              <Img src={staticFile(scene.logoFile)} style={{ height: 84, width: 'auto', objectFit: 'contain' }} />
            </div>
          ) : (
            <div
              style={{
                width: lineW,
                height: 2,
                backgroundColor: theme.accent,
                marginBottom: 34,
                opacity: lineProg,
              }}
            />
          )}

          {/* Oversized pure wordmark typography */}
          <MaskedKineticText
            text={scene.headline}
            accentWord={scene.accentWord}
            theme={theme}
            fontSize={isVertical ? 124 : 156}
            lineHeight={1.18}
            align="center"
            staggerFrames={2}
            startFrame={0}
            instantFirstFrame={true}
            textAnimation={scene.textAnimation}
            emphasisStyle={scene.emphasisStyle}
          />

          {scene.ctaText ? (
            <div
              style={{
                opacity: ctaProg,
                transform: `translateY(${ctaY.toFixed(1)}px)`,
                marginTop: 48,
                padding: '20px 48px',
                borderRadius: 999,
                backgroundColor: theme.text,
                color: theme.bg,
                fontFamily: theme.sansFont,
                fontSize: isVertical ? 28 : 26,
                fontWeight: 700,
                letterSpacing: '-0.01em',
              }}
            >
              {scene.ctaText}
            </div>
          ) : null}

          {scene.ctaSubtext ? (
            <div
              style={{
                opacity: ctaProg,
                marginTop: 22,
                fontFamily: theme.monoFont,
                fontSize: 22,
                letterSpacing: '0.12em',
                color: '#A1A1AA',
                textTransform: 'uppercase',
              }}
            >
              {scene.ctaSubtext}
            </div>
          ) : null}
        </AbsoluteFill>
      </CameraRig>
    </AbsoluteFill>
  );
};
