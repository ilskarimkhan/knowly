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

export const BrandLockupScene: React.FC<SceneProps> = ({ scene, theme, musicFile }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isVertical = height > width;

  const markProg = spring({
    frame,
    fps,
    config: { damping: 15, stiffness: 150, mass: 0.8 },
  });
  const markScale = interpolate(markProg, [0, 1], [0.85, 1.0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const ctaProg = spring({
    frame: Math.max(0, frame - 14),
    fps,
    config: { damping: 17, stiffness: 145 },
  });
  const ctaY = interpolate(ctaProg, [0, 1], [18, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      <AbstractNoiseCanvas theme={theme} variant="dot_grid" musicFile={musicFile} intensity={0.9} />

      <CameraRig startScale={0.99} endScale={1.03}>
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
          {/* Minimal architectural brand mark */}
          <div
            style={{
              transform: `scale(${markScale.toFixed(4)})`,
              opacity: markProg,
              width: 76,
              height: 76,
              borderRadius: 20,
              border: `1.5px solid ${theme.accent}`,
              backgroundColor: theme.surfaceElevated,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              marginBottom: 32,
            }}
          >
            <svg width="36" height="36" viewBox="0 0 36 36" fill="none">
              <path d="M18 4L30 11V25L18 32L6 25V11L18 4Z" stroke={theme.accent} strokeWidth="2.2" />
              <circle cx="18" cy="18" r="4.5" fill={theme.text} />
            </svg>
          </div>

          <MaskedKineticText
            text={scene.headline}
            accentWord={scene.accentWord}
            theme={theme}
            fontSize={isVertical ? 96 : 114}
            lineHeight={1.02}
            align="center"
            staggerFrames={3}
            startFrame={2}
          />

          {scene.subline ? (
            <div
              style={{
                opacity: ctaProg,
                marginTop: 22,
                fontFamily: theme.sansFont,
                fontSize: isVertical ? 30 : 28,
                color: theme.mutedText,
                maxWidth: 820,
                lineHeight: 1.4,
              }}
            >
              {scene.subline}
            </div>
          ) : null}

          {scene.ctaText ? (
            <div
              style={{
                opacity: ctaProg,
                transform: `translateY(${ctaY.toFixed(1)}px)`,
                marginTop: 42,
                padding: '18px 42px',
                borderRadius: 999,
                backgroundColor: theme.text,
                color: theme.bg,
                fontFamily: theme.sansFont,
                fontSize: isVertical ? 26 : 24,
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
                marginTop: 18,
                fontFamily: theme.monoFont,
                fontSize: 15,
                letterSpacing: '0.16em',
                color: theme.mutedText,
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
