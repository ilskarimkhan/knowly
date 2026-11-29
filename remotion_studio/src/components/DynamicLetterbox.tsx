import React from 'react';
import { AbsoluteFill, spring, useVideoConfig } from 'remotion';

interface DynamicLetterboxProps {
  mode: 'none' | 'cinema_punch' | 'always_239';
  activeSceneType: string;
  sceneLocalFrame: number;
}

const CLAMPED_SCENE_TYPES = new Set([
  'KineticHookScene',
  'RapidBrollMontageScene',
  'subsecond_macro_montage',
  'staccato_stutter',
  'MaskedTypeScene',
  'BrollCutawayScene',
]);

/** Cinema 2.39:1 top/bottom letterbox bars that clamp onto hooks/B-roll and spring open on UI scenes. */
export const DynamicLetterbox: React.FC<DynamicLetterboxProps> = ({
  mode,
  activeSceneType,
  sceneLocalFrame,
}) => {
  const { fps, width, height } = useVideoConfig();
  if (mode === 'none') {
    return null;
  }

  const maxBar = height > width ? 72 : Math.round(110 * (height / 1080));
  const shouldClamp = mode === 'always_239' || CLAMPED_SCENE_TYPES.has(activeSceneType);
  const prog = spring({
    frame: Math.max(0, sceneLocalFrame),
    fps,
    config: { damping: 18, stiffness: 210, mass: 0.65 },
  });

  // In cinema_punch mode: open smoothly on UI/editorial/lockup reveal, clamp back onto punch scenes
  const barHeight =
    mode === 'always_239'
      ? maxBar
      : shouldClamp
        ? Math.round(maxBar * (0.35 + 0.65 * prog))
        : Math.round(maxBar * (1 - prog));

  if (barHeight <= 1) {
    return null;
  }

  return (
    <AbsoluteFill style={{ pointerEvents: 'none' }}>
      <div
        style={{
          position: 'absolute',
          top: 0,
          left: 0,
          right: 0,
          height: barHeight,
          backgroundColor: '#020203',
          borderBottom: '1px solid rgba(255,255,255,0.06)',
        }}
      />
      <div
        style={{
          position: 'absolute',
          bottom: 0,
          left: 0,
          right: 0,
          height: barHeight,
          backgroundColor: '#020203',
          borderTop: '1px solid rgba(255,255,255,0.06)',
        }}
      />
    </AbsoluteFill>
  );
};
