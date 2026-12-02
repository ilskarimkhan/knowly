import React from 'react';
import { AbsoluteFill, Easing, interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';
import { ensureReadableAccent, isDarkColor } from '../color';

export interface MetricCounterPunchProps {
  value: string;
  suffix?: string;
  label: string;
  subline?: string;
  durationInFrames: number;
  bg: string;
  ink: string;
  accent: string;
  displayFont: string;
  bodyFont: string;
}

/** Deterministic spring-overshoot metric counter for verified stats (0.2°C, 10×, 99.9%). */
export const MetricCounterPunch: React.FC<MetricCounterPunchProps> = ({
  value,
  suffix = '',
  label,
  subline,
  durationInFrames,
  bg,
  ink,
  accent,
  displayFont,
  bodyFont,
}) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isPortrait = height > width;
  const baseDim = isPortrait ? Math.round(width * 1.12) : width;

  const readableAccent = ensureReadableAccent(accent, bg, 5.0);
  const countDur = Math.max(14, Math.min(26, Math.floor(durationInFrames * 0.48)));
  const countProg = interpolate(frame, [2, countDur], [0, 1], {
    easing: Easing.out(Easing.cubic),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const spr = spring({
    frame,
    fps,
    config: { damping: 13, stiffness: 220, mass: 0.6 },
  });
  const popScale =
    interpolate(spr, [0, 1], [0.78, 1.0], {
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    }) *
    interpolate(frame, [countDur, durationInFrames], [1.0, 1.035], {
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    });

  const labelOp = interpolate(frame, [6, 15], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const labelY = interpolate(frame, [6, 15], [18, 0], {
    easing: Easing.out(Easing.cubic),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const rawVal = String(value || '10').trim();
  const numMatch = rawVal.match(/^([^0-9-]*)(-?\d+(?:[.,]\d+)?)(.*)$/);
  let animatedValue = rawVal;
  if (numMatch) {
    const [, prefix, numStr, tail] = numMatch;
    const sep = numStr.includes(',') ? ',' : '.';
    const decimals = numStr.includes('.') || numStr.includes(',') ? numStr.split(/[.,]/)[1].length : 0;
    const targetNum = parseFloat(numStr.replace(',', '.'));
    if (!Number.isNaN(targetNum)) {
      const curNum = targetNum * countProg;
      const formatted = decimals > 0 ? curNum.toFixed(decimals).replace('.', sep) : String(Math.round(curNum));
      animatedValue = `${prefix}${formatted}${tail}`;
    }
  }

  const metricFontPx = Math.max(88, Math.min(184, Math.round(baseDim * 0.105)));
  const labelFontPx = Math.max(34, Math.min(62, Math.round(baseDim * 0.036)));
  const glow = isDarkColor(bg)
    ? `radial-gradient(circle at 50% 44%, ${readableAccent}24 0%, transparent 62%)`
    : `radial-gradient(circle at 50% 44%, ${readableAccent}16 0%, transparent 62%)`;

  return (
    <AbsoluteFill
      style={{
        backgroundColor: bg,
        backgroundImage: glow,
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        padding: isPortrait ? '0 56px' : '0 120px',
        overflow: 'hidden',
      }}
    >
      <div
        style={{
          transform: `scale(${popScale.toFixed(4)})`,
          display: 'flex',
          alignItems: 'baseline',
          justifyContent: 'center',
          gap: '0.14em',
          fontFamily: displayFont,
          fontSize: metricFontPx,
          fontWeight: 800,
          letterSpacing: '-0.04em',
          lineHeight: 1.0,
          color: ink,
          textAlign: 'center',
        }}
      >
        <span>{animatedValue}</span>
        {suffix ? <span style={{ color: readableAccent }}>{suffix}</span> : null}
      </div>

      <div
        style={{
          opacity: labelOp,
          transform: `translate3d(0, ${labelY.toFixed(1)}px, 0)`,
          marginTop: isPortrait ? 24 : 20,
          fontFamily: bodyFont,
          fontSize: labelFontPx,
          fontWeight: 600,
          color: ink,
          textAlign: 'center',
          maxWidth: isPortrait ? '92%' : 1120,
          lineHeight: 1.25,
        }}
      >
        {label}
      </div>

      {subline ? (
        <div
          style={{
            opacity: labelOp * 0.78,
            marginTop: 14,
            fontFamily: bodyFont,
            fontSize: isPortrait ? 28 : 30,
            fontWeight: 500,
            color: ink,
            textAlign: 'center',
            maxWidth: isPortrait ? '90%' : 960,
          }}
        >
          {subline}
        </div>
      ) : null}
    </AbsoluteFill>
  );
};
