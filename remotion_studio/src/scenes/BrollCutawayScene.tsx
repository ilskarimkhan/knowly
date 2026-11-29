import React from 'react';
import {
  AbsoluteFill,
  Img,
  OffthreadVideo,
  interpolate,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import { CameraRig } from '../components/CameraRig';
import { LiquidMeshShader } from '../components/LiquidMeshShader';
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
  const padX = isVertical ? 84 : 140;

  const sceneDur = Math.max(1, (scene.durationInFrames || durationInFrames) - 1);

  const mediaScale = interpolate(frame, [0, sceneDur], [1.03, 1.12], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const mediaShift = interpolate(frame, [0, sceneDur], [0, -18], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const mediaSrc = scene.mediaFile || scene.brollFile;
  const isVideo = scene.mediaType === 'video' || Boolean(scene.brollFile && scene.mediaType !== 'image');
  const hasMedia = Boolean(mediaSrc);

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      {hasMedia && mediaSrc ? (
        <AbsoluteFill
          style={{
            transform: `scale(${mediaScale.toFixed(4)}) translateY(${mediaShift.toFixed(1)}px)`,
          }}
        >
          {isVideo ? (
            <OffthreadVideo
              muted
              src={staticFile(mediaSrc)}
              style={{
                width: '100%',
                height: '100%',
                objectFit: 'cover',
                filter: 'contrast(1.06) saturate(1.04) brightness(0.84)',
              }}
            />
          ) : (
            <Img
              src={staticFile(mediaSrc)}
              style={{
                width: '100%',
                height: '100%',
                objectFit: 'cover',
                filter: 'contrast(1.06) saturate(1.04) brightness(0.82)',
              }}
            />
          )}
          {/* Cinematic dark scrim + soft editorial vignette so foreground type pops cleanly */}
          <AbsoluteFill
            style={{
              background:
                'linear-gradient(180deg, rgba(6,7,10,0.38) 0%, rgba(6,7,10,0.52) 55%, rgba(6,7,10,0.82) 100%)',
            }}
          />
        </AbsoluteFill>
      ) : (
        <LiquidMeshShader theme={theme} variant="fluid_mesh" musicFile={musicFile} intensity={1.3} />
      )}

      <CameraRig
        startScale={1.0}
        endScale={1.045}
        cameraBoost={scene.cameraBoost ?? 1.0}
        durationInFrames={scene.durationInFrames}
      >
        <AbsoluteFill
          style={{
            padding: `${isVertical ? 140 : 96}px ${padX}px`,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'flex-end',
            alignItems: 'flex-start',
          }}
        >
          {scene.eyebrow ? (
            <div
              style={{
                fontFamily: theme.monoFont,
                fontSize: 22,
                fontWeight: 500,
                letterSpacing: '0.16em',
                color: theme.accent,
                marginBottom: 18,
                textTransform: 'uppercase',
              }}
            >
              {scene.eyebrow}
            </div>
          ) : null}

          <MaskedKineticText
            text={scene.headline}
            accentWord={scene.accentWord}
            theme={hasMedia ? { ...theme, text: '#FFFFFF' } : theme}
            fontSize={isVertical ? 84 : 100}
            lineHeight={1.04}
            align="left"
            staggerFrames={2}
            startFrame={0}
            instantFirstFrame={true}
            maxWidth={isVertical ? 880 : 1280}
          />
        </AbsoluteFill>
      </CameraRig>
    </AbsoluteFill>
  );
};
