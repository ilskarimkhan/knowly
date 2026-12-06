import React from 'react';
import { AbsoluteFill, Easing, OffthreadVideo, interpolate, staticFile, useCurrentFrame } from 'remotion';

export type BrollFramingMode = 'full_bleed' | 'split_frame' | 'cinema_frame';

export interface CinematicBrollProps {
  src: string;
  sceneDurationFrames: number;
  mode?: BrollFramingMode;
  splitSide?: 'left' | 'right';
  startFromFrames?: number;
  zoomFrom?: number;
  zoomTo?: number;
  scrimOpacity?: number;
  scrimDirection?: 'bottom' | 'left' | 'radial' | 'all';
  borderRadius?: number;
  playbackRate?: number;
  borderColor?: string;
}

function normalizeStaticSrc(raw: string): string {
  return String(raw || '').replace(/\\/g, '/').replace(/^\/+/, '');
}

export const CinematicBroll: React.FC<CinematicBrollProps> = ({
  src,
  sceneDurationFrames,
  mode = 'full_bleed',
  splitSide = 'right',
  startFromFrames = 0,
  zoomFrom = 1.0,
  zoomTo = 1.08,
  scrimOpacity = 0.56,
  scrimDirection = 'bottom',
  borderRadius = 24,
  playbackRate = 1.0,
  borderColor = 'rgba(255,255,255,0.14)',
}) => {
  const frame = useCurrentFrame();
  const dur = Math.max(24, sceneDurationFrames);
  const scale = interpolate(frame, [0, dur], [zoomFrom, zoomTo], {
    easing: Easing.inOut(Easing.quad),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const cleanSrc = normalizeStaticSrc(src);

  const scrimBg =
    scrimDirection === 'left'
      ? `linear-gradient(90deg, rgba(6,7,11,${Math.min(0.88, scrimOpacity + 0.16)}) 0%, rgba(6,7,11,${(scrimOpacity * 0.55).toFixed(2)}) 52%, rgba(6,7,11,0.12) 100%)`
      : scrimDirection === 'radial'
        ? `radial-gradient(circle at 50% 48%, rgba(6,7,11,${(scrimOpacity * 0.45).toFixed(2)}) 0%, rgba(6,7,11,${Math.min(0.9, scrimOpacity + 0.25).toFixed(2)}) 100%)`
        : scrimDirection === 'all'
          ? `linear-gradient(180deg, rgba(6,7,11,${scrimOpacity.toFixed(2)}) 0%, rgba(6,7,11,${(scrimOpacity * 0.72).toFixed(2)}) 50%, rgba(6,7,11,${Math.min(0.9, scrimOpacity + 0.22).toFixed(2)}) 100%)`
          : `linear-gradient(180deg, rgba(6,7,11,0.22) 0%, rgba(6,7,11,0.18) 38%, rgba(6,7,11,${Math.min(0.92, scrimOpacity + 0.24).toFixed(2)}) 100%)`;

  const videoNode = (
    <div
      style={{
        position: 'relative',
        width: '100%',
        height: '100%',
        overflow: 'hidden',
        borderRadius: mode === 'full_bleed' ? 0 : borderRadius,
        border: mode === 'full_bleed' ? 'none' : `1px solid ${borderColor}`,
        boxShadow: mode === 'full_bleed' ? 'none' : '0 32px 84px rgba(0, 0, 0, 0.42)',
      }}
    >
      <div
        style={{
          width: '100%',
          height: '100%',
          transform: `scale(${scale.toFixed(4)})`,
          transformOrigin: 'center center',
        }}
      >
        <OffthreadVideo
          src={staticFile(cleanSrc)}
          muted
          startFrom={startFromFrames}
          playbackRate={playbackRate}
          style={{
            width: '100%',
            height: '100%',
            objectFit: 'cover',
            filter: 'contrast(1.08) saturate(0.92)',
          }}
        />
      </div>
      <AbsoluteFill style={{ background: scrimBg, pointerEvents: 'none' }} />
    </div>
  );

  if (mode === 'split_frame') {
    return (
      <div
        style={{
          position: 'absolute',
          top: 56,
          bottom: 56,
          left: splitSide === 'left' ? 56 : '51%',
          right: splitSide === 'right' ? 56 : '51%',
        }}
      >
        {videoNode}
      </div>
    );
  }

  if (mode === 'cinema_frame') {
    return (
      <div
        style={{
          position: 'absolute',
          inset: '8% 7%',
        }}
      >
        {videoNode}
      </div>
    );
  }

  return <AbsoluteFill>{videoNode}</AbsoluteFill>;
};
