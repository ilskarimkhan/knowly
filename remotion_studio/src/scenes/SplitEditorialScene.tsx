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

/** 50/50 split composition: solid world typography left/right + full-height sharp B-Roll. */
export const SplitEditorialScene: React.FC<SceneProps> = ({ scene, theme, musicFile }) => {
  const frame = useCurrentFrame();
  const { fps, width, height, durationInFrames } = useVideoConfig();
  const isVertical = height > width;
  const mediaOnRight = scene.splitPosition !== 'right';
  const sceneDur = Math.max(1, (scene.durationInFrames || durationInFrames) - 1);

  const mediaScale = interpolate(frame, [0, sceneDur], [1.0, 1.08], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const subProg = spring({
    frame: Math.max(0, frame - 8),
    fps,
    config: { damping: 18, stiffness: 165 },
  });

  const mediaSrc = scene.mediaFile || scene.brollFile;
  const isVideo = scene.mediaType === 'video' || Boolean(scene.brollFile && scene.mediaType !== 'image');

  const textPane = (
    <div
      style={{
        backgroundColor: theme.bg,
        padding: isVertical ? '64px 56px' : '72px 76px',
        boxSizing: 'border-box',
        minWidth: 0,
        display: 'flex',
        flexDirection: 'column',
        justifyContent: 'center',
        alignItems: 'flex-start',
        textAlign: 'left',
        height: '100%',
      }}
    >
      {scene.markerLabel ? (
        <div
          style={{
            fontFamily: theme.monoFont,
            fontSize: 19,
            letterSpacing: '0.14em',
            color: theme.accent,
            marginBottom: 22,
            textTransform: 'uppercase',
            opacity: subProg,
          }}
        >
          {scene.markerLabel}
        </div>
      ) : null}

      <KineticText
        text={scene.headline}
        accentWord={scene.accentWord}
        theme={theme}
        fontSize={isVertical ? 60 : 72}
        lineHeight={1.18}
        align="left"
        instantFirstFrame={true}
        textAnimation={scene.textAnimation}
        emphasisStyle={scene.emphasisStyle}
        maxWidth={isVertical ? 900 : 760}
      />

      {scene.subline ? (
        <div
          style={{
            marginTop: 22,
            opacity: subProg,
            fontFamily: theme.sansFont,
            fontSize: isVertical ? 28 : 27,
            color: theme.mutedText,
            lineHeight: 1.45,
            maxWidth: 660,
          }}
        >
          {scene.subline}
        </div>
      ) : null}
    </div>
  );

  const mediaPane = (
    <div style={{ position: 'relative', width: '100%', height: '100%', overflow: 'hidden', backgroundColor: theme.surface }}>
      {mediaSrc ? (
        isVideo ? (
          <OffthreadVideo
            muted
            src={staticFile(mediaSrc)}
            style={{
              width: '100%',
              height: '100%',
              objectFit: 'cover',
              transform: `scale(${mediaScale.toFixed(4)})`,
              filter: 'contrast(1.06) saturate(1.05)',
            }}
          />
        ) : (
          <Img
            src={staticFile(mediaSrc)}
            style={{
              width: '100%',
              height: '100%',
              objectFit: 'cover',
              transform: `scale(${mediaScale.toFixed(4)})`,
              filter: 'contrast(1.06) saturate(1.05)',
            }}
          />
        )
      ) : (
        <LiquidMeshShader theme={theme} variant="fluid_mesh" musicFile={musicFile} intensity={1.4} />
      )}
    </div>
  );

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      <CameraRig
        startScale={1.0}
        endScale={1.03}
        panY={4}
        cameraBoost={scene.cameraBoost ?? 1.0}
        durationInFrames={scene.durationInFrames}
      >
        <AbsoluteFill
          style={{
            display: 'grid',
            gridTemplateColumns: isVertical ? '1fr' : 'minmax(0, 1fr) minmax(0, 1fr)',
            gridTemplateRows: isVertical ? '1fr 1fr' : '1fr',
          }}
        >
          {mediaOnRight ? (
            <>
              {textPane}
              {mediaPane}
            </>
          ) : (
            <>
              {mediaPane}
              {textPane}
            </>
          )}
        </AbsoluteFill>
      </CameraRig>
    </AbsoluteFill>
  );
};
