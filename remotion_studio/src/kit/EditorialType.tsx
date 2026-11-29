import React from 'react';
import { Easing, interpolate, useCurrentFrame, useVideoConfig } from 'remotion';
import { ensureReadableAccent } from './color';

export type EditorialVariant = 'display' | 'headline' | 'subline' | 'kicker' | 'stat';
export type EditorialAnimation = 'mask_rise' | 'focus_blur' | 'word_spotlight' | 'opposing_split';

export interface EditorialTypeProps {
  text: string;
  variant?: EditorialVariant;
  color?: string;
  bgColor?: string;
  accentWord?: string;
  accentColor?: string;
  fontFamily?: string;
  accentFontFamily?: string;
  align?: 'left' | 'center' | 'right';
  maxWidthPx?: number;
  animation?: EditorialAnimation;
  delayFrames?: number;
  durationFrames?: number;
  weight?: 300 | 400 | 600 | 700 | 800;
  style?: React.CSSProperties;
}

const VARIANT_BASE_PX: Record<EditorialVariant, number> = {
  display: 108,
  headline: 78,
  stat: 112,
  subline: 34,
  kicker: 28,
};

function computeFittedFontSize(
  text: string,
  variant: EditorialVariant,
  maxWidthPx: number,
  isVertical: boolean
): number {
  const base = VARIANT_BASE_PX[variant] * (isVertical && variant === 'display' ? 0.78 : 1);
  if (variant === 'subline' || variant === 'kicker') {
    const cleanLen = Math.max(1, text.trim().length);
    const maxByLen = cleanLen > 72 ? base * 0.86 : base;
    return Math.max(28, Math.round(maxByLen));
  }

  const words = text.trim().split(/\s+/).filter(Boolean);
  const longestWord = words.reduce((m, w) => Math.max(m, w.length), 1);
  const totalChars = Math.max(1, text.trim().length);

  // Average glyph advance ~0.58em for Cyrillic display faces
  const widthCap = (maxWidthPx * 0.92) / (Math.max(4, longestWord) * 0.62);
  const multiLineTarget = totalChars > 26 ? (maxWidthPx * 2.15) / (totalChars * 0.58) : base;

  return Math.max(38, Math.min(base, Math.round(Math.min(widthCap, multiLineTarget))));
}

export const EditorialType: React.FC<EditorialTypeProps> = ({
  text,
  variant = 'headline',
  color = '#FAFAFA',
  bgColor,
  accentWord = '',
  accentColor = '#3B82F6',
  fontFamily,
  accentFontFamily,
  align = 'left',
  maxWidthPx = 1280,
  animation = 'mask_rise',
  delayFrames = 0,
  durationFrames = 22,
  weight,
  style,
}) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const isVertical = height > width;
  const safeMaxWidth = Math.min(maxWidthPx, width - (isVertical ? 96 : 160));
  const fontSize = computeFittedFontSize(text, variant, safeMaxWidth, isVertical);
  const resolvedWeight = weight ?? (variant === 'subline' ? 400 : variant === 'kicker' ? 600 : 700);
  const words = String(text || '').trim().split(/\s+/).filter(Boolean);
  const accentClean = accentWord.trim().toLowerCase().replace(/[.,!?:;«»"']/g, '');
  const resolvedAccentColor = bgColor ? ensureReadableAccent(accentColor, bgColor, 5.0) : accentColor;

  const tracking =
    variant === 'display' || variant === 'stat'
      ? '-0.03em'
      : variant === 'headline'
        ? '-0.02em'
        : variant === 'kicker'
          ? '0.06em'
          : '-0.01em';

  return (
    <div
      style={{
        maxWidth: safeMaxWidth,
        width: '100%',
        textAlign: align,
        fontFamily: fontFamily || 'Inter, sans-serif',
        fontSize,
        fontWeight: resolvedWeight,
        lineHeight: 1.15,
        letterSpacing: tracking,
        color,
        padding: '18px 0',
        ...style,
      }}
    >
      <div
        style={{
          display: 'flex',
          flexWrap: 'wrap',
          justifyContent:
            align === 'center' ? 'center' : align === 'right' ? 'flex-end' : 'flex-start',
          columnGap: '0.32em',
          rowGap: '0.10em',
        }}
      >
        {words.map((word, idx) => {
          const wordNorm = word.toLowerCase().replace(/[.,!?:;«»"']/g, '');
          const isAccent = Boolean(accentClean) && (wordNorm === accentClean || wordNorm.includes(accentClean));
          const stagger = Math.min(idx * 2, 10);
          const localFrame = frame - delayFrames - stagger;
          const prog = interpolate(
            localFrame,
            [0, Math.max(8, durationFrames - 6)],
            [0, 1],
            {
              easing: Easing.out(Easing.cubic),
              extrapolateLeft: 'clamp',
              extrapolateRight: 'clamp',
            }
          );

          // Keep frame 0 visible on first hero word so thumbnails/entry frames are crisp
          const minOp = delayFrames === 0 && idx < 2 ? 0.35 : 0;
          const opacity = Math.max(minOp, prog);

          let transform = 'none';
          let filter: string | undefined;
          let clipPath: string | undefined;

          if (animation === 'mask_rise') {
            const ty = interpolate(prog, [0, 1], [34, 0]);
            transform = `translate3d(0, ${ty.toFixed(1)}px, 0)`;
            const bottomInset = interpolate(prog, [0, 1], [100, 0]);
            clipPath = `inset(-8% -4% ${bottomInset.toFixed(1)}% -4%)`;
          } else if (animation === 'focus_blur') {
            const blurPx = interpolate(prog, [0, 1], [12, 0]);
            const sc = interpolate(prog, [0, 1], [1.06, 1.0]);
            transform = `scale(${sc.toFixed(4)})`;
            filter = blurPx > 0.2 ? `blur(${blurPx.toFixed(1)}px)` : undefined;
          } else if (animation === 'opposing_split') {
            const dir = idx % 2 === 0 ? -1 : 1;
            const tx = interpolate(prog, [0, 1], [28 * dir, 0]);
            transform = `translate3d(${tx.toFixed(1)}px, 0, 0)`;
          } else if (animation === 'word_spotlight') {
            const ty = interpolate(prog, [0, 1], [18, 0]);
            transform = `translate3d(0, ${ty.toFixed(1)}px, 0)`;
          }

          return (
            <span
              key={`${idx}-${word}`}
              style={{
                display: 'inline-block',
                opacity:
                  animation === 'word_spotlight' && accentClean && !isAccent
                    ? Math.max(0.55, opacity * 0.78)
                    : opacity,
                transform,
                filter,
                clipPath,
                color: isAccent ? resolvedAccentColor : color,
                fontFamily: isAccent && accentFontFamily ? accentFontFamily : undefined,
                fontWeight: isAccent ? 700 : resolvedWeight === 700 && idx % 3 === 1 && !accentClean ? 300 : resolvedWeight,
                fontStyle: isAccent && accentFontFamily ? 'italic' : undefined,
                paddingLeft: isAccent && accentFontFamily ? '0.06em' : undefined,
                paddingRight: isAccent && accentFontFamily ? '0.08em' : undefined,
              }}
            >
              {word}
            </span>
          );
        })}
      </div>
    </div>
  );
};
