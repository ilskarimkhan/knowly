import React from 'react';
import { AbsoluteFill, Easing, interpolate, useCurrentFrame, useVideoConfig } from 'remotion';
import { ensureReadableAccent } from '../color';

export interface MaskedWipeInvertProps {
  phraseA: string;
  phraseB: string;
  wipeFrame: number;
  direction?: 'left' | 'right' | 'up';
  durationInFrames: number;
  bgA: string;
  inkA: string;
  bgB: string;
  inkB: string;
  accent: string;
  accentWordA?: string;
  accentWordB?: string;
  displayFont: string;
  accentFont?: string;
}

function renderWords(
  phrase: string,
  accentWord: string | undefined,
  ink: string,
  accent: string,
  bg: string,
  accentFont?: string
): React.ReactNode {
  const readableAccent = ensureReadableAccent(accent, bg, 5.0);
  const accClean = (accentWord || '').trim().toLowerCase().replace(/[.,!?:;«»"']/g, '');
  const words = String(phrase || '').trim().split(/\s+/).filter(Boolean);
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

/** 8-frame opaque clip-path curtain wipe that simultaneously erases Phrase A and flips background polarity. */
export const MaskedWipeInvert: React.FC<MaskedWipeInvertProps> = ({
  phraseA,
  phraseB,
  wipeFrame,
  direction = 'left',
  durationInFrames,
  bgA,
  inkA,
  bgB,
  inkB,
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

  const fontSize = Math.max(52, Math.min(100, Math.round(baseDim * 0.053)));
  const wipeDur = 8;
  const wipeProg = interpolate(frame, [wipeFrame, wipeFrame + wipeDur], [0, 1], {
    easing: Easing.inOut(Easing.cubic),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const aDrift = interpolate(frame, [0, wipeFrame + wipeDur], [0.97, 1.03], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const bDrift = interpolate(frame, [wipeFrame, durationInFrames], [0.97, 1.035], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const pct = (1 - wipeProg) * 100;
  const clipPath =
    wipeProg <= 0
      ? 'inset(0 100% 0 0)'
      : wipeProg >= 1
        ? 'inset(0 0 0 0)'
        : direction === 'right'
          ? `inset(0 0 0 ${pct.toFixed(1)}%)`
          : direction === 'up'
            ? `inset(${pct.toFixed(1)}% 0 0 0)`
            : `inset(0 ${pct.toFixed(1)}% 0 0)`;

  return (
    <AbsoluteFill style={{ overflow: 'hidden', backgroundColor: bgA }}>
      <AbsoluteFill
        style={{
          backgroundColor: bgA,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          padding: isPortrait ? '0 52px' : '0 110px',
        }}
      >
        <div
          style={{
            transform: `scale(${aDrift.toFixed(4)})`,
            fontFamily: displayFont,
            fontSize,
            fontWeight: 700,
            letterSpacing: '-0.03em',
            lineHeight: 1.15,
            textAlign: 'center',
            padding: '18px 0',
          }}
        >
          {renderWords(phraseA, accentWordA, inkA, accent, bgA, accentFont)}
        </div>
      </AbsoluteFill>

      {wipeProg > 0 ? (
        <AbsoluteFill
          style={{
            backgroundColor: bgB,
            clipPath,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            padding: isPortrait ? '0 52px' : '0 110px',
          }}
        >
          <div
            style={{
              transform: `scale(${bDrift.toFixed(4)})`,
              fontFamily: displayFont,
              fontSize,
              fontWeight: 800,
              letterSpacing: '-0.03em',
              lineHeight: 1.15,
              textAlign: 'center',
              padding: '18px 0',
            }}
          >
            {renderWords(phraseB, accentWordB, inkB, accent, bgB, accentFont)}
          </div>
        </AbsoluteFill>
      ) : null}
    </AbsoluteFill>
  );
};
