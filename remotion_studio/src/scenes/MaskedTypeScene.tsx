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
import { LiquidMeshShader } from '../components/LiquidMeshShader';
import { VisualPresetTheme } from '../presets';
import { TimelineScene } from '../schema';

interface SceneProps {
  scene: TimelineScene;
  theme: VisualPresetTheme;
  musicFile?: string;
}

/** MatchCutWordZoom: slow push (1.0 -> 1.08) then exponential fly-through zoom (1.08 -> 3.2) with cross-fade. */
export const MaskedTypeScene: React.FC<SceneProps> = ({ scene, theme, musicFile }) => {
  const frame = useCurrentFrame();
  const { fps, width, height, durationInFrames } = useVideoConfig();
  const isVertical = height > width;
  const isSquare = Math.abs(width - height) < 40;
  const boost = Math.max(0.8, scene.cameraBoost ?? 1.0);

  const entry = spring({ frame, fps, config: { damping: 16, stiffness: 190, mass: 0.65 } });
  const flyStart = Math.max(18, durationInFrames - 15);
  const fadeStart = Math.max(flyStart, durationInFrames - 12);

  let zoomThrough = 1.0;
  if (frame <= flyStart) {
    zoomThrough = interpolate(frame, [0, flyStart], [1.0, 1.08 * boost], {
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    });
  } else {
    const t = interpolate(frame, [flyStart, Math.max(flyStart + 1, durationInFrames - 1)], [0, 1], {
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    });
    zoomThrough = 1.08 * boost + 2.12 * Math.pow(t, 2.4);
  }

  const sceneOpacity = interpolate(
    frame,
    [fadeStart, Math.max(fadeStart + 1, durationInFrames - 1)],
    [1, 0],
    { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' }
  );

  const subOp = interpolate(frame, [6, 18, flyStart - 2, flyStart + 6], [0, 1, 1, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const mediaSrc = scene.mediaFile || scene.brollFile;
  const word = (scene.headline || 'ИНТЕЛЛЕКТ').toUpperCase();
  const wordLen = Math.max(4, word.length);
  const fontSize =
    isVertical || isSquare
      ? Math.round(Math.min(165, (width * 0.78) / (wordLen * 0.8)))
      : Math.round(Math.min(205, (width * 0.76) / (wordLen * 0.82)));

  const maskId = `mask-${scene.id}`;

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden', opacity: sceneOpacity }}>
      <LiquidMeshShader theme={theme} variant="fluid_mesh" musicFile={musicFile} intensity={0.65} />

      <AbsoluteFill
        style={{
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
        }}
      >
        <svg
          width={width}
          height={Math.round(fontSize * 1.48)}
          viewBox={`0 0 ${width} ${Math.round(fontSize * 1.48)}`}
          style={{
            transform: `scale(${(entry * zoomThrough).toFixed(4)})`,
            overflow: 'visible',
          }}
        >
          <defs>
            <mask id={maskId}>
              <rect width={width} height={Math.round(fontSize * 1.48)} fill="black" />
              <text
                x="50%"
                y="56%"
                textAnchor="middle"
                dominantBaseline="middle"
                fill="white"
                fontFamily={theme.displayFont}
                fontWeight="800"
                fontSize={fontSize}
                letterSpacing="-0.04em"
              >
                {word}
              </text>
            </mask>
          </defs>
          <foreignObject
            x={0}
            y={0}
            width={width}
            height={Math.round(fontSize * 1.48)}
            mask={`url(#${maskId})`}
          >
            <div style={{ width: '100%', height: '100%', position: 'relative', backgroundColor: theme.accent }}>
              {mediaSrc && scene.mediaType === 'video' ? (
                <OffthreadVideo
                  muted
                  src={staticFile(mediaSrc)}
                  style={{
                    width: '100%',
                    height: '100%',
                    objectFit: 'cover',
                    filter: 'contrast(1.2) saturate(1.26)',
                  }}
                />
              ) : mediaSrc && scene.mediaType === 'image' ? (
                <Img
                  src={staticFile(mediaSrc)}
                  style={{
                    width: '100%',
                    height: '100%',
                    objectFit: 'cover',
                    transform: `scale(${(1.06 + frame * 0.004 * boost).toFixed(3)})`,
                    filter: 'contrast(1.16) saturate(1.22) brightness(1.06)',
                  }}
                />
              ) : (
                <LiquidMeshShader theme={theme} variant="fluid_mesh" musicFile={musicFile} intensity={1.9} />
              )}
            </div>
          </foreignObject>
        </svg>

        {scene.subline ? (
          <div
            style={{
              opacity: subOp,
              marginTop: 28,
              fontFamily: theme.sansFont,
              fontSize: isVertical ? 32 : 30,
              fontWeight: 500,
              color: theme.mutedText,
              maxWidth: isVertical || isSquare ? 820 : 960,
              textAlign: 'center',
              lineHeight: 1.4,
            }}
          >
            {scene.subline}
          </div>
        ) : null}
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
