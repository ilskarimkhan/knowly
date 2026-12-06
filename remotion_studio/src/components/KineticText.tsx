import React from 'react';
import { interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';
import { VisualPresetTheme } from '../presets';
import { EmphasisStyle, TextAnimationType } from '../schema';

export interface KineticTextProps {
  text: string;
  accentWord?: string;
  theme: VisualPresetTheme;
  fontSize: number;
  lineHeight?: number;
  align?: 'left' | 'center';
  staggerFrames?: number;
  startFrame?: number;
  instantFirstFrame?: boolean;
  textAnimation?: TextAnimationType;
  emphasisStyle?: EmphasisStyle;
  maxWidth?: number | string;
}

export const KineticText: React.FC<KineticTextProps> = ({
  text,
  accentWord = '',
  theme,
  fontSize,
  lineHeight = 1.18,
  align = 'center',
  staggerFrames = 2,
  startFrame = 0,
  instantFirstFrame = false,
  textAnimation = 'masked_rise',
  emphasisStyle = 'weight_contrast',
  maxWidth = '100%',
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const words = text.split(/\s+/).filter(Boolean);
  const cleanAccent = accentWord.toLowerCase().replace(/[.,!?:;«»"'—]/g, '');
  const safeLineHeight = Math.max(1.18, lineHeight);

  // Tracking resolve applies smooth letter-spacing tightening + blur dissolve across block
  if (textAnimation === 'tracking_resolve') {
    const prog = spring({
      frame: Math.max(0, instantFirstFrame ? frame + 5 : frame - startFrame),
      fps,
      config: { damping: 18, stiffness: 165, mass: 0.7 },
    });
    const tracking = interpolate(prog, [0, 1], [0.16, -0.03], {
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    });
    const blurPx = interpolate(prog, [0, 1], [10, 0], {
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    });
    const op = interpolate(prog, [0, 0.3, 1], [instantFirstFrame ? 0.75 : 0.15, 1, 1], {
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    });
    return (
      <div
        style={{
          maxWidth,
          margin: align === 'center' ? '0 auto' : undefined,
          textAlign: align,
          padding: '16px 0',
          opacity: op,
          filter: blurPx > 0.2 ? `blur(${blurPx.toFixed(1)}px)` : undefined,
        }}
      >
        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            justifyContent: align === 'center' ? 'center' : 'flex-start',
            gap: `0 ${Math.round(fontSize * 0.24)}px`,
            rowGap: Math.round(fontSize * 0.12),
          }}
        >
          {words.map((word, idx) => {
            const cleanWord = word.toLowerCase().replace(/[.,!?:;«»"'—]/g, '');
            const isTarget = Boolean(cleanAccent) && (cleanWord === cleanAccent || cleanWord.includes(cleanAccent));
            const useItalic = emphasisStyle === 'editorial_italic' && isTarget;
            const useAccentColor =
              (emphasisStyle === 'accent_color' || emphasisStyle === 'editorial_italic') && isTarget;
            const weight =
              emphasisStyle === 'weight_contrast' ? (isTarget ? 800 : 300) : useItalic ? 600 : 700;
            return (
              <span
                key={`${idx}-${word}`}
                style={{
                  display: 'inline-block',
                  fontFamily: useItalic ? theme.serifFont : theme.displayFont,
                  fontStyle: useItalic ? 'italic' : 'normal',
                  fontWeight: weight,
                  fontSize: useItalic ? Math.round(fontSize * 1.07) : fontSize,
                  lineHeight: safeLineHeight,
                  letterSpacing: `${tracking.toFixed(3)}em`,
                  color: useAccentColor ? theme.accent : theme.text,
                }}
              >
                {word}
              </span>
            );
          })}
        </div>
      </div>
    );
  }

  // Opposing split or vertical stack: split words into 2 lines and oppose left/right or stack shift
  if (textAnimation === 'opposing_split' || textAnimation === 'vertical_stack') {
    const mid = Math.max(1, Math.ceil(words.length / 2));
    const line1 = words.slice(0, mid);
    const line2 = words.slice(mid);
    const lines = line2.length > 0 ? [line1, line2] : [line1];
    return (
      <div
        style={{
          maxWidth,
          margin: align === 'center' ? '0 auto' : undefined,
          display: 'flex',
          flexDirection: 'column',
          alignItems: align === 'center' ? 'center' : 'flex-start',
          gap: 6,
          padding: '16px 0',
        }}
      >
        {lines.map((lineWords, li) => {
          const prog = spring({
            frame: Math.max(0, (instantFirstFrame ? frame + 5 : frame - startFrame) - li * 5),
            fps,
            config: { damping: 17, stiffness: 185, mass: 0.65 },
          });
          const shiftX =
            textAnimation === 'opposing_split'
              ? interpolate(prog, [0, 1], [li % 2 === 0 ? -70 : 70, 0], {
                  extrapolateLeft: 'clamp',
                  extrapolateRight: 'clamp',
                })
              : 0;
          const shiftY =
            textAnimation === 'vertical_stack'
              ? interpolate(prog, [0, 1], [38 + li * 16, 0], {
                  extrapolateLeft: 'clamp',
                  extrapolateRight: 'clamp',
                })
              : 0;
          const op = interpolate(prog, [0, 0.35, 1], [instantFirstFrame && li === 0 ? 0.75 : 0, 1, 1], {
            extrapolateLeft: 'clamp',
            extrapolateRight: 'clamp',
          });
          return (
            <div
              key={li}
              style={{
                overflow: 'hidden',
                padding: '6px 4px',
              }}
            >
              <div
                style={{
                  display: 'flex',
                  flexWrap: 'wrap',
                  justifyContent: align === 'center' ? 'center' : 'flex-start',
                  gap: `0 ${Math.round(fontSize * 0.24)}px`,
                  transform: `translate(${shiftX.toFixed(1)}px, ${shiftY.toFixed(1)}px)`,
                  opacity: op,
                }}
              >
                {lineWords.map((word, wi) => {
                  const cleanWord = word.toLowerCase().replace(/[.,!?:;«»"'—]/g, '');
                  const isTarget =
                    Boolean(cleanAccent) && (cleanWord === cleanAccent || cleanWord.includes(cleanAccent));
                  const useItalic = emphasisStyle === 'editorial_italic' && isTarget;
                  const useAccentColor =
                    (emphasisStyle === 'accent_color' || emphasisStyle === 'editorial_italic') && isTarget;
                  const weight =
                    emphasisStyle === 'weight_contrast' ? (isTarget ? 800 : 300) : useItalic ? 600 : 700;
                  return (
                    <span
                      key={wi}
                      style={{
                        fontFamily: useItalic ? theme.serifFont : theme.displayFont,
                        fontStyle: useItalic ? 'italic' : 'normal',
                        fontWeight: weight,
                        fontSize: useItalic ? Math.round(fontSize * 1.07) : fontSize,
                        lineHeight: safeLineHeight,
                        letterSpacing: '-0.03em',
                        color: useAccentColor ? theme.accent : theme.text,
                      }}
                    >
                      {word}
                    </span>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
    );
  }

  // word_spotlight / beat_punch / masked_rise (with guaranteed safe padding: 16px 0 & lineHeight >= 1.18!)
  return (
    <div
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        justifyContent: align === 'center' ? 'center' : 'flex-start',
        gap: `0 ${Math.round(fontSize * 0.24)}px`,
        rowGap: Math.round(fontSize * 0.1),
        maxWidth,
        padding: '16px 0',
        margin: align === 'center' ? '0 auto' : undefined,
      }}
    >
      {words.map((word, idx) => {
        const cleanWord = word.toLowerCase().replace(/[.,!?:;«»"'—]/g, '');
        const isTarget =
          Boolean(cleanAccent) && (cleanWord === cleanAccent || cleanWord.includes(cleanAccent));
        const useItalic = emphasisStyle === 'editorial_italic' && isTarget;
        const useAccentColor =
          (emphasisStyle === 'accent_color' || emphasisStyle === 'editorial_italic') && isTarget;
        const weight =
          emphasisStyle === 'weight_contrast' ? (isTarget ? 800 : 300) : useItalic ? 600 : 700;

        if (textAnimation === 'word_spotlight') {
          const litProg = interpolate(
            frame,
            [startFrame + idx * 4, startFrame + idx * 4 + 8],
            [0.2, 1.0],
            { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' }
          );
          return (
            <span
              key={`${idx}-${word}`}
              style={{
                display: 'inline-block',
                opacity: litProg,
                fontFamily: useItalic ? theme.serifFont : theme.displayFont,
                fontStyle: useItalic ? 'italic' : 'normal',
                fontWeight: weight,
                fontSize: useItalic ? Math.round(fontSize * 1.07) : fontSize,
                lineHeight: safeLineHeight,
                letterSpacing: '-0.03em',
                color: useAccentColor ? theme.accent : theme.text,
              }}
            >
              {word}
            </span>
          );
        }

        if (textAnimation === 'beat_punch') {
          const punchProg = spring({
            frame: Math.max(0, frame - startFrame),
            fps,
            config: { damping: 14, stiffness: 260, mass: 0.5 },
          });
          const sc = interpolate(punchProg, [0, 1], [1.07, 1.0], {
            extrapolateLeft: 'clamp',
            extrapolateRight: 'clamp',
          });
          return (
            <span
              key={`${idx}-${word}`}
              style={{
                display: 'inline-block',
                transform: `scale(${sc.toFixed(4)})`,
                fontFamily: useItalic ? theme.serifFont : theme.displayFont,
                fontStyle: useItalic ? 'italic' : 'normal',
                fontWeight: weight,
                fontSize: useItalic ? Math.round(fontSize * 1.07) : fontSize,
                lineHeight: safeLineHeight,
                letterSpacing: '-0.03em',
                color: useAccentColor ? theme.accent : theme.text,
              }}
            >
              {word}
            </span>
          );
        }

        // masked_rise with safe vertical buffer (eliminates letter clipping!)
        const effectiveFrame = instantFirstFrame
          ? frame + 7 - idx * staggerFrames
          : frame - startFrame - idx * staggerFrames;

        const prog = spring({
          frame: Math.max(0, effectiveFrame),
          fps,
          config: { damping: 16, stiffness: 195, mass: 0.65 },
        });
        const yPct = interpolate(prog, [0, 1], [104, 0], {
          extrapolateLeft: 'clamp',
          extrapolateRight: 'clamp',
        });
        const opacity = interpolate(
          prog,
          [0, 0.25, 1],
          [instantFirstFrame && idx < 2 ? 0.88 : 0, 1, 1],
          { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' }
        );

        return (
          <span
            key={`${idx}-${word}`}
            style={{
              display: 'inline-block',
              overflow: 'hidden',
              verticalAlign: 'bottom',
              paddingTop: 16,
              paddingBottom: 16,
              paddingRight: useItalic ? 12 : 4,
            }}
          >
            <span
              style={{
                display: 'inline-block',
                transform: `translateY(${yPct.toFixed(2)}%)`,
                opacity,
                fontFamily: useItalic ? theme.serifFont : theme.displayFont,
                fontStyle: useItalic ? 'italic' : 'normal',
                fontWeight: weight,
                fontSize: useItalic ? Math.round(fontSize * 1.07) : fontSize,
                lineHeight: safeLineHeight,
                letterSpacing: '-0.03em',
                color: useAccentColor ? theme.accent : theme.text,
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
