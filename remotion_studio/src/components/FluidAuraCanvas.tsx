import React from 'react';
import { noise2D, noise3D } from '@remotion/noise';
import { useAudioData, visualizeAudio } from '@remotion/media-utils';
import { AbsoluteFill, interpolate, staticFile, useCurrentFrame, useVideoConfig } from 'remotion';
import { VisualPresetTheme } from '../presets';

interface FluidAuraCanvasProps {
  theme: VisualPresetTheme;
  variant?: 'fluid_mesh' | 'grid_3d' | 'orbits' | 'ribbons' | 'dot_grid';
  musicFile?: string;
  intensity?: number;
}

export const FluidAuraCanvas: React.FC<FluidAuraCanvasProps> = ({
  theme,
  variant = 'fluid_mesh',
  musicFile,
  intensity = 1.0,
}) => {
  if (!musicFile) {
    return <FluidAuraInner theme={theme} variant={variant} intensity={intensity} bassEnergy={0} />;
  }
  return <FluidAuraWithAudio theme={theme} variant={variant} musicFile={musicFile} intensity={intensity} />;
};

const FluidAuraWithAudio: React.FC<FluidAuraCanvasProps & { musicFile: string }> = ({
  theme,
  variant = 'fluid_mesh',
  musicFile,
  intensity = 1.0,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const audioData = useAudioData(staticFile(musicFile));

  let bassEnergy = 0;
  if (audioData) {
    const spec = visualizeAudio({ fps, frame, audioData, numberOfSamples: 16, smoothing: true });
    bassEnergy = ((spec[0] || 0) + (spec[1] || 0) + (spec[2] || 0)) / 3;
  }

  return <FluidAuraInner theme={theme} variant={variant} intensity={intensity} bassEnergy={bassEnergy} />;
};

const FluidAuraInner: React.FC<{
  theme: VisualPresetTheme;
  variant: string;
  intensity: number;
  bassEnergy: number;
}> = ({ theme, variant, intensity, bassEnergy }) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const t = frame * 0.016;
  const pulse = 1 + interpolate(bassEnergy, [0, 0.55], [0, 0.22 * intensity], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  // 3 volumetric @remotion/noise gradient blobs (blurred atmospheric depth)
  const blob1X = 50 + noise2D('b1x', t, 0.1) * 26;
  const blob1Y = 44 + noise2D('b1y', t, 0.3) * 22;
  const blob2X = 24 + noise2D('b2x', t * 0.8, 0.5) * 20;
  const blob2Y = 66 + noise2D('b2y', t * 0.8, 0.7) * 18;
  const blob3X = 78 + noise2D('b3x', t * 1.1, 0.9) * 18;
  const blob3Y = 28 + noise2D('b3y', t * 1.1, 1.1) * 18;

  const blobSize1 = Math.round(Math.min(width, height) * 0.68 * pulse);
  const blobSize2 = Math.round(Math.min(width, height) * 0.54 * pulse);

  // Optional 3D perspective dot-wave horizon overlay for 'grid_3d'
  const gridDots: React.ReactNode[] = [];
  if (variant === 'grid_3d') {
    const cols = 18;
    const rows = 9;
    const horizonY = height * 0.44;
    const floorDepth = height * 0.56;
    for (let r = 1; r <= rows; r++) {
      const z = r / rows; // 0 = far horizon, 1 = close foreground
      const yScreen = horizonY + Math.pow(z, 1.55) * floorDepth;
      const spreadX = 0.35 + z * 0.85;
      for (let c = 0; c < cols; c++) {
        const xNorm = c / (cols - 1) - 0.5;
        const xScreen = width * 0.5 + xNorm * width * spreadX;
        const wave = noise3D('wave3d', c * 0.25, r * 0.28, t * 1.3);
        const yOffset = wave * 28 * z * pulse;
        const dotR = (1.6 + z * 3.6) * (wave > 0.2 ? 1.35 : 1.0);
        gridDots.push(
          <circle
            key={`${r}-${c}`}
            cx={xScreen}
            cy={yScreen + yOffset}
            r={dotR}
            fill={wave > 0.22 ? theme.accent : theme.text}
            fillOpacity={(0.12 + z * 0.48) * (wave > 0.22 ? 1.15 : 0.75)}
          />
        );
      }
    }
  }

  return (
    <AbsoluteFill style={{ pointerEvents: 'none', overflow: 'hidden' }}>
      {/* Volumetric Blurred Fluid Blobs */}
      <div
        style={{
          position: 'absolute',
          left: `${blob1X}%`,
          top: `${blob1Y}%`,
          width: blobSize1,
          height: blobSize1,
          transform: 'translate(-50%, -50%)',
          borderRadius: '50%',
          background: `radial-gradient(circle, ${theme.accent}55 0%, ${theme.accent}18 45%, transparent 72%)`,
          filter: 'blur(72px)',
        }}
      />
      <div
        style={{
          position: 'absolute',
          left: `${blob2X}%`,
          top: `${blob2Y}%`,
          width: blobSize2,
          height: blobSize2,
          transform: 'translate(-50%, -50%)',
          borderRadius: '50%',
          background: `radial-gradient(circle, ${theme.accentSecondary}44 0%, transparent 70%)`,
          filter: 'blur(86px)',
        }}
      />
      <div
        style={{
          position: 'absolute',
          left: `${blob3X}%`,
          top: `${blob3Y}%`,
          width: blobSize2,
          height: blobSize2,
          transform: 'translate(-50%, -50%)',
          borderRadius: '50%',
          background: theme.isDark
            ? 'radial-gradient(circle, rgba(255,255,255,0.09) 0%, transparent 68%)'
            : `radial-gradient(circle, ${theme.accent}22 0%, transparent 68%)`,
          filter: 'blur(76px)',
        }}
      />

      {variant === 'grid_3d' ? (
        <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`}>
          {gridDots}
        </svg>
      ) : null}
    </AbsoluteFill>
  );
};
