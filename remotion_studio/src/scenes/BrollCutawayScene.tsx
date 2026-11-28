import React from 'react';
import {
  AbsoluteFill,
  OffthreadVideo,
  interpolate,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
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

export const BrollCutawayScene: React.FC<SceneProps> = ({ scene, theme, musicFile }) => {
  const frame = useCurrentFrame();
  const { width, height, durationInFrames } = useVideoConfig();
  const isVertical = height > width;
  const padX = isVertical ? 84 : 150;

  const videoScale = interpolate(frame, [0, Math.max(1, durationInFrames - 1)], [1.03, 1.1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const subOpacity = interpolate(frame, [8, 22], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const hasBroll = Boolean(scene.brollFile);

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      {hasBroll && scene.brollFile ? (
        <AbsoluteFill style={{ transform: `scale(${videoScale.toFixed(4)})` }}>
          <OffthreadVideo
            muted
            src={staticFile(scene.brollFile)}
            style={{ width: '100%', height: '100%', objectFit: 'cover' }}
          />
          <AbsoluteFill
            style={{
              backgroundColor: theme.isDark ? 'rgba(5, 5, 7, 0.56)' : 'rgba(244, 239, 230, 0.72)',
            }}
          />
        </AbsoluteFill>
      ) : (
        <AbstractNoiseCanvas theme={theme} variant="ribbons" musicFile={musicFile} intensity={1.05} />
      )}

      <CameraRig startScale={1.0} endScale={1.035}>
        <AbsoluteFill
          style={{
            padding: `${isVertical ? 140 : 96}px ${padX}px`,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
            alignItems: 'flex-start',
          }}
        >
          {scene.eyebrow ? (
            <div
              style={{
                fontFamily: theme.monoFont,
                fontSize: isVertical ? 20 : 17,
                fontWeight: 500,
                letterSpacing: '0.22em',
                color: theme.accent,
                marginBottom: 22,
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
            fontSize={isVertical ? 82 : 96}
            lineHeight={1.06}
            align="left"
            staggerFrames={3}
            startFrame={2}
            maxWidth={isVertical ? 880 : 1240}
          />

          {scene.subline ? (
            <div
              style={{
                marginTop: 28,
                opacity: subOpacity,
                fontFamily: theme.sansFont,
                fontSize: isVertical ? 30 : 28,
                color: theme.mutedText,
                maxWidth: isVertical ? 820 : 920,
                lineHeight: 1.45,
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
