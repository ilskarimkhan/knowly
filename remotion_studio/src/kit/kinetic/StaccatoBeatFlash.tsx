import React from 'react';
import { AbsoluteFill, Easing, interpolate, useCurrentFrame, useVideoConfig } from 'remotion';
import { contrastRatio } from '../color';

export interface StaccatoBeatFlashProps {
  words: string[];
  beatOffsets: number[];
  durationInFrames: number;
  brandAccent: string;
  displayFont: string;
  accentFont?: string;
}

/** Apple "Don't Blink" style ultra-fast polarity-inverting staccato cuts synced to beats. */
export const StaccatoBeatFlash: React.FC<StaccatoBeatFlashProps> = ({
  words,
  beatOffsets,
  durationInFrames,
  brandAccent,
  displayFont,
}) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const isPortrait = height > width;
  const baseDim = isPortrait ? Math.round(width * 1.12) : width;

  const items = words.length > 0 ? words : ['БЫСТРЕЕ', 'ЧИЩЕ', 'ТОЧНЕЕ'];
  const cuts = beatOffsets.length >= items.length
    ? beatOffsets.slice(0, items.length)
    : items.map((_, i) => Math.floor((i * durationInFrames) / items.length));

  let activeIdx = 0;
  for (let i = 0; i < cuts.length; i++) {
    if (frame >= cuts[i]) activeIdx = i;
  }

  const localFrame = Math.max(0, frame - cuts[activeIdx]);
  const currentText = items[activeIdx] || items[0];

  const punchScale = interpolate(localFrame, [0, 4], [1.1, 1.0], {
    easing: Easing.out(Easing.cubic),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  // Invert Pure Black <-> Pure White <-> Brand Accent on each word
  const mode = activeIdx % 3;
  const bg = mode === 0 ? '#050507' : mode === 1 ? '#FAFAFA' : brandAccent;
  const accentInk =
    contrastRatio('#FFFFFF', brandAccent) >= contrastRatio('#09090B', brandAccent)
      ? '#FFFFFF'
      : '#09090B';
  const ink = mode === 0 ? '#FAFAFA' : mode === 1 ? '#050507' : accentInk;

  const wordTokens = currentText.trim().split(/\s+/).filter(Boolean);
  const longest = wordTokens.reduce((m, w) => Math.max(m, w.length), 1);
  const maxPx = Math.min(168, Math.round((baseDim * 0.8) / Math.max(4, longest * 0.62)));
  const fontSize = Math.max(58, maxPx);

  return (
    <AbsoluteFill
      style={{
        backgroundColor: bg,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: isPortrait ? '0 52px' : '0 88px',
        overflow: 'hidden',
      }}
    >
      <div
        style={{
          display: 'flex',
          flexWrap: 'wrap',
          justifyContent: 'center',
          columnGap: '0.32em',
          rowGap: '0.10em',
          transform: `scale(${punchScale.toFixed(4)})`,
          fontFamily: displayFont,
          fontSize,
          fontWeight: 800,
          letterSpacing: '-0.035em',
          lineHeight: 1.08,
          color: ink,
          textAlign: 'center',
        }}
      >
        {wordTokens.map((w, idx) => (
          <span key={`${idx}-${w}`} style={{ display: 'inline-block' }}>
            {w}
          </span>
        ))}
      </div>
    </AbsoluteFill>
  );
};
