import React from 'react';
import { AbsoluteFill, OffthreadVideo, interpolate, staticFile, useCurrentFrame, useVideoConfig } from 'remotion';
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

/** Motion-only (.mp4) full-bleed B-Roll with film color grade or WebGL 3D fallback — never renders static photos. */
export const FullBleedMotionBrollScene: React.FC<SceneProps> = ({ scene, theme, musicFile }) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const isVertical = height > width;
  const dur = Math.max(45, scene.durationInFrames || 75);

  const hasMp4 = Boolean(
    scene.mediaType === 'video' && scene.mediaFile && scene.mediaFile.toLowerCase().endsWith('.mp4')
  );

  const zoom = interpolate(frame, [0, dur], [1.0, 1.07], {
    easing: expoInOut,
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const subProg = secondaryDelay(frame, 8, 16, quartOut);
  const darkOverlayTheme = {
    ...theme,
    isDark: true,
    bg: '#050507',
    text: '#FAFAFA',
    mutedText: '#D4D4D8',
    accent: ensureWcagTextContrast(theme.accent, '#050507', 4.5),
  };

  return (
    <AbsoluteFill style={{ backgroundColor: '#050507', overflow: 'hidden' }}>
      {hasMp4 && scene.mediaFile ? (
        <AbsoluteFill style={{ transform: `scale(${zoom.toFixed(4)})` }}>
          <OffthreadVideo
            src={staticFile(scene.mediaFile)}
            muted
            style={{
              width: '100%',
              height: '100%',
              objectFit: 'cover',
              filter: 'contrast(1.08) saturate(0.86) brightness(0.72)',
            }}
          />
        </AbsoluteFill>
      ) : (
        <AmbientLightMesh
          palette={{
            bg: '#050507',
            primary: darkOverlayTheme.accent,
            secondary: darkOverlayTheme.accentSecondary,
            accent: darkOverlayTheme.accent,
            ink: '#FAFAFA',
          }}
          mode="dark"
          musicFile={musicFile}
          intensity={0.9}
        />
      )}

      <AbsoluteFill
        style={{
          background:
            'linear-gradient(180deg, rgba(5,5,7,0.38) 0%, rgba(5,5,7,0.28) 45%, rgba(5,5,7,0.82) 100%)',
        }}
      />

      <AbsoluteFill
        style={{
          padding: `${isVertical ? 140 : 88}px ${isVertical ? 72 : 140}px`,
          display: 'flex',
          flexDirection: 'column',
          justifyContent: 'flex-end',
          alignItems: 'flex-start',
        }}
      >
        <KineticText
          text={scene.headline}
          accentWord={scene.accentWord}
          theme={darkOverlayTheme}
          fontSize={isVertical ? 76 : 86}
          lineHeight={1.18}
          align="left"
          staggerFrames={2}
          startFrame={0}
          instantFirstFrame={true}
          textAnimation={scene.textAnimation || 'masked_rise'}
          emphasisStyle={scene.emphasisStyle || 'accent_color'}
          maxWidth={isVertical ? 880 : 1220}
        />

        {scene.subline ? (
          <div
            style={{
              opacity: subProg,
              marginTop: 18,
              fontFamily: theme.sansFont,
              fontSize: isVertical ? 30 : 32,
              fontWeight: 500,
              color: '#D4D4D8',
              lineHeight: 1.32,
            }}
          >
            {scene.subline}
          </div>
        ) : null}
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
