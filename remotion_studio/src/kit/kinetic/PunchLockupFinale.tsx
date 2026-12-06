import React from 'react';
import { AbsoluteFill, Easing, interpolate, useCurrentFrame, useVideoConfig } from 'remotion';
import { ensureReadableAccent, isDarkColor } from '../color';

export interface PunchLockupFinaleProps {
  brandTitle: string;
  ctaText: string;
  entryStyle?: 'slam' | 'tracking';
  breathGapFrames?: number;
  durationInFrames: number;
  bg: string;
  ink: string;
  accent: string;
  displayFont: string;
  bodyFont: string;
  accentFont?: string;
}

/** 0.3s dramatic breath pause followed by clean oversized centered brand lockup + 1 crisp CTA line (zero empty graphs). */
export const PunchLockupFinale: React.FC<PunchLockupFinaleProps> = ({
  brandTitle,
  ctaText,
  entryStyle = 'slam',
  breathGapFrames = 9,
  durationInFrames,
  bg,
  ink,
  accent,
  displayFont,
  bodyFont,
}) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const isPortrait = height > width;
  const baseDim = isPortrait ? Math.round(width * 1.15) : width;

  const readableAccent = ensureReadableAccent(accent, bg, 5.0);
  const gapEnd = Math.max(0, Math.min(12, breathGapFrames));
  const localF = frame - gapEnd;

  const enterProg = interpolate(localF, [0, entryStyle === 'slam' ? 7 : 12], [0, 1], {
    easing: entryStyle === 'slam' ? Easing.out(Easing.poly(4)) : Easing.out(Easing.cubic),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const holdDrift = interpolate(localF, [8, Math.max(16, durationInFrames - gapEnd)], [1.0, 1.04], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const scale =
    localF < 0
      ? 0.96
      : entryStyle === 'slam' && localF < 7
        ? interpolate(enterProg, [0, 1], [isPortrait ? 1.24 : 3.0, 1.0])
        : holdDrift;

  const blurPx =
    localF < 0
      ? 0
      : interpolate(enterProg, [0, 1], [entryStyle === 'slam' ? 14 : 10, 0], {
          extrapolateLeft: 'clamp',
          extrapolateRight: 'clamp',
        });

  const trackingEm =
    entryStyle === 'tracking'
      ? interpolate(enterProg, [0, 1], [isPortrait ? 0.1 : 0.22, -0.035], {
          extrapolateLeft: 'clamp',
          extrapolateRight: 'clamp',
        })
      : -0.035;

  const mainOpacity =
    localF < 0
      ? 0.04
      : interpolate(localF, [0, 4], [0, 1], {
          extrapolateLeft: 'clamp',
          extrapolateRight: 'clamp',
        });

  const ctaOp = interpolate(localF, [8, 16], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const ctaY = interpolate(localF, [8, 16], [16, 0], {
    easing: Easing.out(Easing.cubic),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const words = String(brandTitle || '').trim().split(/\s+/).filter(Boolean);
  const longest = words.reduce((m, w) => Math.max(m, w.length), 1);
  const fontSize = isPortrait
    ? Math.max(48, Math.min(90, Math.round((width * 0.72) / Math.max(5, longest * 0.62))))
    : Math.max(58, Math.min(148, Math.round((baseDim * 0.78) / Math.max(5, longest * 0.6))));
  const subtleHalo = isDarkColor(bg)
    ? `radial-gradient(circle at 50% 50%, ${readableAccent}1A 0%, transparent 64%)`
    : `radial-gradient(circle at 50% 50%, ${readableAccent}12 0%, transparent 64%)`;

  return (
    <AbsoluteFill
      style={{
        backgroundColor: bg,
        backgroundImage: subtleHalo,
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        padding: isPortrait ? '0 52px' : '0 100px',
        overflow: 'hidden',
      }}
    >
      <div
        style={{
          opacity: mainOpacity,
          transform: `scale(${scale.toFixed(4)})`,
          filter: blurPx > 0.25 ? `blur(${blurPx.toFixed(1)}px)` : undefined,
          fontFamily: displayFont,
          fontSize,
          fontWeight: 800,
          letterSpacing: `${trackingEm.toFixed(3)}em`,
          lineHeight: 1.1,
          color: ink,
          textAlign: 'center',
          padding: '18px 0',
          maxWidth: isPortrait ? '88%' : '90%',
          wordBreak: 'normal',
          overflowWrap: 'break-word',
        }}
      >
        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            justifyContent: 'center',
            columnGap: '0.32em',
            rowGap: '0.08em',
          }}
        >
          {words.map((w, idx) => (
            <span key={`${idx}-${w}`} style={{ display: 'inline-block' }}>
              {w}
            </span>
          ))}
        </div>
      </div>

      {ctaText ? (
        <div
          style={{
            opacity: ctaOp,
            transform: `translate3d(0, ${ctaY.toFixed(1)}px, 0)`,
            marginTop: 22,
            padding: '14px 36px',
            borderRadius: 999,
            backgroundColor: readableAccent,
            color: isDarkColor(readableAccent) ? '#FFFFFF' : '#050507',
            fontFamily: bodyFont,
            fontSize: 30,
            fontWeight: 700,
            letterSpacing: '-0.01em',
          }}
        >
          {ctaText}
        </div>
      ) : null}
    </AbsoluteFill>
  );
};
