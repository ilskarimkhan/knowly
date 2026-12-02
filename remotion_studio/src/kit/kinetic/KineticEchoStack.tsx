import React from 'react';
import { AbsoluteFill, Easing, interpolate, useCurrentFrame, useVideoConfig } from 'remotion';
import { ensureReadableAccent } from '../color';

export interface KineticEchoStackProps {
  lines: string[];
  beatOffsets: number[];
  durationInFrames: number;
  bg: string;
  ink: string;
  accent: string;
  displayFont: string;
}

/** Massive 4-5 line kinetic cascade where inactive lines stay outlined/dimmed and focus jumps down per beat. */
export const KineticEchoStack: React.FC<KineticEchoStackProps> = ({
  lines,
  beatOffsets,
  durationInFrames,
  bg,
  ink,
  accent,
  displayFont,
}) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const isPortrait = height > width;
  const baseDim = isPortrait ? Math.round(width * 1.15) : width;

  const list = (lines.length > 0 ? lines : ['СКОРОСТЬ', 'ТОЧНОСТЬ', 'КОНТРОЛЬ', 'СВОБОДА']).slice(0, 5);
  const cuts =
    beatOffsets.length >= list.length
      ? beatOffsets.slice(0, list.length)
      : list.map((_, i) => Math.floor((i * durationInFrames) / list.length));

  let activeIdx = 0;
  for (let i = 0; i < cuts.length; i++) {
    if (frame >= cuts[i]) activeIdx = i;
  }

  const readableAccent = ensureReadableAccent(accent, bg, 5.0);
  const longest = list.reduce((m, s) => Math.max(m, s.length), 1);
  const byWidth = Math.round((baseDim * 0.8) / Math.max(6, longest * 0.62));
  const byHeight = Math.round((height * 0.72) / (list.length * 1.18));
  const fontSize = Math.max(52, Math.min(138, Math.min(byWidth, byHeight)));

  const slideDrift = interpolate(frame, [0, durationInFrames], [10, -14], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  return (
    <AbsoluteFill
      style={{
        backgroundColor: bg,
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        padding: isPortrait ? '48px 44px' : '44px 80px',
        overflow: 'hidden',
      }}
    >
      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          gap: '0.06em',
          transform: `translate3d(0, ${slideDrift.toFixed(1)}px, 0)`,
          width: '100%',
        }}
      >
        {list.map((lineText, idx) => {
          const isActive = idx === activeIdx;
          const localF = Math.max(0, frame - cuts[idx]);
          const pop = isActive
            ? interpolate(localF, [0, 5], [1.0, 1.045], {
                easing: Easing.out(Easing.cubic),
                extrapolateLeft: 'clamp',
                extrapolateRight: 'clamp',
              })
            : 1.0;

          const wordTokens = lineText.trim().split(/\s+/).filter(Boolean);
          return (
            <div
              key={`${idx}-${lineText}`}
              style={{
                display: 'flex',
                flexWrap: 'wrap',
                justifyContent: 'center',
                columnGap: '0.32em',
                fontFamily: displayFont,
                fontSize,
                fontWeight: 800,
                letterSpacing: '-0.035em',
                lineHeight: 1.06,
                textAlign: 'center',
                transform: `scale(${pop.toFixed(4)})`,
                opacity: isActive ? 1.0 : 0.42,
                color: isActive ? (idx % 2 === 1 ? readableAccent : ink) : 'transparent',
                WebkitTextStroke: isActive ? '0px transparent' : `2px ${ink}`,
              }}
            >
              {wordTokens.map((w, wIdx) => (
                <span key={`${wIdx}-${w}`} style={{ display: 'inline-block' }}>
                  {w}
                </span>
              ))}
            </div>
          );
        })}
      </div>
    </AbsoluteFill>
  );
};
