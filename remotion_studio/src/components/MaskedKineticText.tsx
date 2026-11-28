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
  maxWidth?: number | string;
}

export const MaskedKineticText: React.FC<MaskedKineticTextProps> = ({
  text,
  accentWord = '',
  theme,
  fontSize,
  lineHeight = 1.06,
  align = 'center',
  staggerFrames = 3,
  startFrame = 0,
  instantFirstFrame = false,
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
        gap: `0 ${Math.round(fontSize * 0.24)}px`,
        rowGap: Math.round(fontSize * 0.1),
        maxWidth,
        margin: align === 'center' ? '0 auto' : undefined,
      }}
    >
      {words.map((word, idx) => {
        const cleanWord = word.toLowerCase().replace(/[.,!?:;«»"'—]/g, '');
        const isAccent = Boolean(cleanAccent) && (cleanWord === cleanAccent || cleanWord.includes(cleanAccent));

        // Frame-0 pre-warmed offset ensures frame 0 has strong visual impact with zero blank wait
        const effectiveFrame = instantFirstFrame
          ? frame + 6 - idx * staggerFrames
          : frame - startFrame - idx * staggerFrames;

        const prog = spring({
          frame: Math.max(0, effectiveFrame),
          fps,
          config: { damping: 16, stiffness: 180, mass: 0.7 },
        });

        const yPct = interpolate(prog, [0, 1], [105, 0], {
          extrapolateLeft: 'clamp',
          extrapolateRight: 'clamp',
        });
        const opacity = interpolate(prog, [0, 0.25, 1], [instantFirstFrame && idx < 2 ? 0.85 : 0, 1, 1], {
          extrapolateLeft: 'clamp',
          extrapolateRight: 'clamp',
        });

        return (
          <span
            key={`${idx}-${word}`}
            style={{
              display: 'inline-block',
              overflow: 'hidden',
              verticalAlign: 'bottom',
              paddingBottom: Math.round(fontSize * 0.1),
              paddingRight: isAccent ? 6 : 0,
            }}
          >
            <span
              style={{
                display: 'inline-block',
                transform: `translateY(${yPct.toFixed(2)}%)`,
                opacity,
                fontFamily: isAccent ? theme.serifFont : theme.sansFont,
                fontStyle: isAccent ? 'italic' : 'normal',
                fontWeight: isAccent ? 600 : 700,
                fontSize: isAccent ? Math.round(fontSize * 1.07) : fontSize,
                lineHeight,
                letterSpacing: isAccent ? '-0.015em' : '-0.032em',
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
