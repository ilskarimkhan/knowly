import React from 'react';
import { AbsoluteFill, Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from 'remotion';
import { CameraRig } from '../components/CameraRig';
import { MaskedKineticText } from '../components/MaskedKineticText';
import { AmbientLightMesh } from '../kit/AmbientLightMesh';
import { VisualPresetTheme } from '../presets';
import { TimelineScene } from '../schema';
import { ensureWcagTextContrast, expoInOut } from '../utils/easing';

interface SceneProps {
  scene: TimelineScene;
  theme: VisualPresetTheme;
  musicFile?: string;
}

export const BrandLockupScene: React.FC<SceneProps> = ({ scene, theme, musicFile }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isVertical = height > width;

  const safeAccent = ensureWcagTextContrast(theme.accent, theme.bg, 4.5);
  const lineProg = interpolate(frame, [0, 16], [0, 1], {
    easing: expoInOut,
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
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
      <AmbientLightMesh
        palette={{
          bg: theme.bg,
          primary: theme.accent,
          secondary: theme.accentSecondary,
          accent: safeAccent,
          ink: theme.text,
        }}
        mode={theme.isDark ? 'dark' : 'light'}
        musicFile={musicFile}
        intensity={0.85}
      />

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
                padding: '20px 52px',
                borderRadius: 999,
                backgroundColor: theme.text,
                color: theme.bg,
                fontFamily: theme.sansFont,
                fontSize: isVertical ? 30 : 30,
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
                fontFamily: theme.sansFont,
                fontSize: 28,
                letterSpacing: '0.02em',
                color: '#D4D4D8',
                fontWeight: 500,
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
