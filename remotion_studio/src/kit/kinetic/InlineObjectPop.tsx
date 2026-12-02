import React from 'react';
import {
  AbsoluteFill,
  OffthreadVideo,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import { Coffee, Flame, Gauge, Layers, Sparkles, Terminal, Zap } from 'lucide-react';
import { ensureReadableAccent } from '../color';

export interface InlineObjectPopProps {
  leftText: string;
  rightText: string;
  popFrame: number;
  objectKind: 'icon' | 'badge' | 'broll';
  iconName?: string;
  badgeText?: string;
  brollSrc?: string;
  durationInFrames: number;
  bg: string;
  ink: string;
  accent: string;
  displayFont: string;
  bodyFont: string;
}

function resolveLucideIcon(name: string | undefined) {
  switch ((name || '').toLowerCase()) {
    case 'coffee':
      return Coffee;
    case 'flame':
      return Flame;
    case 'gauge':
      return Gauge;
    case 'layers':
      return Layers;
    case 'terminal':
      return Terminal;
    case 'zap':
      return Zap;
    default:
      return Sparkles;
  }
}

/** Lottielab "Burp" signature effect: phrase parts slide apart on the beat and an inline capsule pops between them. */
export const InlineObjectPop: React.FC<InlineObjectPopProps> = ({
  leftText,
  rightText,
  popFrame,
  objectKind,
  iconName,
  badgeText,
  brollSrc,
  durationInFrames,
  bg,
  ink,
  accent,
  displayFont,
  bodyFont,
}) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isPortrait = height > width;
  const baseDim = isPortrait ? Math.round(width * 1.1) : width;

  const readableAccent = ensureReadableAccent(accent, bg, 4.5);
  const pillTextInk = ensureReadableAccent('#FFFFFF', accent, 4.5);
  const enterOp = interpolate(frame, [0, 8], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const popProg = spring({
    frame: Math.max(0, frame - popFrame),
    fps,
    config: { damping: 12, stiffness: 240, mass: 0.65 },
  });

  const fontSize = Math.max(54, Math.min(108, Math.round(baseDim * 0.054)));
  const pillTargetHeight = Math.round(fontSize * 1.08);
  const pillTargetWidth =
    objectKind === 'broll'
      ? Math.round(fontSize * 2.55)
      : objectKind === 'badge'
        ? Math.round(fontSize * 2.4)
        : Math.round(fontSize * 1.18);
  const pillW = isPortrait ? pillTargetWidth : Math.max(0, popProg * pillTargetWidth);
  const pillH = isPortrait ? Math.max(0, popProg * pillTargetHeight) : pillTargetHeight;
  const pillScale = interpolate(popProg, [0, 0.8, 1], [0.2, 1.08, 1.0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const pillOp = interpolate(popProg, [0, 0.3], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const pushScale = interpolate(frame, [0, durationInFrames], [0.97, 1.03], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const IconComp = resolveLucideIcon(iconName);

  const cleanSrc = String(brollSrc || '').replace(/\\/g, '/').replace(/^\/+/, '');
  const useBrollPill = objectKind === 'broll' && Boolean(cleanSrc);

  return (
    <AbsoluteFill
      style={{
        backgroundColor: bg,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: isPortrait ? '0 48px' : '0 80px',
        overflow: 'hidden',
      }}
    >
      <div
        style={{
          opacity: enterOp,
          transform: `scale(${pushScale.toFixed(4)})`,
          display: 'flex',
          flexDirection: isPortrait ? 'column' : 'row',
          flexWrap: 'wrap',
          alignItems: 'center',
          justifyContent: 'center',
          columnGap: '0.32em',
          rowGap: isPortrait ? '0.34em' : '0.24em',
          fontFamily: displayFont,
          fontSize,
          fontWeight: 700,
          letterSpacing: '-0.03em',
          lineHeight: 1.15,
          color: ink,
          textAlign: 'center',
        }}
      >
        <span style={{ display: 'inline-block' }}>{leftText}</span>

        <div
          style={{
            width: pillW,
            height: pillH,
            overflow: 'hidden',
            display: 'inline-flex',
            alignItems: 'center',
            justifyContent: 'center',
            opacity: pillOp,
            transform: `scale(${pillScale.toFixed(4)})`,
            borderRadius: 999,
            backgroundColor: useBrollPill ? '#050507' : accent,
            border: `2px solid ${readableAccent}`,
            boxShadow: '0 14px 36px rgba(0, 0, 0, 0.28)',
            flexShrink: 0,
          }}
        >
          {useBrollPill ? (
            <OffthreadVideo
              src={staticFile(cleanSrc)}
              muted
              style={{
                width: '100%',
                height: '100%',
                objectFit: 'cover',
                filter: 'contrast(1.08) saturate(0.95)',
              }}
            />
          ) : objectKind === 'badge' ? (
            <span
              style={{
                fontFamily: bodyFont,
                fontSize: 30,
                fontWeight: 700,
                color: pillTextInk,
                letterSpacing: '-0.01em',
                whiteSpace: 'nowrap',
                padding: '0 22px',
              }}
            >
              {badgeText || 'PRO'}
            </span>
          ) : (
            <IconComp size={42} color={pillTextInk} strokeWidth={2.3} />
          )}
        </div>

        <span style={{ display: 'inline-block' }}>{rightText}</span>
      </div>
    </AbsoluteFill>
  );
};
