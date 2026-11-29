import React from 'react';
import {
  AbsoluteFill,
  Img,
  OffthreadVideo,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import { CameraRig } from '../components/CameraRig';
import { KineticText } from '../components/KineticText';
import { LiquidMeshShader } from '../components/LiquidMeshShader';
import { VisualPresetTheme } from '../presets';
import { TimelineScene } from '../schema';

interface SceneProps {
  scene: TimelineScene;
  theme: VisualPresetTheme;
  musicFile?: string;
}

/** FramedCinemaScene: 76% width crisp cinema frame with hairline border & external editorial caption. */
export const FramedCinemaScene: React.FC<SceneProps> = ({ scene, theme, musicFile }) => {
  const frame = useCurrentFrame();
  const { fps, width, height, durationInFrames } = useVideoConfig();
  const isVertical = height > width;

  const entry = spring({ frame, fps, config: { damping: 18, stiffness: 165, mass: 0.8 } });
  const frameScale = interpolate(entry, [0, 1], [0.95, 1.0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const mediaZoom = interpolate(
    frame,
    [0, Math.max(1, (scene.durationInFrames || durationInFrames) - 1)],
    [1.0, 1.1],
    {
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    }
  );

  const mediaSrc = scene.mediaFile || scene.brollFile;
  const isVideo = scene.mediaType === 'video' || Boolean(scene.brollFile && scene.mediaType !== 'image');

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      <CameraRig
        startScale={1.0}
        endScale={1.03}
        panY={5}
        cameraBoost={scene.cameraBoost ?? 1.0}
        durationInFrames={scene.durationInFrames}
      >
        <AbsoluteFill
          style={{
            padding: `${isVertical ? 96 : 64}px ${isVertical ? 56 : 120}px`,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
            alignItems: 'center',
            gap: 28,
          }}
        >
          {/* Cinema frame */}
          <div
            style={{
              width: isVertical ? '94%' : '76%',
              height: isVertical ? '52%' : '62%',
              borderRadius: 18,
              overflow: 'hidden',
              border: `1px solid ${theme.hairline}`,
              backgroundColor: theme.surface,
              transform: `scale(${frameScale.toFixed(4)})`,
              boxShadow: theme.isDark ? '0 32px 84px rgba(0,0,0,0.55)' : '0 22px 60px rgba(17,18,22,0.1)',
            }}
          >
            {mediaSrc ? (
              isVideo ? (
                <OffthreadVideo
                  muted
                  src={staticFile(mediaSrc)}
                  style={{
                    width: '100%',
                    height: '100%',
                    objectFit: 'cover',
                    transform: `scale(${mediaZoom.toFixed(4)})`,
                    filter: 'contrast(1.06) saturate(1.06)',
                  }}
                />
              ) : (
                <Img
                  src={staticFile(mediaSrc)}
                  style={{
                    width: '100%',
                    height: '100%',
                    objectFit: 'cover',
                    transform: `scale(${mediaZoom.toFixed(4)})`,
                    filter: 'contrast(1.06) saturate(1.06)',
                  }}
                />
              )
            ) : (
              <LiquidMeshShader theme={theme} variant="fluid_mesh" musicFile={musicFile} intensity={1.3} />
            )}
          </div>

          {/* Caption cleanly OUTSIDE the frame */}
          <div
            style={{
              width: isVertical ? '94%' : '76%',
              display: 'flex',
              flexDirection: isVertical ? 'column' : 'row',
              justifyContent: 'space-between',
              alignItems: isVertical ? 'flex-start' : 'flex-end',
              gap: 20,
            }}
          >
            <KineticText
              text={scene.headline}
              accentWord={scene.accentWord}
              theme={theme}
              fontSize={isVertical ? 54 : 62}
              lineHeight={1.18}
              align="left"
              instantFirstFrame={true}
              textAnimation={scene.textAnimation}
              emphasisStyle={scene.emphasisStyle}
              maxWidth={820}
            />
            {scene.subline ? (
              <div
                style={{
                  fontFamily: theme.sansFont,
                  fontSize: 24,
                  color: theme.mutedText,
                  maxWidth: 440,
                  textAlign: isVertical ? 'left' : 'right',
                  lineHeight: 1.4,
                }}
              >
                {scene.subline}
              </div>
            ) : null}
          </div>
        </AbsoluteFill>
      </CameraRig>
    </AbsoluteFill>
  );
};
