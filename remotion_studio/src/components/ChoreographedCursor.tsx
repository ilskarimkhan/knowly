import React from 'react';
import { interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';

interface ChoreographedCursorProps {
  startFrame: number;
  arriveFrame: number;
  clickFrame: number;
  fadeOutFrame?: number;
  startX: number;
  startY: number;
  endX: number;
  endY: number;
  accentColor: string;
}

function cubicBezier(p0: number, p1: number, p2: number, p3: number, t: number): number {
  const u = 1 - t;
  return u * u * u * p0 + 3 * u * u * t * p1 + 3 * u * t * t * p2 + t * t * t * p3;
}

/** Smooth human-like Bezier cursor with slight overshoot + expanding click ripple ring. */
export const ChoreographedCursor: React.FC<ChoreographedCursorProps> = ({
  startFrame,
  arriveFrame,
  clickFrame,
  fadeOutFrame,
  startX,
  startY,
  endX,
  endY,
  accentColor,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const endVis = fadeOutFrame ?? clickFrame + 16;
  if (frame < startFrame || frame > endVis) {
    return null;
  }

  const moveT = interpolate(frame, [startFrame, Math.max(startFrame + 2, arriveFrame)], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  // Smooth easeOutBack for subtle organic overshoot past target before settling
  const backS = 1.15;
  const u = moveT - 1;
  const eased = 1 + (backS + 1) * u * u * u + backS * u * u;

  const curX = cubicBezier(startX, startX - 140, endX + 36, endX, Math.min(1.06, Math.max(0, eased)));
  const curY = cubicBezier(startY, startY - 95, endY + 90, endY, Math.min(1.06, Math.max(0, eased)));

  const pressScale =
    frame >= clickFrame && frame <= clickFrame + 4
      ? interpolate(frame, [clickFrame, clickFrame + 2, clickFrame + 4], [1.0, 0.86, 1.0], {
          extrapolateLeft: 'clamp',
          extrapolateRight: 'clamp',
        })
      : 1.0;

  const rippleProg =
    frame >= clickFrame
      ? spring({
          frame: frame - clickFrame,
          fps,
          config: { damping: 14, stiffness: 220, mass: 0.45 },
        })
      : 0;
  const rippleR = interpolate(rippleProg, [0, 1], [6, 44], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const rippleOp =
    frame >= clickFrame && frame <= clickFrame + 14
      ? interpolate(frame, [clickFrame, clickFrame + 14], [0.9, 0], {
          extrapolateLeft: 'clamp',
          extrapolateRight: 'clamp',
        })
      : 0;

  const fadeIn = interpolate(frame, [startFrame, startFrame + 5], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const fadeOut = interpolate(frame, [endVis - 8, endVis], [1, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  return (
    <div
      style={{
        position: 'absolute',
        left: curX,
        top: curY,
        pointerEvents: 'none',
        opacity: Math.min(fadeIn, fadeOut),
        zIndex: 40,
      }}
    >
      {rippleOp > 0.01 ? (
        <div
          style={{
            position: 'absolute',
            left: -rippleR,
            top: -rippleR,
            width: rippleR * 2,
            height: rippleR * 2,
            borderRadius: 999,
            border: `2px solid ${accentColor}`,
            boxShadow: `0 0 18px ${accentColor}`,
            opacity: rippleOp,
          }}
        />
      ) : null}
      <div style={{ transform: `scale(${pressScale.toFixed(3)})`, transformOrigin: 'top left' }}>
        <svg width="28" height="28" viewBox="0 0 24 24" fill="none">
          <path
            d="M4 3L19.5 11.2L12.4 13.5L9.8 20.5L4 3Z"
            fill="#FFFFFF"
            stroke="#050507"
            strokeWidth="1.6"
            strokeLinejoin="round"
          />
        </svg>
      </div>
    </div>
  );
};
