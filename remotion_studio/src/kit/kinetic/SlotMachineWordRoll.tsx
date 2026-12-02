import React from 'react';
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';
import { ensureReadableAccent } from '../color';

export interface SlotMachineWordRollProps {
  anchorWord: string;
  rollWords: string[];
  beatOffsets: number[];
  durationInFrames: number;
  bg: string;
  ink: string;
  accent: string;
  displayFont: string;
  accentFont?: string;
}

/** OpenAI/Apple style stationary anchor word paired with beat-driven vertical slot-drum word roll. */
export const SlotMachineWordRoll: React.FC<SlotMachineWordRollProps> = ({
  anchorWord,
  rollWords,
  beatOffsets,
  durationInFrames,
  bg,
  ink,
  accent,
  displayFont,
  accentFont,
}) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isPortrait = height > width;
  const baseDim = isPortrait ? Math.round(width * 1.05) : width;

  const list = rollWords.length > 0 ? rollWords : ['быстрее', 'чище', 'точнее'];
  const cuts =
    beatOffsets.length >= list.length
      ? beatOffsets.slice(0, list.length)
      : list.map((_, i) => Math.floor((i * durationInFrames) / list.length));

  let activeIdx = 0;
  for (let i = 0; i < cuts.length; i++) {
    if (frame >= cuts[i]) activeIdx = i;
  }

  const prevIdx = Math.max(0, activeIdx - 1);
  const localFrame = Math.max(0, frame - cuts[activeIdx]);
  const spr = spring({
    frame: localFrame,
    fps,
    config: { damping: 14, stiffness: 260, mass: 0.55 },
  });

  const readableAccent = ensureReadableAccent(accent, bg, 5.0);
  const maxWordLen = Math.max(
    anchorWord.length,
    ...list.map((w) => w.length)
  );
  const fontSize = Math.max(
    54,
    Math.min(118, Math.round((baseDim * 0.84) / Math.max(8, (anchorWord.length + maxWordLen) * 0.38)))
  );
  const lineH = Math.round(fontSize * 1.24);

  const entryY = activeIdx === 0 ? 0 : interpolate(spr, [0, 1], [lineH * 1.05, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const exitY = interpolate(spr, [0, 1], [0, -lineH * 1.05], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const blurPx = activeIdx === 0 ? 0 : interpolate(localFrame, [0, 3, 8], [7, 4, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const subtlePush = interpolate(frame, [0, durationInFrames], [0.97, 1.03], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  return (
    <AbsoluteFill
      style={{
        backgroundColor: bg,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: isPortrait ? '0 48px' : '0 88px',
        overflow: 'hidden',
      }}
    >
      <div
        style={{
          display: 'flex',
          flexDirection: isPortrait ? 'column' : 'row',
          flexWrap: 'wrap',
          alignItems: 'center',
          justifyContent: 'center',
          columnGap: '0.32em',
          rowGap: isPortrait ? '0.18em' : '0.10em',
          transform: `scale(${subtlePush.toFixed(4)})`,
          fontFamily: displayFont,
          fontSize,
          fontWeight: 700,
          letterSpacing: '-0.03em',
          lineHeight: `${lineH}px`,
          color: ink,
        }}
      >
        <span style={{ display: 'inline-block' }}>{anchorWord}</span>

        <div
          style={{
            position: 'relative',
            height: lineH,
            minWidth: Math.round(maxWordLen * fontSize * 0.62),
            overflow: 'hidden',
            display: 'inline-flex',
            alignItems: 'center',
            justifyContent: isPortrait ? 'center' : 'flex-start',
            padding: '0 0.14em',
            borderBottom: `3px solid ${readableAccent}44`,
          }}
        >
          {activeIdx > 0 && localFrame < 12 ? (
            <span
              style={{
                position: 'absolute',
                left: '0.14em',
                color: readableAccent,
                fontFamily: accentFont || displayFont,
                fontStyle: accentFont ? 'italic' : 'normal',
                transform: `translate3d(0, ${exitY.toFixed(1)}px, 0)`,
                opacity: interpolate(spr, [0, 0.7], [1, 0], {
                  extrapolateLeft: 'clamp',
                  extrapolateRight: 'clamp',
                }),
                filter: blurPx > 0.2 ? `blur(${blurPx.toFixed(1)}px)` : undefined,
                whiteSpace: 'nowrap',
              }}
            >
              {list[prevIdx]}
            </span>
          ) : null}

          <span
            style={{
              color: readableAccent,
              fontFamily: accentFont || displayFont,
              fontStyle: accentFont ? 'italic' : 'normal',
              transform: `translate3d(0, ${entryY.toFixed(1)}px, 0)`,
              filter: blurPx > 0.2 ? `blur(${blurPx.toFixed(1)}px)` : undefined,
              whiteSpace: 'nowrap',
            }}
          >
            {list[activeIdx]}
          </span>
        </div>
      </div>
    </AbsoluteFill>
  );
};
