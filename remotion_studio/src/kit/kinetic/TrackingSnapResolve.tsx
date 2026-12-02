import React from 'react';
import { AbsoluteFill, Easing, interpolate, useCurrentFrame, useVideoConfig } from 'remotion';
import { ensureReadableAccent } from '../color';

export interface TrackingSnapResolveProps {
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

/** OpenAI minimalist tracking resolve: wide blurred entry snapping into tight focus, receding cleanly on exit. */
export const TrackingSnapResolve: React.FC<TrackingSnapResolveProps> = ({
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
  const enterEnd = Math.min(14, Math.floor(durationInFrames * 0.35));
  const exitStart = Math.max(enterEnd + 8, durationInFrames - 10);

  const enterProg = interpolate(frame, [0, enterEnd], [0, 1], {
    easing: Easing.out(Easing.cubic),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const exitProg = interpolate(frame, [exitStart, durationInFrames], [0, 1], {
    easing: Easing.in(Easing.cubic),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const letterSpacingEm = interpolate(enterProg, [0, 1], [0.24, -0.035], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const blurIn = interpolate(enterProg, [0, 1], [10, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const blurOut = interpolate(exitProg, [0, 1], [0, 10], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const totalBlur = Math.max(blurIn, blurOut);
  const scale =
    interpolate(frame, [0, exitStart], [0.98, 1.02], {
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    }) -
    exitProg * 0.16;

  const opacity =
    interpolate(enterProg, [0, 0.5], [0.25, 1], {
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    }) *
    (1 - exitProg);

  const subOp =
    interpolate(frame, [enterEnd - 2, enterEnd + 8], [0, 1], {
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    }) *
    (1 - exitProg);

  const words = String(headline || '').trim().split(/\s+/).filter(Boolean);
  const accClean = (accentWord || '').trim().toLowerCase().replace(/[.,!?:;«»"']/g, '');
  const fontSize = Math.max(52, Math.min(104, Math.round(baseDim * 0.054)));

  return (
    <AbsoluteFill
      style={{
        backgroundColor: bg,
        display: 'flex',
        flexDirection: 'column',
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
          filter: totalBlur > 0.25 ? `blur(${totalBlur.toFixed(1)}px)` : undefined,
          fontFamily: displayFont,
          fontSize,
          fontWeight: 700,
          letterSpacing: `${letterSpacingEm.toFixed(3)}em`,
          lineHeight: 1.15,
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

      {subline ? (
        <div
          style={{
            opacity: subOp,
            marginTop: 14,
            fontFamily: bodyFont,
            fontSize: 32,
            fontWeight: 500,
            color: ink,
            textAlign: 'center',
            maxWidth: 920,
            lineHeight: 1.32,
          }}
        >
          {subline}
        </div>
      ) : null}
    </AbsoluteFill>
  );
};
