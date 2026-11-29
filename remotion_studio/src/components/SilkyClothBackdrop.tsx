import React, { useEffect, useRef } from 'react';
import { noise2D } from '@remotion/noise';
import { useAudioData, visualizeAudio } from '@remotion/media-utils';
import { AbsoluteFill, interpolate, staticFile, useCurrentFrame, useVideoConfig } from 'remotion';
import { VisualPresetTheme } from '../presets';

interface SilkyClothBackdropProps {
  theme: VisualPresetTheme;
  musicFile?: string;
  phaseBoost?: number;
}

/** Raycast-style dark volumetric silky light folds responding to bass + UI phase shifts. */
export const SilkyClothBackdrop: React.FC<SilkyClothBackdropProps> = ({
  theme,
  musicFile,
  phaseBoost = 0,
}) => {
  if (!musicFile) {
    return <SilkyClothInner theme={theme} bassEnergy={0} phaseBoost={phaseBoost} />;
  }
  return <SilkyClothWithAudio theme={theme} musicFile={musicFile} phaseBoost={phaseBoost} />;
};

const SilkyClothWithAudio: React.FC<SilkyClothBackdropProps & { musicFile: string }> = ({
  theme,
  musicFile,
  phaseBoost = 0,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const audioData = useAudioData(staticFile(musicFile));

  let bassEnergy = 0;
  if (audioData) {
    const spec = visualizeAudio({ fps, frame, audioData, numberOfSamples: 16, smoothing: true });
    bassEnergy = ((spec[0] || 0) + (spec[1] || 0) + (spec[2] || 0)) / 3;
  }

  return <SilkyClothInner theme={theme} bassEnergy={bassEnergy} phaseBoost={phaseBoost} />;
};

const SilkyClothInner: React.FC<{
  theme: VisualPresetTheme;
  bassEnergy: number;
  phaseBoost: number;
}> = ({ theme, bassEnergy, phaseBoost }) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  const audioBoost = interpolate(bassEnergy, [0, 0.5], [0, 0.42], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const energy = 1 + audioBoost + phaseBoost * 0.45;
  const t = frame * 0.018;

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

    ctx.fillStyle = '#050508';
    ctx.fillRect(0, 0, cw, ch);

    // Layered diagonal silk ribbons with soft additive rim glow
    const layers = 6;
    for (let li = 0; li < layers; li++) {
      const baseRatio = 0.24 + li * 0.12;
      const amp = (24 + li * 8) * energy;
      const alpha = (0.14 + (li % 2) * 0.08 + phaseBoost * 0.08) * (1 - li * 0.07);

      ctx.save();
      ctx.beginPath();
      ctx.moveTo(0, ch);
      for (let x = 0; x <= cw; x += 18) {
        const nx = x / cw;
        const n1 = noise2D(`silk-${li}-a`, nx * 1.45 + t * (0.4 + li * 0.05), li * 0.7);
        const n2 = noise2D(`silk-${li}-b`, nx * 2.2 - t * 0.3, li * 1.3);
        const y = ch * baseRatio + n1 * amp + n2 * (amp * 0.45);
        ctx.lineTo(x, y);
      }
      ctx.lineTo(cw, ch);
      ctx.closePath();

      const grad = ctx.createLinearGradient(0, ch * (baseRatio - 0.18), cw, ch * (baseRatio + 0.34));
      grad.addColorStop(0, `${theme.accent}00`);
      grad.addColorStop(0.45, theme.accent);
      grad.addColorStop(0.75, '#FFFFFF');
      grad.addColorStop(1, 'rgba(5,5,8,0)');
      ctx.globalAlpha = Math.max(0.05, Math.min(0.42, alpha));
      ctx.fillStyle = grad;
      ctx.fill();

      // Specular silk crest highlight
      ctx.strokeStyle = li % 2 === 0 ? theme.accent : '#FFFFFF';
      ctx.globalAlpha = 0.18 + phaseBoost * 0.16;
      ctx.lineWidth = 1.6;
      ctx.stroke();
      ctx.restore();
    }
  }, [cwHeightKey(width, height), t, energy, phaseBoost, theme.accent]);

  return (
    <AbsoluteFill style={{ overflow: 'hidden', backgroundColor: '#050508' }}>
      <canvas
        ref={canvasRef}
        style={{
          width: '100%',
          height: '100%',
          filter: 'blur(18px) saturate(1.22)',
          transform: `scale(${(1.06 + phaseBoost * 0.04).toFixed(4)})`,
        }}
      />
      <AbsoluteFill
        style={{
          background: 'radial-gradient(circle at 50% 45%, rgba(5,5,8,0.12) 0%, rgba(5,5,8,0.68) 100%)',
        }}
      />
    </AbsoluteFill>
  );
};

function cwHeightKey(w: number, h: number): string {
  return `${w}x${h}`;
}
