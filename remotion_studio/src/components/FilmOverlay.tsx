import React from 'react';
import { AbsoluteFill, useCurrentFrame } from 'remotion';

interface FilmOverlayProps {
  grainOpacity?: number;
  isDark?: boolean;
}

export const FilmOverlay: React.FC<FilmOverlayProps> = ({
  grainOpacity = 0.036,
  isDark = true,
}) => {
  const frame = useCurrentFrame();
  // Lightweight tiled CSS grain jitter (no expensive per-frame SVG feTurbulence)
  const ox = ((frame * 19) % 41) - 20;
  const oy = ((frame * 29) % 43) - 21;

  return (
    <AbsoluteFill style={{ pointerEvents: 'none', zIndex: 50, overflow: 'hidden' }}>
      {isDark ? (
        <AbsoluteFill
          style={{
            background: 'radial-gradient(ellipse at 50% 45%, rgba(0,0,0,0) 60%, rgba(0,0,0,0.34) 100%)',
          }}
        />
      ) : null}
      {grainOpacity > 0 ? (
        <div
          style={{
            position: 'absolute',
            inset: '-32px',
            opacity: grainOpacity,
            mixBlendMode: isDark ? 'screen' : 'multiply',
            transform: `translate(${ox}px, ${oy}px)`,
            backgroundImage:
              'repeating-radial-gradient(circle at 17% 32%, rgba(255,255,255,0.22) 0, rgba(0,0,0,0.22) 1px, transparent 2px)',
            backgroundSize: '18px 18px',
          }}
        />
      ) : null}
    </AbsoluteFill>
  );
};
