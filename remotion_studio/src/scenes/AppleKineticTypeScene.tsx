import React from 'react';
import { AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig } from 'remotion';
import { KineticText } from '../components/KineticText';
import { AmbientLightMesh } from '../kit/AmbientLightMesh';
import { VisualPresetTheme } from '../presets';
import { TimelineScene } from '../schema';
import { ensureWcagTextContrast, expoInOut, quartOut, secondaryDelay } from '../utils/easing';

interface SceneProps {
  scene: TimelineScene;
  theme: VisualPresetTheme;
  musicFile?: string;
}

/** Single-thought Apple-grade Kinetic Typography with 3D Z-depth push & ThreeAbstractWorld backdrop. */
export const AppleKineticTypeScene: React.FC<SceneProps> = ({ scene, theme, musicFile }) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const isVertical = height > width;
  const dur = Math.max(45, scene.durationInFrames || 75);

  const enterProg = interpolate(frame, [0, 18], [0, 1], {
    easing: expoInOut,
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const exitProg = interpolate(frame, [dur - 12, dur], [0, 1], {
    easing: expoInOut,
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const zScale = interpolate(enterProg, [0, 1], [0.92, 1.0]) + exitProg * 0.08;
  const blurOut = exitProg * 7.0;
  const subProg = secondaryDelay(frame, 8, 18, quartOut);

  const safeAccent = ensureWcagTextContrast(theme.accent, theme.bg, 4.5);
  const themedSafe = { ...theme, accent: safeAccent };

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      {theme.isDark ? (
        <AmbientLightMesh
          palette={{
            bg: theme.bg,
            primary: theme.accent,
            secondary: theme.accentSecondary,
            accent: safeAccent,
            ink: theme.text,
          }}
          mode="dark"
          musicFile={musicFile}
          intensity={0.85}
        />
      ) : null}

      <AbsoluteFill
        style={{
          padding: `${isVertical ? 140 : 88}px ${isVertical ? 76 : 160}px`,
          display: 'flex',
          flexDirection: 'column',
          justifyContent: 'center',
          alignItems: 'center',
          textAlign: 'center',
          transform: `scale(${zScale.toFixed(4)})`,
          filter: blurOut > 0.2 ? `blur(${blurOut.toFixed(1)}px)` : undefined,
        }}
      >
        <div
          style={{
            width: interpolate(enterProg, [0, 1], [16, 72]),
            height: 3,
            backgroundColor: safeAccent,
            marginBottom: 32,
          }}
        />

        <KineticText
          text={scene.headline}
          accentWord={scene.accentWord}
          theme={themedSafe}
          fontSize={isVertical ? 82 : 96}
          lineHeight={1.18}
          align="center"
          staggerFrames={2}
          startFrame={0}
          instantFirstFrame={true}
          textAnimation={scene.textAnimation || 'masked_rise'}
          emphasisStyle={scene.emphasisStyle || 'accent_color'}
          maxWidth={isVertical ? 900 : 1380}
        />

        {scene.subline ? (
          <div
            style={{
              opacity: subProg * (1 - exitProg),
              transform: `translateY(${interpolate(subProg, [0, 1], [18, 0]).toFixed(1)}px)`,
              marginTop: 28,
              fontFamily: theme.sansFont,
              fontSize: isVertical ? 32 : 34,
              fontWeight: 500,
              lineHeight: 1.35,
              color: theme.mutedText,
              maxWidth: isVertical ? 820 : 1060,
            }}
          >
            {scene.subline}
          </div>
        ) : null}
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
