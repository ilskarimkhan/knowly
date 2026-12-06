import React from 'react';
import { AbsoluteFill, Easing, interpolate, useCurrentFrame } from 'remotion';

export interface CameraPhase {
  at: number; // normalized 0..1 progress across scene
  x?: number;
  y?: number;
  scale?: number;
  rotateX?: number;
  rotateY?: number;
  blur?: number;
}

export interface CleanStageCameraProps {
  durationFrames: number;
  phases?: CameraPhase[];
  perspective?: number;
  children: React.ReactNode;
  style?: React.CSSProperties;
}

const DEFAULT_PHASES: CameraPhase[] = [
  { at: 0.0, x: 0, y: 18, scale: 0.96, rotateX: 4, rotateY: -2, blur: 0 },
  { at: 0.45, x: 0, y: 0, scale: 1.0, rotateX: 0, rotateY: 0, blur: 0 },
  { at: 1.0, x: 0, y: -12, scale: 1.045, rotateX: 0, rotateY: 1.5, blur: 0 },
];

function samplePhaseValue(
  progress: number,
  phases: CameraPhase[],
  key: keyof Omit<CameraPhase, 'at'>,
  fallback: number
): number {
  if (phases.length === 0) return fallback;
  if (phases.length === 1) return phases[0][key] ?? fallback;

  const sorted = [...phases].sort((a, b) => a.at - b.at);
  const inputRange = sorted.map((p) => p.at);
  const outputRange = sorted.map((p) => p[key] ?? fallback);

  // Ensure strictly ascending inputRange for Remotion interpolate
  for (let i = 1; i < inputRange.length; i++) {
    if (inputRange[i] <= inputRange[i - 1]) {
      inputRange[i] = inputRange[i - 1] + 0.001;
    }
  }

  return interpolate(progress, inputRange, outputRange, {
    easing: Easing.inOut(Easing.cubic),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
}

export const CleanStageCamera: React.FC<CleanStageCameraProps> = ({
  durationFrames,
  phases = DEFAULT_PHASES,
  perspective = 1400,
  children,
  style,
}) => {
  const frame = useCurrentFrame();
  const dur = Math.max(12, durationFrames);
  const progress = Math.max(0, Math.min(1, frame / Math.max(1, dur - 1)));

  const x = samplePhaseValue(progress, phases, 'x', 0);
  const y = samplePhaseValue(progress, phases, 'y', 0);
  const scale = samplePhaseValue(progress, phases, 'scale', 1);
  const rotateX = samplePhaseValue(progress, phases, 'rotateX', 0);
  const rotateY = samplePhaseValue(progress, phases, 'rotateY', 0);
  const blur = samplePhaseValue(progress, phases, 'blur', 0);

  return (
    <AbsoluteFill
      style={{
        perspective,
        overflow: 'hidden',
        ...style,
      }}
    >
      <AbsoluteFill
        style={{
          transformOrigin: 'center center',
          transform: `translate3d(${x.toFixed(1)}px, ${y.toFixed(1)}px, 0) scale(${scale.toFixed(4)}) rotateX(${rotateX.toFixed(2)}deg) rotateY(${rotateY.toFixed(2)}deg)`,
          filter: blur > 0.25 ? `blur(${blur.toFixed(1)}px)` : undefined,
        }}
      >
        {children}
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
