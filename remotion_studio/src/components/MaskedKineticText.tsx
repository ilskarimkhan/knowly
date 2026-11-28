import React from 'react';
import { interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';
import { VisualPresetTheme } from '../presets';

interface MaskedKineticTextProps {
  text: string;
  accentWord?: string;
  theme: VisualPresetTheme;
  fontSize: number;
  lineHeight?: number;
  align?: 'left' | 'center';
  staggerFrames?: number;
  startFrame?: number;
  instantFirstFrame?: boolean;
  blurDissolve?: boolean;
  maxWidth?: number | string;
}

export const MaskedKineticText: React.FC<MaskedKineticTextProps> = ({
  text,
  accentWord = '',
  theme,
  fontSize,
  lineHeight = 1.18,
  align = 'center',
  staggerFrames = 2,
  startFrame = 0,
  instantFirstFrame = false,
  blurDissolve = false,
  maxWidth = '100%',
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const words = text.split(/\s+/).filter(Boolean);
  const cleanAccent = accentWord.toLowerCase().replace(/[.,!?:;«»"'—]/g, '');

  return (
    <div
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        justifyContent: align === 'center' ? 'center' : 'flex-start',
        gap: `0 ${Math.round(fontSize * 0.23)}px`,
        rowGap: Math.round(fontSize * 0.08),
        maxWidth,
        margin: align === 'center' ? '0 auto' : undefined,
      }}
    >
      {words.map((word, idx) => {
        const cleanWord = word.toLowerCase().replace(/[.,!?:;«»"'—]/g, '');
        const isAccent = Boolean(cleanAccent) && (cleanWord === cleanAccent || cleanWord.includes(cleanAccent));

        const effectiveFrame = instantFirstFrame
          ? frame + 7 - idx * staggerFrames
          : frame - startFrame - idx * staggerFrames;

        const prog = spring({
          frame: Math.max(0, effectiveFrame),
          fps,
          config: { damping: 16, stiffness: 195, mass: 0.65 },
        });

        const yPct = interpolate(prog, [0, 1], [105, 0], {
          extrapolateLeft: 'clamp',
          extrapolateRight: 'clamp',
        });
        const opacity = interpolate(prog, [0, 0.25, 1], [instantFirstFrame && idx < 2 ? 0.88 : 0, 1, 1], {
          extrapolateLeft: 'clamp',
          extrapolateRight: 'clamp',
        });
        const blurPx = blurDissolve
          ? interpolate(prog, [0, 1], [11, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' })
          : 0;

        return (
          <span
            key={`${idx}-${word}`}
            style={{
              display: 'inline-block',
              overflow: 'hidden',
              verticalAlign: 'bottom',
              paddingTop: 6,
              paddingBottom: Math.max(10, Math.round(fontSize * 0.14)),
              paddingRight: isAccent ? 12 : 4,
            }}
          >
            <span
              style={{
                display: 'inline-block',
                transform: `translateY(${yPct.toFixed(2)}%)`,
                opacity,
                filter: blurPx > 0.1 ? `blur(${blurPx.toFixed(1)}px)` : undefined,
                fontFamily: isAccent ? theme.serifFont : theme.displayFont,
                fontStyle: isAccent ? 'italic' : 'normal',
                fontWeight: isAccent ? 600 : 700,
                fontSize: isAccent ? Math.round(fontSize * 1.07) : fontSize,
                lineHeight: Math.max(1.15, lineHeight),
                letterSpacing: isAccent ? '-0.015em' : '-0.035em',
                color: isAccent ? theme.accent : theme.text,
              }}
            >
              {word}
            </span>
          </span>
        );
      })}
    </div>
  );
};
