import React from 'react';
import { noise2D, noise3D } from '@remotion/noise';
import { useAudioData, visualizeAudio } from '@remotion/media-utils';
import { AbsoluteFill, interpolate, staticFile, useCurrentFrame, useVideoConfig } from 'remotion';
import { VisualPresetTheme } from '../presets';

interface AbstractNoiseCanvasProps {
  theme: VisualPresetTheme;
  variant: 'ribbons' | 'orbits' | 'dot_grid';
  musicFile?: string;
  intensity?: number;
}

export const AbstractNoiseCanvas: React.FC<AbstractNoiseCanvasProps> = ({
  theme,
  variant,
  musicFile,
  intensity = 1,
}) => {
  if (!musicFile) {
    return <AbstractNoiseInner theme={theme} variant={variant} intensity={intensity} bassEnergy={0} />;
  }
  return (
    <AbstractNoiseWithAudio
      theme={theme}
      variant={variant}
      musicFile={musicFile}
      intensity={intensity}
    />
  );
};

const AbstractNoiseWithAudio: React.FC<
  AbstractNoiseCanvasProps & { musicFile: string }
> = ({ theme, variant, musicFile, intensity = 1 }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const audioData = useAudioData(staticFile(musicFile));

  let bassEnergy = 0;
  if (audioData) {
    const spectrum = visualizeAudio({
      fps,
      frame,
      audioData,
      numberOfSamples: 16,
      smoothing: true,
    });
    bassEnergy = ((spectrum[0] || 0) + (spectrum[1] || 0) + (spectrum[2] || 0)) / 3;
  }
  return (
    <AbstractNoiseInner
      theme={theme}
      variant={variant}
      intensity={intensity}
      bassEnergy={bassEnergy}
    />
  );
};

const AbstractNoiseInner: React.FC<{
  theme: VisualPresetTheme;
  variant: 'ribbons' | 'orbits' | 'dot_grid';
  intensity?: number;
  bassEnergy: number;
}> = ({ theme, variant, intensity = 1, bassEnergy }) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();

  const pulse = 1 + interpolate(bassEnergy, [0, 0.6], [0, 0.14 * intensity], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const t = frame * 0.014;

  if (variant === 'orbits') {
    const cx = width * 0.5;
    const cy = height * 0.5;
    const baseR = Math.min(width, height) * 0.18;
    const rings = [1, 1.55, 2.15, 2.75, 3.4];
    return (
      <AbsoluteFill style={{ pointerEvents: 'none', overflow: 'hidden' }}>
        <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`}>
          {rings.map((mult, idx) => {
            const n = noise2D(`orbit-${idx}`, t * (0.4 + idx * 0.1), idx);
            const rx = baseR * mult * (pulse + n * 0.04);
            const ry = rx * (0.72 + idx * 0.04);
            const rot = n * 18 + frame * (0.12 - idx * 0.02);
            const strokeOp = Math.max(0.09, 0.34 - idx * 0.045);
            return (
              <ellipse
                key={idx}
                cx={cx}
                cy={cy}
                rx={rx}
                ry={ry}
                fill="none"
                stroke={idx === 1 ? theme.accent : theme.text}
                strokeOpacity={idx === 1 ? 0.5 : strokeOp}
                strokeWidth={idx === 1 ? 2.6 : 1.4}
                transform={`rotate(${rot.toFixed(2)} ${cx} ${cy})`}
              />
            );
          })}
          {/* Ambient radial core */}
          <circle
            cx={cx}
            cy={cy}
            r={baseR * 0.85 * pulse}
            fill={theme.accent}
            fillOpacity={theme.isDark ? 0.07 : 0.05}
          />
        </svg>
      </AbsoluteFill>
    );
  }

  if (variant === 'dot_grid') {
    const cols = width > height ? 18 : 11;
    const rows = width > height ? 10 : 18;
    const cellW = width / (cols + 1);
    const cellH = height / (rows + 1);
    const dots: React.ReactNode[] = [];
    for (let r = 1; r <= rows; r++) {
      for (let c = 1; c <= cols; c++) {
        const n = noise3D('grid', c * 0.18, r * 0.18, t * 0.7);
        const active = n > 0.28;
        const radius = (active ? 3.4 : 1.7) * pulse;
        const opacity = active ? 0.34 : 0.11;
        dots.push(
          <circle
            key={`${r}-${c}`}
            cx={c * cellW + n * 10}
            cy={r * cellH + n * 8}
            r={radius}
            fill={active ? theme.accent : theme.text}
            fillOpacity={opacity}
          />
        );
      }
    }
    return (
      <AbsoluteFill style={{ pointerEvents: 'none', overflow: 'hidden' }}>
        <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`}>
          {dots}
        </svg>
      </AbsoluteFill>
    );
  }

  // Default: 'ribbons' — clean flowing procedural wave ribbons
  const ribbonCount = 7;
  const steps = 26;
  const paths: { d: string; accent: boolean; opacity: number }[] = [];
  for (let l = 0; l < ribbonCount; l++) {
    const yBase = height * (0.28 + l * 0.085);
    const pts: string[] = [];
    for (let s = 0; s <= steps; s++) {
      const x = (s / steps) * width;
      const n = noise3D(`rib-${l}`, s * 0.14, l * 0.35, t * 0.9);
      const y = yBase + n * 95 * pulse;
      pts.push(`${s === 0 ? 'M' : 'L'} ${x.toFixed(1)} ${y.toFixed(1)}`);
    }
    paths.push({
      d: pts.join(' '),
      accent: l === 2 || l === 4,
      opacity: l === 2 ? 0.52 : l === 4 ? 0.36 : 0.14,
    });
  }

  return (
    <AbsoluteFill style={{ pointerEvents: 'none', overflow: 'hidden' }}>
      <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`}>
        {paths.map((p, idx) => (
          <path
            key={idx}
            d={p.d}
            fill="none"
            stroke={p.accent ? theme.accent : theme.text}
            strokeOpacity={p.opacity}
            strokeWidth={p.accent ? 2.4 : 1.1}
          />
        ))}
      </svg>
    </AbsoluteFill>
  );
};
