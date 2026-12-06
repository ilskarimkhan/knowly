import React from 'react';
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';
import { CameraRig } from '../components/CameraRig';
import { KineticText } from '../components/KineticText';
import { VisualPresetTheme } from '../presets';
import { TimelineScene } from '../schema';

interface SceneProps {
  scene: TimelineScene;
  theme: VisualPresetTheme;
  musicFile?: string;
}

/** SwissAsymmetricScene: upper-left anchor headline + lower-right marker & fact linked by a 1px hairline. */
export const SwissAsymmetricScene: React.FC<SceneProps> = ({ scene, theme }) => {
  const frame = useCurrentFrame();
  const { fps, width, height, durationInFrames } = useVideoConfig();
  const isVertical = height > width;

  const lineProg = spring({
    frame: Math.max(0, frame - 4),
    fps,
    config: { damping: 18, stiffness: 150, mass: 0.7 },
  });
  const lineWidthPct = interpolate(lineProg, [0, 1], [0, 100], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const factParallax = interpolate(
    frame,
    [0, Math.max(1, (scene.durationInFrames || durationInFrames) - 1)],
    [18, -14],
    {
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    }
  );

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      <CameraRig
        startScale={1.0}
        endScale={1.045}
        panY={6}
        cameraBoost={scene.cameraBoost ?? 1.0}
        durationInFrames={scene.durationInFrames}
      >
        <AbsoluteFill
          style={{
            padding: `${isVertical ? 120 : 88}px ${isVertical ? 68 : 112}px`,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'space-between',
          }}
        >
          {/* Upper-left headline anchor */}
          <div style={{ maxWidth: isVertical ? '92%' : '64%', alignSelf: 'flex-start' }}>
            {scene.markerLabel ? (
              <div
                style={{
                  fontFamily: theme.monoFont,
                  fontSize: 20,
                  letterSpacing: '0.16em',
                  color: theme.accent,
                  marginBottom: 18,
                  textTransform: 'uppercase',
                }}
              >
                {scene.markerLabel}
              </div>
            ) : null}
            <KineticText
              text={scene.headline}
              accentWord={scene.accentWord}
              theme={theme}
              fontSize={isVertical ? 76 : 94}
              lineHeight={1.18}
              align="left"
              instantFirstFrame={true}
              textAnimation={scene.textAnimation}
              emphasisStyle={scene.emphasisStyle}
            />
          </div>

          {/* Connecting 1px editorial rule */}
          <div
            style={{
              width: `${lineWidthPct.toFixed(1)}%`,
              height: 1,
              backgroundColor: theme.hairline,
            }}
          />

          {/* Lower-right subline anchor with gentle parallax */}
          <div
            style={{
              alignSelf: 'flex-end',
              textAlign: 'right',
              maxWidth: isVertical ? '84%' : '46%',
              transform: `translateY(${factParallax.toFixed(1)}px)`,
            }}
          >
            {scene.subline ? (
              <div
                style={{
                  fontFamily: theme.sansFont,
                  fontSize: isVertical ? 32 : 34,
                  fontWeight: 500,
                  color: theme.text,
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
