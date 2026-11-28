import React from 'react';
import { AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig } from 'remotion';

interface CameraRigProps {
  children: React.ReactNode;
  startScale?: number;
  endScale?: number;
  panY?: number;
}

export const CameraRig: React.FC<CameraRigProps> = ({
  children,
  startScale = 1.0,
  endScale = 1.045,
  panY = 0,
}) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();

  const scale = interpolate(frame, [0, Math.max(1, durationInFrames - 1)], [startScale, endScale], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const translateY = interpolate(frame, [0, Math.max(1, durationInFrames - 1)], [panY, -panY], {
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
