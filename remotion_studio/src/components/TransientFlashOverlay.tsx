import React from 'react';
import { AbsoluteFill, interpolate, useCurrentFrame } from 'remotion';

interface TransientFlashOverlayProps {
  flashFrames: number[];
  color?: string;
}

/** 2-frame audio-reactive transient flash overlay (opacity 0.35 -> 0) on heavy hits. */
export const TransientFlashOverlay: React.FC<TransientFlashOverlayProps> = ({
  flashFrames,
  color = '#FFFFFF',
}) => {
  const frame = useCurrentFrame();
  if (!flashFrames || flashFrames.length === 0) {
    return null;
  }

  let peakOp = 0;
  for (const f0 of flashFrames) {
    const dt = frame - f0;
    if (dt >= 0 && dt <= 2) {
      const op = interpolate(dt, [0, 2], [0.35, 0], {
        extrapolateLeft: 'clamp',
        extrapolateRight: 'clamp',
      });
      peakOp = Math.max(peakOp, op);
    }
  }

  if (peakOp <= 0.01) {
    return null;
  }

  return (
    <AbsoluteFill
      style={{
        backgroundColor: color,
        opacity: peakOp,
        mixBlendMode: 'screen',
        pointerEvents: 'none',
      }}
    />
  );
};
