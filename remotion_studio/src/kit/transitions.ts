import React from 'react';
import { AbsoluteFill, Easing, interpolate, useCurrentFrame } from 'remotion';

export type CleanTransitionKind = 'hard_cut' | 'whip_cut' | 'clean_mask_wipe';

export interface SceneTransitionProps {
  kind: CleanTransitionKind;
  sceneDurationFrames: number;
  direction?: 'left' | 'right' | 'up' | 'down';
  children: React.ReactNode;
}

export const HARD_CUT_FRAMES = 0;
export const WHIP_CUT_FRAMES = 6;
export const CLEAN_MASK_WIPE_FRAMES = 8;

export function transitionOverlapFrames(kind: CleanTransitionKind): number {
  if (kind === 'whip_cut') return WHIP_CUT_FRAMES;
  if (kind === 'clean_mask_wipe') return CLEAN_MASK_WIPE_FRAMES;
  return HARD_CUT_FRAMES;
}

/** HardCutOnBeat: clean frame-exact cut with zero overlap or ghosting. */
export const HardCutOnBeat: React.FC<{ children?: React.ReactNode }> = ({ children }) => {
  return React.createElement(AbsoluteFill, null, children);
};

/** WhipCut: crisp 6-frame directional camera whip without semi-transparent double text. */
export const WhipCut: React.FC<{
  direction?: 'left' | 'right' | 'up' | 'down';
  children?: React.ReactNode;
}> = ({ direction = 'left', children }) => {
  const frame = useCurrentFrame();
  const prog = interpolate(frame, [0, WHIP_CUT_FRAMES], [0, 1], {
    easing: Easing.out(Easing.cubic),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const dist = (1 - prog) * 140;
  const tx = direction === 'left' ? dist : direction === 'right' ? -dist : 0;
  const ty = direction === 'up' ? dist : direction === 'down' ? -dist : 0;
  const blur = (1 - prog) * 6.5;

  return React.createElement(
    AbsoluteFill,
    {
      style: {
        transform: prog >= 0.999 ? 'none' : `translate3d(${tx.toFixed(1)}px, ${ty.toFixed(1)}px, 0)`,
        filter: blur > 0.25 ? `blur(${blur.toFixed(1)}px)` : undefined,
      },
    },
    children
  );
};

/** CleanMaskWipe: opaque 8-frame clip-path curtain reveal — zero alpha ghost text. */
export const CleanMaskWipe: React.FC<{
  direction?: 'left' | 'right' | 'up' | 'down';
  children?: React.ReactNode;
}> = ({ direction = 'up', children }) => {
  const frame = useCurrentFrame();
  const prog = interpolate(frame, [0, CLEAN_MASK_WIPE_FRAMES], [0, 1], {
    easing: Easing.inOut(Easing.cubic),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const pct = (1 - prog) * 100;
  const clipPath =
    prog >= 0.999
      ? undefined
      : direction === 'left'
        ? `inset(0 ${pct.toFixed(1)}% 0 0)`
        : direction === 'right'
          ? `inset(0 0 0 ${pct.toFixed(1)}%)`
          : direction === 'down'
            ? `inset(0 0 ${pct.toFixed(1)}% 0)`
            : `inset(${pct.toFixed(1)}% 0 0 0)`;

  return React.createElement(
    AbsoluteFill,
    { style: clipPath ? { clipPath } : undefined },
    children
  );
};

export const SceneTransitionWrapper: React.FC<SceneTransitionProps> = ({
  kind,
  direction = 'up',
  children,
}) => {
  if (kind === 'whip_cut') {
    return React.createElement(WhipCut, { direction }, children);
  }
  if (kind === 'clean_mask_wipe') {
    return React.createElement(CleanMaskWipe, { direction }, children);
  }
  return React.createElement(HardCutOnBeat, null, children);
};
