import React from 'react';
import { AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig } from 'remotion';

interface CameraRigProps {
  children: React.ReactNode;
  startScale?: number;
  endScale?: number;
  panY?: number;
  cameraBoost?: number;
  durationInFrames?: number;
}

export const CameraRig: React.FC<CameraRigProps> = ({
  children,
  startScale = 0.99,
  endScale = 1.07,
  panY = 8,
  cameraBoost = 1.0,
  durationInFrames,
}) => {
  const frame = useCurrentFrame();
  const { durationInFrames: compDur } = useVideoConfig();
  const dur = Math.max(3, (durationInFrames ?? compDur) - 1);
  const boost = Math.max(0.8, cameraBoost);

  const s0 = startScale;
  const sMid = s0 + (endScale - s0) * 0.52 * boost;
  const sEnd = s0 + (endScale - s0) * boost;

  const scale = interpolate(frame, [0, Math.floor(dur * 0.45), dur], [s0, sMid, sEnd], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const translateY = interpolate(frame, [0, dur], [panY * boost, -panY * boost], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  return (
    <AbsoluteFill
      style={{
        transform: `scale(${scale.toFixed(4)}) translateY(${translateY.toFixed(2)}px)`,
        transformOrigin: 'center center',
      }}
    >
      {children}
    </AbsoluteFill>
  );
};
