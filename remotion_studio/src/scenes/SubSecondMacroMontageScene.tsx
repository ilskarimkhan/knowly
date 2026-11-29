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
import { SilkyClothBackdrop } from '../components/SilkyClothBackdrop';
import { VisualPresetTheme } from '../presets';
import { TimelineScene } from '../schema';

interface SceneProps {
  scene: TimelineScene;
  theme: VisualPresetTheme;
  musicFile?: string;
}

/** Anthropic-inspired 0.65-0.90s hard-cut tactile macro montage with horizon-anchored typography. */
export const SubSecondMacroMontageScene: React.FC<SceneProps> = ({ scene, theme, musicFile }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isVertical = height > width;

  const clips =
    scene.montageClips && scene.montageClips.length > 0
      ? scene.montageClips.slice(0, 4)
      : [
          {
            mediaType: scene.mediaType,
            mediaFile: scene.mediaFile,
            caption: scene.headline,
            accentWord: scene.accentWord || '',
            durationInFrames: 23,
          },
        ];

  let cursor = 0;
  let activeIdx = clips.length - 1;
  let localFrame = frame;
  for (let i = 0; i < clips.length; i++) {
    const d = Math.max(18, clips[i].durationInFrames || 23);
    if (frame < cursor + d || i === clips.length - 1) {
      activeIdx = i;
      localFrame = Math.max(0, frame - cursor);
      break;
    }
    cursor += d;
  }

  const clip = clips[activeIdx];
  const clipDur = Math.max(18, clip.durationInFrames || 23);
  const clipMedia = clip.mediaFile || scene.mediaFile;
  const punch = spring({
    frame: localFrame,
    fps,
    config: { damping: 16, stiffness: 260, mass: 0.55 },
  });
  const zoom = interpolate(localFrame, [0, Math.max(1, clipDur - 1)], [1.03, 1.11], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const textScale = interpolate(punch, [0, 1], [1.08, 1.0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const horizonMode = scene.macroHorizonMode !== 'center';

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
            filter: 'contrast(1.12) saturate(0.94) brightness(0.74)',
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
            filter: 'contrast(1.12) saturate(0.94) brightness(0.74)',
          }}
        />
      ) : (
        <SilkyClothBackdrop theme={theme} musicFile={musicFile} phaseBoost={0.45} />
      )}

      {/* Clean unified editorial dark scrim */}
      <AbsoluteFill
        style={{
          background: horizonMode
            ? 'linear-gradient(180deg, rgba(5,5,7,0.34) 0%, rgba(5,5,7,0.68) 65%, rgba(5,5,7,0.82) 100%)'
            : 'radial-gradient(circle, rgba(5,5,7,0.30) 0%, rgba(5,5,7,0.74) 100%)',
        }}
      />

      {horizonMode ? (
        <AbsoluteFill
          style={{
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'flex-end',
            padding: `${isVertical ? 140 : 120}px ${isVertical ? 60 : 112}px`,
            gap: 18,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 18 }}>
            <span
              style={{
                fontFamily: theme.monoFont,
                fontSize: 18,
                letterSpacing: '0.2em',
                color: theme.accent,
              }}
            >
              0{activeIdx + 1} / 0{clips.length}
            </span>
            <div style={{ flex: 1, height: 1, backgroundColor: 'rgba(255,255,255,0.28)' }} />
          </div>
          <div
            style={{
              fontFamily: theme.displayFont,
              fontWeight: 800,
              fontSize: isVertical ? 74 : 96,
              letterSpacing: '-0.03em',
              color: '#FFFFFF',
              lineHeight: 1.16,
              transform: `scale(${textScale.toFixed(4)})`,
              transformOrigin: 'left center',
            }}
          >
            {clip.caption || scene.headline}
          </div>
        </AbsoluteFill>
      ) : (
        <AbsoluteFill
          style={{
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
            alignItems: 'center',
            gap: 14,
            padding: isVertical ? 60 : 96,
            transform: `scale(${textScale.toFixed(4)})`,
          }}
        >
          <div
            style={{
              fontFamily: theme.monoFont,
              fontSize: 19,
              letterSpacing: '0.22em',
              color: theme.accent,
            }}
          >
            0{activeIdx + 1} / 0{clips.length}
          </div>
          <div
            style={{
              fontFamily: theme.displayFont,
              fontWeight: 800,
              fontSize: isVertical ? 80 : 108,
              letterSpacing: '-0.03em',
              color: '#FFFFFF',
              lineHeight: 1.18,
              textAlign: 'center',
            }}
          >
            {clip.caption || scene.headline}
          </div>
        </AbsoluteFill>
      )}
    </AbsoluteFill>
  );
};
