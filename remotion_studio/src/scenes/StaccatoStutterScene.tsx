import React from 'react';
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';
import { VisualPresetTheme } from '../presets';
import { TimelineScene } from '../schema';

interface SceneProps {
  scene: TimelineScene;
  theme: VisualPresetTheme;
  musicFile?: string;
}

/** Apple Don't Blink style BPM staccato stutter: 3 hard-cut micro-flashes (Black -> White -> Accent). */
export const StaccatoStutterScene: React.FC<SceneProps> = ({ scene, theme }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isVertical = height > width;
  const sceneDur = Math.max(27, scene.durationInFrames || 36);

  const rawWords =
    scene.staccatoWords && scene.staccatoWords.length >= 3
      ? scene.staccatoWords.slice(0, 3)
      : scene.headline
          .split(/\s+/)
          .filter(Boolean)
          .slice(0, 3);
  const words =
    rawWords.length === 3
      ? rawWords
      : rawWords.length === 2
        ? [rawWords[0], rawWords[1], scene.accentWord || 'СЕЙЧАС']
        : [rawWords[0] || 'КОД', 'БЫСТРЕЕ', 'ЧИЩЕ'];

  const seg = Math.max(9, Math.floor(sceneDur / 3));
  const beatIdx = frame < seg ? 0 : frame < seg * 2 ? 1 : 2;
  const localFrame = frame < seg ? frame : frame < seg * 2 ? frame - seg : frame - seg * 2;

  const palettes = [
    { bg: '#050507', fg: '#FAFAFA', tag: '01' },
    { bg: '#FAFAFA', fg: '#050507', tag: '02' },
    { bg: theme.accent, fg: '#FFFFFF', tag: '03' },
  ];
  const pal = palettes[beatIdx];

  const punch = spring({
    frame: localFrame,
    fps,
    config: { damping: 14, stiffness: 320, mass: 0.45 },
  });
  const scale = interpolate(punch, [0, 1], [1.14, 1.0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  // 2-frame white transient flash on hard-cut polarity inversions
  const flashOp =
    beatIdx > 0 && localFrame <= 2
      ? interpolate(localFrame, [0, 2], [0.35, 0], {
          extrapolateLeft: 'clamp',
          extrapolateRight: 'clamp',
        })
      : 0;

  return (
    <AbsoluteFill
      style={{
        backgroundColor: pal.bg,
        overflow: 'hidden',
        display: 'flex',
        flexDirection: 'column',
        justifyContent: 'center',
        alignItems: 'center',
        padding: isVertical ? 56 : 96,
      }}
    >
      <div
        style={{
          transform: `scale(${scale.toFixed(4)})`,
          fontFamily: theme.displayFont,
          fontWeight: 900,
          fontSize: isVertical ? 96 : 142,
          letterSpacing: '-0.045em',
          lineHeight: 1.12,
          color: pal.fg,
          textTransform: 'uppercase',
          textAlign: 'center',
        }}
      >
        {words[beatIdx]}
      </div>

      {flashOp > 0.01 ? (
        <AbsoluteFill
          style={{
            backgroundColor: '#FFFFFF',
            opacity: flashOp,
            mixBlendMode: 'screen',
            pointerEvents: 'none',
          }}
        />
      ) : null}
    </AbsoluteFill>
  );
};
