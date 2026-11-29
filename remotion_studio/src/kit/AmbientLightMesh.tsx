import React from 'react';
import { useAudioData, visualizeAudio } from '@remotion/media-utils';
import { AbsoluteFill, interpolate, staticFile, useCurrentFrame, useVideoConfig } from 'remotion';
import { beatProgress } from './useGsapTimeline';

export interface PaletteTokens {
  bg: string;
  primary: string;
  secondary: string;
  accent: string;
  ink: string;
}

export interface AmbientLightMeshProps {
  palette: PaletteTokens;
  mode?: 'dark' | 'light' | 'editorial';
  showGrid?: boolean;
  grainOpacity?: number;
  musicFile?: string | null;
  beatFrames?: number[];
  intensity?: number;
}

function hexToRgba(hex: string, alpha: number): string {
  const clean = (hex || '#3B82F6').replace('#', '').trim();
  const full = clean.length === 3 ? clean.split('').map((c) => c + c).join('') : clean;
  const num = parseInt(full.slice(0, 6), 16);
  if (Number.isNaN(num)) return `rgba(59, 130, 246, ${alpha})`;
  const r = (num >> 16) & 255;
  const g = (num >> 8) & 255;
  const b = num & 255;
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

const AmbientAudioReader: React.FC<{
  musicFile: string;
  renderInner: (bassEnergy: number) => React.ReactNode;
}> = ({ musicFile, renderInner }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const audioData = useAudioData(staticFile(musicFile));
  let bass = 0;
  if (audioData) {
    try {
      const spectrum = visualizeAudio({
        fps,
        frame,
        audioData,
        numberOfSamples: 16,
        smoothing: true,
      });
      bass = ((spectrum[0] || 0) + (spectrum[1] || 0) + (spectrum[2] || 0)) / 3;
    } catch {
      bass = 0;
    }
  }
  return <>{renderInner(bass)}</>;
};

export const AmbientLightMesh: React.FC<AmbientLightMeshProps> = ({
  palette,
  mode = 'dark',
  showGrid = false,
  grainOpacity = 0.032,
  musicFile,
  beatFrames = [],
  intensity = 1.0,
}) => {
  const renderMesh = (bassEnergy: number) => (
    <AmbientMeshCanvas
      palette={palette}
      mode={mode}
      showGrid={showGrid}
      grainOpacity={grainOpacity}
      beatFrames={beatFrames}
      intensity={intensity}
      bassEnergy={bassEnergy}
    />
  );

  if (musicFile) {
    return <AmbientAudioReader musicFile={musicFile} renderInner={renderMesh} />;
  }
  return renderMesh(0);
};

const AmbientMeshCanvas: React.FC<{
  palette: PaletteTokens;
  mode: 'dark' | 'light' | 'editorial';
  showGrid: boolean;
  grainOpacity: number;
  beatFrames: number[];
  intensity: number;
  bassEnergy: number;
}> = ({ palette, mode, showGrid, grainOpacity, beatFrames, intensity, bassEnergy }) => {
  const frame = useCurrentFrame();
  const beatPulse = beatProgress(frame, beatFrames, 12);
  const audioLift = interpolate(bassEnergy, [0, 0.45], [0, 0.22], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const breath = 1 + (beatPulse * 0.06 + audioLift) * intensity;

  const isLight = mode === 'light' || mode === 'editorial';
  const t = frame * 0.022;

  const orb1X = 18 + Math.sin(t * 0.9) * 8;
  const orb1Y = 22 + Math.cos(t * 0.7) * 7;
  const orb2X = 78 + Math.cos(t * 0.65) * 9;
  const orb2Y = 68 + Math.sin(t * 0.85) * 8;
  const orb3X = 52 + Math.sin(t * 0.5 + 1.4) * 11;
  const orb3Y = 42 + Math.cos(t * 0.6 + 0.8) * 10;

  const alpha1 = (isLight ? 0.16 : 0.28) * Math.min(1.25, breath);
  const alpha2 = (isLight ? 0.12 : 0.22) * Math.min(1.25, breath);
  const alpha3 = (isLight ? 0.09 : 0.15) * Math.min(1.25, breath);

  const gridLineColor = isLight ? 'rgba(18, 18, 22, 0.045)' : 'rgba(255, 255, 255, 0.045)';

  return (
    <AbsoluteFill style={{ backgroundColor: palette.bg, overflow: 'hidden', pointerEvents: 'none' }}>
      {/* Volumetric Gradient Cloud 1 */}
      <div
        style={{
          position: 'absolute',
          inset: '-18%',
          background: `radial-gradient(ellipse 52% 46% at ${orb1X.toFixed(2)}% ${orb1Y.toFixed(2)}%, ${hexToRgba(palette.primary, alpha1)} 0%, transparent 72%)`,
          transform: `scale(${(1 + audioLift * 0.18).toFixed(4)})`,
        }}
      />
      {/* Volumetric Gradient Cloud 2 */}
      <div
        style={{
          position: 'absolute',
          inset: '-18%',
          background: `radial-gradient(ellipse 48% 50% at ${orb2X.toFixed(2)}% ${orb2Y.toFixed(2)}%, ${hexToRgba(palette.accent, alpha2)} 0%, transparent 74%)`,
          transform: `scale(${(1 + beatPulse * 0.05).toFixed(4)})`,
        }}
      />
      {/* Volumetric Gradient Cloud 3 */}
      <div
        style={{
          position: 'absolute',
          inset: '-18%',
          background: `radial-gradient(ellipse 56% 42% at ${orb3X.toFixed(2)}% ${orb3Y.toFixed(2)}%, ${hexToRgba(palette.secondary, alpha3)} 0%, transparent 76%)`,
        }}
      />

      {/* Optional 1px subtle architectural grid */}
      {showGrid ? (
        <AbsoluteFill
          style={{
            backgroundImage: `linear-gradient(to right, ${gridLineColor} 1px, transparent 1px), linear-gradient(to bottom, ${gridLineColor} 1px, transparent 1px)`,
            backgroundSize: '88px 88px',
            maskImage: 'radial-gradient(circle at 50% 50%, rgba(0,0,0,0.85) 20%, transparent 92%)',
            WebkitMaskImage:
              'radial-gradient(circle at 50% 50%, rgba(0,0,0,0.85) 20%, transparent 92%)',
          }}
        />
      ) : null}

      {/* Soft edge vignette */}
      <AbsoluteFill
        style={{
          background: isLight
            ? 'radial-gradient(circle at 50% 50%, transparent 56%, rgba(18,18,22,0.06) 100%)'
            : 'radial-gradient(circle at 50% 50%, transparent 48%, rgba(0,0,0,0.52) 100%)',
        }}
      />

      {/* Subtle procedural film grain */}
      {grainOpacity > 0 ? (
        <svg
          width="100%"
          height="100%"
          style={{
            position: 'absolute',
            inset: 0,
            opacity: grainOpacity,
            mixBlendMode: isLight ? 'multiply' : 'screen',
          }}
        >
          <filter id="kit-film-grain">
            <feTurbulence
              type="fractalNoise"
              baseFrequency="0.78"
              numOctaves="2"
              seed={(frame % 12) + 1}
              stitchTiles="stitch"
            />
          </filter>
          <rect width="100%" height="100%" filter="url(#kit-film-grain)" />
        </svg>
      ) : null}
    </AbsoluteFill>
  );
};
