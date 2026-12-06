import React from 'react';
import { AbsoluteFill, Easing, interpolate, useCurrentFrame, useVideoConfig } from 'remotion';
import { ensureReadableAccent } from '../color';

export interface WordKickSwapProps {
  phraseA: string;
  phraseB: string;
  swapFrame: number;
  direction?: 'left' | 'up';
  durationInFrames: number;
  bg: string;
  ink: string;
  accent: string;
  accentWordA?: string;
  accentWordB?: string;
  displayFont: string;
  accentFont?: string;
}

function renderTokenizedPhrase(
  phrase: string,
  accentWord: string | undefined,
  ink: string,
  readableAccent: string,
  accentFont?: string
): React.ReactNode {
  const words = String(phrase || '').trim().split(/\s+/).filter(Boolean);
  const accClean = (accentWord || '').trim().toLowerCase().replace(/[.,!?:;«»"']/g, '');
  return (
    <div
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        justifyContent: 'center',
        columnGap: '0.32em',
        rowGap: '0.10em',
      }}
    >
      {words.map((w, i) => {
        const wNorm = w.toLowerCase().replace(/[.,!?:;«»"']/g, '');
        const isAcc = Boolean(accClean) && (wNorm === accClean || wNorm.includes(accClean));
        return (
          <span
            key={`${i}-${w}`}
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
  );
}

/** Lottielab/Apple physical collision: Phrase B flies in on the beat and kicks Phrase A out of frame. */
export const WordKickSwap: React.FC<WordKickSwapProps> = ({
  phraseA,
  phraseB,
  swapFrame,
  direction = 'left',
  durationInFrames,
  bg,
  ink,
  accent,
  accentWordA,
  accentWordB,
  displayFont,
  accentFont,
}) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const isPortrait = height > width;
  const baseDim = isPortrait ? Math.round(width * 1.12) : width;

  const readableAccent = ensureReadableAccent(accent, bg, 5.0);
  const fontSize = isPortrait
    ? Math.max(76, Math.min(104, Math.round(width * 0.088)))
    : Math.max(56, Math.min(112, Math.round(baseDim * 0.056)));

  const enterA = interpolate(frame, [0, 8], [0, 1], {
    easing: Easing.out(Easing.cubic),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const kickDur = 9;
  const swapProg = interpolate(frame, [swapFrame, swapFrame + kickDur], [0, 1], {
    easing: Easing.inOut(Easing.exp),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const travelX = width * 0.95;
  const travelY = height * 0.72;

  const ax = direction === 'left' ? -swapProg * travelX : 0;
  const ay = direction === 'up' ? -swapProg * travelY : (1 - enterA) * 28;
  const aScale = interpolate(swapProg, [0, 1], [1.0, 0.88], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const aBlur = swapProg > 0.05 && swapProg < 0.95 ? swapProg * 14 : 0;
  const aOp =
    enterA *
    interpolate(swapProg, [0, 0.75], [1, 0], {
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    });

  const bx = direction === 'left' ? (1 - swapProg) * travelX : 0;
  const by = direction === 'up' ? (1 - swapProg) * travelY : 0;
  const bScale = interpolate(frame, [swapFrame, swapFrame + kickDur, durationInFrames], [0.94, 1.0, 1.035], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const bBlur = swapProg > 0.05 && swapProg < 0.95 ? (1 - swapProg) * 14 : 0;
  const bOp = interpolate(swapProg, [0.05, 0.45], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const baseTextStyle: React.CSSProperties = {
    position: 'absolute',
    left: isPortrait ? 52 : 110,
    right: isPortrait ? 52 : 110,
    textAlign: 'center',
    fontFamily: displayFont,
    fontSize,
    fontWeight: 700,
    letterSpacing: '-0.03em',
    lineHeight: 1.15,
    padding: '18px 0',
  };

  return (
    <AbsoluteFill
      style={{
        backgroundColor: bg,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        overflow: 'hidden',
      }}
    >
      {aOp > 0.01 ? (
        <div
          style={{
            ...baseTextStyle,
            opacity: aOp,
            transform: `translate3d(${ax.toFixed(1)}px, ${ay.toFixed(1)}px, 0) scale(${aScale.toFixed(4)})`,
            filter: aBlur > 0.3 ? `blur(${aBlur.toFixed(1)}px)` : undefined,
          }}
        >
          {renderTokenizedPhrase(phraseA, accentWordA, ink, readableAccent, accentFont)}
        </div>
      ) : null}

      {bOp > 0.01 ? (
        <div
          style={{
            ...baseTextStyle,
            opacity: bOp,
            transform: `translate3d(${bx.toFixed(1)}px, ${by.toFixed(1)}px, 0) scale(${bScale.toFixed(4)})`,
            filter: bBlur > 0.3 ? `blur(${bBlur.toFixed(1)}px)` : undefined,
          }}
        >
          {renderTokenizedPhrase(phraseB, accentWordB, ink, readableAccent, accentFont)}
        </div>
      ) : null}
    </AbsoluteFill>
  );
};
