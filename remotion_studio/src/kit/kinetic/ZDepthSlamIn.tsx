import React from 'react';
import { AbsoluteFill, Easing, interpolate, useCurrentFrame, useVideoConfig } from 'remotion';
import { ensureReadableAccent } from '../color';

export interface ZDepthSlamInProps {
  headline: string;
  subline?: string;
  accentWord?: string;
  durationInFrames: number;
  bg: string;
  ink: string;
  accent: string;
  displayFont: string;
  bodyFont: string;
  accentFont?: string;
}

/** Heavy high-impact headline drop (scale 3.4 -> 1.0, blur 18px -> 0) + 4-frame deterministic micro-shake. */
export const ZDepthSlamIn: React.FC<ZDepthSlamInProps> = ({
  headline,
  subline,
  accentWord,
  durationInFrames,
  bg,
  ink,
  accent,
  displayFont,
  bodyFont,
  accentFont,
}) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const isPortrait = height > width;
  const baseDim = isPortrait ? Math.round(width * 1.12) : width;

  const readableAccent = ensureReadableAccent(accent, bg, 5.0);
  const slamProg = interpolate(frame, [0, 7], [0, 1], {
    easing: Easing.out(Easing.poly(4)),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const holdDrift = interpolate(frame, [7, durationInFrames], [1.0, 1.05], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const slamStartScale = isPortrait ? 1.24 : 3.4;
  const scale = frame < 7 ? interpolate(slamProg, [0, 1], [slamStartScale, 1.0]) : holdDrift;
  const blurPx = interpolate(slamProg, [0, 1], [18, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const opacity = interpolate(frame, [0, 4], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  // Deterministic 4-frame camera micro-shake right on impact (frames 6..10)
  const shakeX = frame === 6 ? -3 : frame === 7 ? 3 : frame === 8 ? -2 : frame === 9 ? 1.5 : 0;
  const shakeY = frame === 6 ? 2.5 : frame === 7 ? -2.5 : frame === 8 ? 1.5 : frame === 9 ? -1 : 0;

  const subOp = interpolate(frame, [10, 18], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const subY = interpolate(frame, [10, 18], [16, 0], {
    easing: Easing.out(Easing.cubic),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const words = String(headline || '').trim().split(/\s+/).filter(Boolean);
  const accClean = (accentWord || '').trim().toLowerCase().replace(/[.,!?:;«»"']/g, '');
  const fontSize = isPortrait
    ? Math.max(48, Math.min(82, Math.round(width * 0.076)))
    : Math.max(56, Math.min(116, Math.round(baseDim * 0.056)));

  return (
    <AbsoluteFill
      style={{
        backgroundColor: bg,
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        padding: isPortrait ? '0 52px' : '0 120px',
        overflow: 'hidden',
      }}
    >
      <div
        style={{
          transform: `translate3d(${shakeX}px, ${shakeY}px, 0) scale(${scale.toFixed(4)})`,
          filter: blurPx > 0.25 ? `blur(${blurPx.toFixed(1)}px)` : undefined,
          opacity,
          textAlign: 'center',
          fontFamily: displayFont,
          fontSize,
          fontWeight: 800,
          letterSpacing: '-0.035em',
          lineHeight: 1.14,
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

      {subline ? (
        <div
          style={{
            opacity: subOp,
            transform: `translate3d(0, ${subY.toFixed(1)}px, 0)`,
            marginTop: 18,
            fontFamily: bodyFont,
            fontSize: 34,
            fontWeight: 500,
            color: ink,
            textAlign: 'center',
            maxWidth: 960,
            lineHeight: 1.32,
          }}
        >
          {subline}
        </div>
      ) : null}
    </AbsoluteFill>
  );
};
