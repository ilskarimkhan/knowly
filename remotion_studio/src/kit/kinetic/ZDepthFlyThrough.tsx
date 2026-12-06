import React from 'react';
import { AbsoluteFill, Easing, interpolate, useCurrentFrame, useVideoConfig } from 'remotion';
import { ensureReadableAccent } from '../color';

export interface ZDepthFlyThroughProps {
  headline: string;
  accentWord?: string;
  durationInFrames: number;
  bg: string;
  ink: string;
  accent: string;
  displayFont: string;
  accentFont?: string;
}

/** Text holds with subtle drift then launches exponentially past the camera lens (scale 1.08 -> 14.0). */
export const ZDepthFlyThrough: React.FC<ZDepthFlyThroughProps> = ({
  headline,
  accentWord,
  durationInFrames,
  bg,
  ink,
  accent,
  displayFont,
  accentFont,
}) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const isPortrait = height > width;
  const baseDim = isPortrait ? Math.round(width * 1.12) : width;

  const readableAccent = ensureReadableAccent(accent, bg, 5.0);
  const flyStart = Math.max(18, Math.floor(durationInFrames * 0.74));

  const enterOp = interpolate(frame, [0, 6], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const baseScale = interpolate(frame, [0, flyStart], [0.84, 1.18], {
    easing: Easing.out(Easing.quad),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const flyScale = interpolate(frame, [flyStart, durationInFrames], [1.18, 14.0], {
    easing: Easing.in(Easing.exp),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const flyBlur = interpolate(frame, [flyStart, durationInFrames], [0, 14], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const exitOp = interpolate(frame, [durationInFrames - 4, durationInFrames], [1, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const scale = frame < flyStart ? baseScale : flyScale;
  const opacity = enterOp * exitOp;
  const words = String(headline || '').trim().split(/\s+/).filter(Boolean);
  const accClean = (accentWord || '').trim().toLowerCase().replace(/[.,!?:;«»"']/g, '');
  const fontSize = Math.max(56, Math.min(110, Math.round(baseDim * 0.055)));

  return (
    <AbsoluteFill
      style={{
        backgroundColor: bg,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: isPortrait ? '0 52px' : '0 110px',
        overflow: 'hidden',
      }}
    >
      <div
        style={{
          opacity,
          transform: `scale(${scale.toFixed(4)})`,
          filter: flyBlur > 0.25 ? `blur(${flyBlur.toFixed(1)}px)` : undefined,
          fontFamily: displayFont,
          fontSize,
          fontWeight: 800,
          letterSpacing: '-0.035em',
          lineHeight: 1.14,
          textAlign: 'center',
          padding: '18px 0',
        }}
      >
        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            justifyContent: 'center',
            columnGap: '0.32em',
            rowGap: '0.10em',
          }}
        >
          {words.map((w, idx) => {
            const wNorm = w.toLowerCase().replace(/[.,!?:;«»"']/g, '');
            const isAcc = Boolean(accClean) && (wNorm === accClean || wNorm.includes(accClean));
            return (
              <span
                key={`${idx}-${w}`}
                style={{
                  display: 'inline-block',
                  color: isAcc ? readableAccent : ink,
                  fontFamily: isAcc && accentFont ? accentFont : undefined,
                  fontStyle: isAcc && accentFont ? 'italic' : undefined,
                  paddingLeft: isAcc && accentFont ? '0.06em' : undefined,
                  paddingRight: isAcc && accentFont ? '0.08em' : undefined,
                }}
              >
                {w}
              </span>
            );
          })}
        </div>
      </div>
    </AbsoluteFill>
  );
};
