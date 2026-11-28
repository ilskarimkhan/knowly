import React from 'react';
import { AbsoluteFill, useCurrentFrame } from 'remotion';

interface FilmOverlayProps {
  grainOpacity?: number;
  isDark?: boolean;
}

export const FilmOverlay: React.FC<FilmOverlayProps> = ({
  grainOpacity = 0.038,
  isDark = true,
}) => {
  const frame = useCurrentFrame();
  const seed = (frame % 24) + 1;

  return (
    <AbsoluteFill style={{ pointerEvents: 'none', zIndex: 50 }}>
      {/* Soft vignette ONLY on dark scenes — keeps light scenes razor-clean Apple white */}
      {isDark ? (
        <AbsoluteFill
          style={{
            background: 'radial-gradient(ellipse at 50% 45%, rgba(0,0,0,0) 60%, rgba(0,0,0,0.34) 100%)',
          }}
        />
      ) : null}
      {/* Deterministic animated subtle film grain */}
      {grainOpacity > 0 ? (
        <svg
          width="100%"
          height="100%"
          style={{ position: 'absolute', inset: 0, opacity: grainOpacity, mixBlendMode: isDark ? 'screen' : 'multiply' }}
        >
          <filter id={`grain-${seed}`}>
            <feTurbulence type="fractalNoise" baseFrequency="0.78" numOctaves="2" seed={seed} stitchTiles="stitch" />
          </filter>
          <rect width="100%" height="100%" filter={`url(#grain-${seed})`} />
        </svg>
      ) : null}
    </AbsoluteFill>
  );
};
