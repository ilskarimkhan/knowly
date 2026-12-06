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

/** MatchCutWordZoom: massive 220-280px 1-word (3-9 chars) Video-in-Text with exponential 1.0->10.0 fly-through. */
export const MaskedTypeScene: React.FC<SceneProps> = ({ scene, theme, musicFile }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isVertical = height > width;
  const isSquare = Math.abs(width - height) < 40;
  const boost = Math.max(0.8, scene.cameraBoost ?? 1.0);
  const sceneDur = Math.max(30, scene.durationInFrames || 75);

  const entry = spring({ frame, fps, config: { damping: 16, stiffness: 200, mass: 0.65 } });
  const flyStart = Math.max(18, sceneDur - 14);

  let zoomThrough = 1.0;
  if (frame <= flyStart) {
    zoomThrough = interpolate(frame, [0, flyStart], [1.0, 1.12 * boost], {
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    });
  } else {
    const t = interpolate(frame, [flyStart, Math.max(flyStart + 1, sceneDur - 1)], [0, 1], {
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    });
    // True exponential camera fly-through right into the center of the masked word!
    zoomThrough = 1.12 * boost + 8.88 * Math.pow(t, 2.7);
  }

  const subOp = interpolate(frame, [5, 14, flyStart - 2, flyStart + 4], [0, 1, 1, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const mediaSrc = scene.mediaFile || scene.brollFile;
  const word = (scene.headline || 'КОД').trim().split(/\s+/)[0].toUpperCase();
  const wordLen = Math.max(3, Math.min(9, word.length));
  // Large 220-280px display weight so interior B-Roll video reads vividly
  const fontSize =
    isVertical || isSquare
      ? Math.round(Math.min(220, (width * 0.88) / (wordLen * 0.66)))
      : Math.round(Math.min(280, Math.max(220, (width * 0.84) / (wordLen * 0.64))));

  const maskId = `mask-${scene.id}`;

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      <LiquidMeshShader theme={theme} variant="fluid_mesh" musicFile={musicFile} intensity={0.75} />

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
          height={Math.round(fontSize * 1.4)}
          viewBox={`0 0 ${width} ${Math.round(fontSize * 1.4)}`}
          style={{
            transform: `scale(${(entry * zoomThrough).toFixed(4)})`,
            transformOrigin: '50% 50%',
            overflow: 'visible',
          }}
        >
          <defs>
            <mask id={maskId}>
              <rect width={width} height={Math.round(fontSize * 1.4)} fill="black" />
              <text
                x="50%"
                y="54%"
                textAnchor="middle"
                dominantBaseline="middle"
                fill="white"
                fontFamily={theme.displayFont}
                fontWeight="900"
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
            height={Math.round(fontSize * 1.4)}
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
                    filter: 'contrast(1.2) saturate(1.22) brightness(1.06)',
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
                    filter: 'contrast(1.16) saturate(1.2) brightness(1.08)',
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
              marginTop: 22,
              fontFamily: theme.sansFont,
              fontSize: isVertical ? 30 : 28,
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
