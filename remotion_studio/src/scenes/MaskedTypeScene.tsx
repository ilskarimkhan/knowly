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
import { FluidAuraCanvas } from '../components/FluidAuraCanvas';
import { VisualPresetTheme } from '../presets';
import { TimelineScene } from '../schema';

interface SceneProps {
  scene: TimelineScene;
  theme: VisualPresetTheme;
  musicFile?: string;
}

export const MaskedTypeScene: React.FC<SceneProps> = ({ scene, theme, musicFile }) => {
  const frame = useCurrentFrame();
  const { fps, width, height, durationInFrames } = useVideoConfig();
  const isVertical = height > width;

  const entry = spring({ frame, fps, config: { damping: 16, stiffness: 170, mass: 0.7 } });
  const zoomThrough = interpolate(frame, [0, Math.max(1, durationInFrames - 1)], [0.96, 1.24], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const subOp = interpolate(frame, [8, 20], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const mediaSrc = scene.mediaFile || scene.brollFile;
  const word = (scene.headline || 'ЯСНОСТЬ').toUpperCase();
  const wordLen = Math.max(4, word.length);
  const fontSize = isVertical
    ? Math.round(Math.min(165, (width * 0.78) / (wordLen * 0.80)))
    : Math.round(Math.min(205, (width * 0.76) / (wordLen * 0.82)));

  const maskId = `mask-${scene.id}-${frame % 2}`;

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      {/* Ambient subtle backdrop aura behind the giant cut-out word */}
      <FluidAuraCanvas theme={theme} variant="fluid_mesh" musicFile={musicFile} intensity={0.45} />

      <AbsoluteFill
        style={{
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
        }}
      >
        {/* Video / Photo-in-Text SVG Mask */}
        <svg
          width={width}
          height={Math.round(fontSize * 1.45)}
          viewBox={`0 0 ${width} ${Math.round(fontSize * 1.45)}`}
          style={{
            transform: `scale(${(entry * zoomThrough).toFixed(4)})`,
            overflow: 'visible',
          }}
        >
          <defs>
            <mask id={maskId}>
              <rect width={width} height={Math.round(fontSize * 1.45)} fill="black" />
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
            height={Math.round(fontSize * 1.45)}
            mask={`url(#${maskId})`}
          >
            <div style={{ width: '100%', height: '100%', position: 'relative', backgroundColor: theme.accent }}>
              {mediaSrc && scene.mediaType === 'video' ? (
                <OffthreadVideo
                  muted
                  src={staticFile(mediaSrc)}
                  style={{ width: '100%', height: '100%', objectFit: 'cover', filter: 'contrast(1.18) saturate(1.25)' }}
                />
              ) : mediaSrc && scene.mediaType === 'image' ? (
                <Img
                  src={staticFile(mediaSrc)}
                  style={{
                    width: '100%',
                    height: '100%',
                    objectFit: 'cover',
                    transform: `scale(${(1.08 + frame * 0.002).toFixed(3)})`,
                    filter: 'contrast(1.15) saturate(1.22) brightness(1.06)',
                  }}
                />
              ) : (
                <FluidAuraCanvas theme={theme} variant="fluid_mesh" musicFile={musicFile} intensity={1.8} />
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
              maxWidth: isVertical ? 820 : 960,
              textAlign: 'center',
              lineHeight: 1.38,
            }}
          >
            {scene.subline}
          </div>
        ) : null}
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
