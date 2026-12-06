import React from 'react';
import { AbsoluteFill, Easing, Img, interpolate, staticFile, useCurrentFrame, useVideoConfig } from 'remotion';
import { ensureReadableAccent, isDarkColor } from '../color';

export interface LogoLockupFinaleProps {
  brandTitle: string;
  ctaText: string;
  logoSrc?: string;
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

/** Finale lockup showcasing user brand logo (if attached) or geometric emblem + title + CTA pill. */
export const LogoLockupFinale: React.FC<LogoLockupFinaleProps> = ({
  brandTitle,
  ctaText,
  logoSrc,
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
  const cleanLogo = String(logoSrc || '').replace(/\\/g, '/').replace(/^\/+/, '');
  const gapEnd = Math.max(0, Math.min(12, breathGapFrames));
  const localF = frame - gapEnd;

  const enterProg = interpolate(localF, [0, entryStyle === 'slam' ? 8 : 12], [0, 1], {
    easing: Easing.out(Easing.cubic),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const holdDrift = interpolate(localF, [8, Math.max(16, durationInFrames - gapEnd)], [1.0, 1.04], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const logoScale =
    localF < 0
      ? 0.85
      : interpolate(
          enterProg,
          [0, 1],
          [entryStyle === 'slam' ? (isPortrait ? 1.22 : 1.5) : 0.88, 1.0],
          {
            extrapolateLeft: 'clamp',
            extrapolateRight: 'clamp',
          }
        ) * holdDrift;

  const mainOpacity =
    localF < 0
      ? 0.05
      : interpolate(localF, [0, 5], [0, 1], {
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
    ? Math.max(48, Math.min(88, Math.round((width * 0.72) / Math.max(5, longest * 0.62))))
    : Math.max(60, Math.min(132, Math.round((baseDim * 0.74) / Math.max(5, longest * 0.6))));
  const subtleHalo = isDarkColor(bg)
    ? `radial-gradient(circle at 50% 48%, ${readableAccent}1E 0%, transparent 64%)`
    : `radial-gradient(circle at 50% 48%, ${readableAccent}14 0%, transparent 64%)`;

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
          transform: `scale(${logoScale.toFixed(4)})`,
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          gap: 24,
          maxWidth: isPortrait ? '88%' : '90%',
        }}
      >
        {cleanLogo ? (
          <div
            style={{
              width: isPortrait ? 132 : 116,
              height: isPortrait ? 132 : 116,
              borderRadius: 28,
              overflow: 'hidden',
              border: `2px solid ${readableAccent}55`,
              backgroundColor: isDarkColor(bg) ? 'rgba(255,255,255,0.06)' : 'rgba(15,23,42,0.04)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              padding: 14,
            }}
          >
            <Img
              src={staticFile(cleanLogo)}
              style={{ width: '100%', height: '100%', objectFit: 'contain' }}
            />
          </div>
        ) : (
          <div
            style={{
              width: 72,
              height: 6,
              borderRadius: 999,
              backgroundColor: readableAccent,
            }}
          />
        )}

        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            justifyContent: 'center',
            columnGap: '0.32em',
            rowGap: '0.10em',
            fontFamily: displayFont,
            fontSize,
            fontWeight: 800,
            letterSpacing: '-0.035em',
            lineHeight: 1.08,
            color: ink,
            textAlign: 'center',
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
            marginTop: 32,
            padding: '16px 38px',
            borderRadius: 999,
            backgroundColor: accent,
            color: ensureReadableAccent('#FFFFFF', accent, 4.5),
            fontFamily: bodyFont,
            fontSize: isPortrait ? 30 : 32,
            fontWeight: 700,
            letterSpacing: '-0.01em',
            boxShadow: `0 12px 32px ${accent}44`,
          }}
        >
          {ctaText}
        </div>
      ) : null}
    </AbsoluteFill>
  );
};
