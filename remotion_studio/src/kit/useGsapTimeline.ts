import React, { useLayoutEffect, useRef } from 'react';
import gsap from 'gsap';
import { interpolate, useCurrentFrame, useVideoConfig } from 'remotion';

/**
 * Deterministic GSAP timeline hook for Remotion.
 * Builds a paused timeline once per dependency cycle and seeks `tl.time(frame / fps)`
 * synchronously in useLayoutEffect so `--concurrency=2` and `remotion still` are 100% deterministic.
 */
export function useGsapTimeline(
  build: (tl: gsap.core.Timeline, root: HTMLElement) => void,
  deps: React.DependencyList = []
): React.RefObject<HTMLDivElement | null> {
  const rootRef = useRef<HTMLDivElement | null>(null);
  const tlRef = useRef<gsap.core.Timeline | null>(null);
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const frameRef = useRef(frame);
  frameRef.current = frame;

  useLayoutEffect(() => {
    const el = rootRef.current;
    if (!el) return;
    let builtTl: gsap.core.Timeline | null = null;
    const ctx = gsap.context(() => {
      const tl = gsap.timeline({ paused: true, defaults: { overwrite: 'auto' } });
      build(tl, el);
      tl.time(Math.max(0, frameRef.current / Math.max(1, fps)));
      builtTl = tl;
    }, el);
    tlRef.current = builtTl;
    return () => {
      tlRef.current = null;
      ctx.revert();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fps, ...deps]);

  useLayoutEffect(() => {
    if (tlRef.current) {
      tlRef.current.time(Math.max(0, frame / Math.max(1, fps)));
    }
  }, [frame, fps]);

  return rootRef;
}

export function seekGsapTimeline(
  tl: gsap.core.Timeline | null | undefined,
  frame: number,
  fps: number
): void {
  if (tl) {
    tl.time(Math.max(0, frame / Math.max(1, fps)));
  }
}

/**
 * Returns a 0..1 rhythmic pulse envelope that peaks right on each musical beat frame
 * and decays smoothly over `decayFrames` (default 10 frames).
 */
export function beatProgress(
  frame: number,
  beatFrames: number[],
  decayFrames: number = 10
): number {
  if (!beatFrames || beatFrames.length === 0) {
    const cycle = frame % 15;
    return interpolate(cycle, [0, 3, 15], [0.5, 1, 0], {
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    });
  }
  let best = 0;
  for (let i = 0; i < beatFrames.length; i++) {
    const d = frame - beatFrames[i];
    if (d >= 0 && d <= decayFrames) {
      const p = 1 - d / Math.max(1, decayFrames);
      if (p > best) best = p;
    }
  }
  return best;
}
