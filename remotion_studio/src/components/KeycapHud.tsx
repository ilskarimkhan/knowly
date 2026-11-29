import React from 'react';
import { interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';
import { VisualPresetTheme } from '../presets';

interface KeycapHudProps {
  shortcut: string;
  triggerFrame: number;
  theme: VisualPresetTheme;
  durationFrames?: number;
}

/** Raycast/Cursor-style frosted glass shortcut HUD (`⌘ K`, `⏎`) flashing for ~18 frames. */
export const KeycapHud: React.FC<KeycapHudProps> = ({
  shortcut,
  triggerFrame,
  theme,
  durationFrames = 20,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  if (!shortcut || frame < triggerFrame || frame > triggerFrame + durationFrames) {
    return null;
  }

  const localF = frame - triggerFrame;
  const pop = spring({
    frame: localF,
    fps,
    config: { damping: 14, stiffness: 260, mass: 0.55 },
  });
  const fadeOut = interpolate(localF, [durationFrames - 6, durationFrames], [1, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const scale = interpolate(pop, [0, 1], [0.82, 1.0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const keys = shortcut.trim().split(/\s+/).filter(Boolean);

  return (
    <div
      style={{
        position: 'absolute',
        right: 36,
        bottom: 28,
        display: 'flex',
        alignItems: 'center',
        gap: 8,
        padding: '10px 16px',
        borderRadius: 14,
        backgroundColor: 'rgba(15, 17, 23, 0.86)',
        border: `1px solid ${theme.accent}`,
        boxShadow: `0 14px 36px rgba(0,0,0,0.45), inset 0 1px 0 rgba(255,255,255,0.16)`,
        backdropFilter: 'blur(12px)',
        opacity: Math.min(pop, fadeOut),
        transform: `scale(${scale.toFixed(3)})`,
        zIndex: 45,
      }}
    >
      {keys.map((k, idx) => (
        <span
          key={idx}
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            justifyContent: 'center',
            minWidth: 32,
            height: 32,
            padding: '0 10px',
            borderRadius: 8,
            backgroundColor: 'rgba(255,255,255,0.1)',
            border: '1px solid rgba(255,255,255,0.2)',
            fontFamily: theme.monoFont,
            fontSize: 16,
            fontWeight: 700,
            color: '#FFFFFF',
          }}
        >
          {k}
        </span>
      ))}
    </div>
  );
};
