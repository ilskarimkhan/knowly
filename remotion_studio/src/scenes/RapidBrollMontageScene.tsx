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

/** RapidBrollMontageScene: 3 sharp B-Roll clips (0.75-0.95s each) hard-cut on beats with bold impact words. */
export const RapidBrollMontageScene: React.FC<SceneProps> = ({ scene, theme, musicFile }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isVertical = height > width;

  const clips =
    scene.montageClips && scene.montageClips.length > 0
      ? scene.montageClips
      : [
          { mediaType: scene.mediaType, mediaFile: scene.mediaFile, caption: scene.headline, accentWord: '', durationInFrames: 26 },
        ];

  let cursor = 0;
  let activeIdx = clips.length - 1;
  let localFrame = frame;
  for (let i = 0; i < clips.length; i++) {
    const d = clips[i].durationInFrames || 26;
    if (frame < cursor + d || i === clips.length - 1) {
      activeIdx = i;
      localFrame = Math.max(0, frame - cursor);
      break;
    }
    cursor += d;
  }

  const clip = clips[activeIdx];
  const clipMedia = clip.mediaFile || scene.mediaFile;
  const punch = spring({ frame: localFrame, fps, config: { damping: 14, stiffness: 250, mass: 0.55 } });
  const zoom = interpolate(localFrame, [0, Math.max(1, clip.durationInFrames - 1)], [1.04, 1.12], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const wordScale = interpolate(punch, [0, 1], [1.14, 1.0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  return (
    <AbsoluteFill style={{ backgroundColor: '#050507', overflow: 'hidden' }}>
      {clipMedia && clip.mediaType === 'video' ? (
        <OffthreadVideo
          muted
          src={staticFile(clipMedia)}
          style={{
            width: '100%',
            height: '100%',
            objectFit: 'cover',
            transform: `scale(${zoom.toFixed(4)})`,
            filter: 'contrast(1.08) brightness(0.76)',
          }}
        />
      ) : clipMedia && clip.mediaType === 'image' ? (
        <Img
          src={staticFile(clipMedia)}
          style={{
            width: '100%',
            height: '100%',
            objectFit: 'cover',
            transform: `scale(${zoom.toFixed(4)})`,
            filter: 'contrast(1.08) brightness(0.76)',
          }}
        />
      ) : (
        <LiquidMeshShader theme={theme} variant="fluid_mesh" musicFile={musicFile} intensity={1.6} />
      )}

      {/* Editorial dark scrim so white punch word reads crisply */}
      <AbsoluteFill style={{ background: 'radial-gradient(circle, rgba(5,5,7,0.32) 0%, rgba(5,5,7,0.72) 100%)' }} />

      <AbsoluteFill
        style={{
          display: 'flex',
          flexDirection: 'column',
          justifyContent: 'center',
          alignItems: 'center',
          gap: 14,
          padding: isVertical ? 60 : 90,
          transform: `scale(${wordScale.toFixed(4)})`,
        }}
      >
        <div
          style={{
            fontFamily: theme.monoFont,
            fontSize: 20,
            letterSpacing: '0.2em',
            lineHeight: 1.05,
            color: theme.accent,
            marginBottom: 16,
          }}
        >
          0{activeIdx + 1} / 0{clips.length}
        </div>
        <div
          style={{
            fontFamily: theme.displayFont,
            fontWeight: 800,
            fontSize: isVertical ? 84 : 112,
            letterSpacing: '-0.03em',
            color: '#FFFFFF',
            textAlign: 'center',
            lineHeight: 1.18,
          }}
        >
          {clip.caption}
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
