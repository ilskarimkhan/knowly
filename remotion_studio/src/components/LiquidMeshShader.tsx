import React, { useEffect, useRef } from 'react';
import { noise2D, noise3D } from '@remotion/noise';
import { useAudioData, visualizeAudio } from '@remotion/media-utils';
import { AbsoluteFill, interpolate, staticFile, useCurrentFrame, useVideoConfig } from 'remotion';
import { VisualPresetTheme } from '../presets';

interface LiquidMeshShaderProps {
  theme: VisualPresetTheme;
  variant?: 'fluid_mesh' | 'grid_3d' | 'orbits' | 'ribbons' | 'dot_grid';
  musicFile?: string;
  intensity?: number;
}

export const LiquidMeshShader: React.FC<LiquidMeshShaderProps> = ({
  theme,
  variant = 'fluid_mesh',
  musicFile,
  intensity = 1.0,
}) => {
  if (!musicFile) {
    return <LiquidMeshInner theme={theme} variant={variant} intensity={intensity} bassEnergy={0} />;
  }
  return <LiquidMeshWithAudio theme={theme} variant={variant} musicFile={musicFile} intensity={intensity} />;
};

const LiquidMeshWithAudio: React.FC<LiquidMeshShaderProps & { musicFile: string }> = ({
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

  return <LiquidMeshInner theme={theme} variant={variant} intensity={intensity} bassEnergy={bassEnergy} />;
};

const LiquidMeshInner: React.FC<{
  theme: VisualPresetTheme;
  variant: string;
  intensity: number;
  bassEnergy: number;
}> = ({ theme, variant, intensity, bassEnergy }) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  const pulse = 1 + interpolate(bassEnergy, [0, 0.55], [0, 0.28 * intensity], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const t = frame * 0.022;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const cw = 480;
    const ch = Math.max(270, Math.round((height / Math.max(1, width)) * cw));
    if (canvas.width !== cw || canvas.height !== ch) {
      canvas.width = cw;
      canvas.height = ch;
    }
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    ctx.clearRect(0, 0, cw, ch);
    const drawOrb = (nx: number, ny: number, radFrac: number, color: string, alpha: number) => {
      const gx = cw * (nx * 0.01);
      const gy = ch * (ny * 0.01);
      const r = Math.max(cw, ch) * radFrac * pulse;
      const grad = ctx.createRadialGradient(gx, gy, r * 0.04, gx, gy, r);
      grad.addColorStop(0, color);
      grad.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.globalAlpha = alpha;
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(gx, gy, r, 0, Math.PI * 2);
      ctx.fill();
    };

    const b1x = 50 + noise2D('lm1x', t, 0.15) * 28;
    const b1y = 44 + noise2D('lm1y', t, 0.35) * 24;
    const b2x = 22 + noise2D('lm2x', t * 0.9, 0.55) * 24;
    const b2y = 68 + noise2D('lm2y', t * 0.9, 0.75) * 20;
    const b3x = 80 + noise2D('lm3x', t * 1.15, 0.95) * 20;
    const b3y = 26 + noise2D('lm3y', t * 1.15, 1.25) * 20;

    ctx.globalCompositeOperation = theme.isDark ? 'screen' : 'source-over';
    drawOrb(b1x, b1y, 0.52, theme.accent, theme.isDark ? 0.52 : 0.24);
    drawOrb(b2x, b2y, 0.44, theme.accentSecondary, theme.isDark ? 0.42 : 0.18);
    drawOrb(b3x, b3y, 0.36, theme.accent, theme.isDark ? 0.28 : 0.14);

    // Animated flowing bezier ribbons driven by 3D noise
    ctx.globalCompositeOperation = 'source-over';
    ctx.globalAlpha = theme.isDark ? 0.28 : 0.18;
    ctx.strokeStyle = theme.accent;
    ctx.lineWidth = 2.0;
    for (let k = 0; k < 3; k++) {
      ctx.beginPath();
      for (let x = 0; x <= cw; x += 24) {
        const yOff = noise3D('meshRib', x * 0.008, k * 0.7, t * 1.4) * (ch * 0.14 * pulse);
        const y = ch * (0.36 + k * 0.14) + yOff;
        if (x === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();
    }
  }, [frame, height, pulse, t, theme.accent, theme.accentSecondary, theme.isDark, width]);

  const gridDots: React.ReactNode[] = [];
  if (variant === 'grid_3d') {
    const cols = 16;
    const rows = 8;
    const horizonY = height * 0.45;
    const floorDepth = height * 0.55;
    for (let r = 1; r <= rows; r++) {
      const z = r / rows;
      const yScreen = horizonY + Math.pow(z, 1.55) * floorDepth;
      const spreadX = 0.38 + z * 0.85;
      for (let c = 0; c < cols; c++) {
        const xNorm = c / (cols - 1) - 0.5;
        const xScreen = width * 0.5 + xNorm * width * spreadX;
        const wave = noise3D('wave3d', c * 0.26, r * 0.3, t * 1.3);
        const yOffset = wave * 28 * z * pulse;
        const dotR = (1.6 + z * 3.5) * (wave > 0.2 ? 1.35 : 1.0);
        gridDots.push(
          <circle
            key={`${r}-${c}`}
            cx={xScreen}
            cy={yScreen + yOffset}
            r={dotR}
            fill={wave > 0.22 ? theme.accent : theme.text}
            fillOpacity={(0.14 + z * 0.48) * (wave > 0.22 ? 1.15 : 0.75)}
          />
        );
      }
    }
  }

  return (
    <AbsoluteFill style={{ pointerEvents: 'none', overflow: 'hidden' }}>
      <canvas
        ref={canvasRef}
        style={{
          width: '100%',
          height: '100%',
          filter: 'blur(38px)',
        }}
      />
      {variant === 'grid_3d' ? (
        <svg width={width} height={height} style={{ position: 'absolute', inset: 0 }}>
          {gridDots}
        </svg>
      ) : null}
    </AbsoluteFill>
  );
};
