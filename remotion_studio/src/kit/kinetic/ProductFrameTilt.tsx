import React from 'react';
import {
  AbsoluteFill,
  Easing,
  Img,
  OffthreadVideo,
  interpolate,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import { ensureReadableAccent, isDarkColor } from '../color';

export interface ProductFrameTiltProps {
  mediaSrc?: string;
  mediaKind?: 'image' | 'video';
  headline: string;
  subline?: string;
  accentWord?: string;
  captionPill?: string;
  durationInFrames: number;
  bg: string;
  ink: string;
  accent: string;
  displayFont: string;
  bodyFont: string;
  accentFont?: string;
}

/** Perspective 3D browser/device frame for showcasing user UI screenshots, screen recordings, or live feature state. */
export const ProductFrameTilt: React.FC<ProductFrameTiltProps> = ({
  mediaSrc,
  mediaKind = 'image',
  headline,
  subline,
  accentWord,
  captionPill,
  durationInFrames,
  bg,
  ink,
  accent,
  displayFont,
  bodyFont,
  accentFont,
}) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const isPortrait = height > width;
  const baseDim = isPortrait ? Math.round(width * 1.1) : width;

  const dark = isDarkColor(bg);
  const readableAccent = ensureReadableAccent(accent, bg, 5.0);
  const cleanSrc = String(mediaSrc || '').replace(/\\/g, '/').replace(/^\/+/, '');

  const enter = interpolate(frame, [0, 14], [0, 1], {
    easing: Easing.out(Easing.cubic),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const rotY = interpolate(frame, [0, durationInFrames], [isPortrait ? -6 : -11, isPortrait ? 4 : -3], {
    easing: Easing.inOut(Easing.quad),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const rotX = interpolate(frame, [0, durationInFrames], [6, 1.5], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const frameScale = interpolate(frame, [0, 14, durationInFrames], [0.92, 1.0, 1.035], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const words = String(headline || '').trim().split(/\s+/).filter(Boolean);
  const accClean = (accentWord || '').trim().toLowerCase().replace(/[.,!?:;«»"']/g, '');
  const headlinePx = Math.max(46, Math.min(82, Math.round(baseDim * 0.044)));

  const cardSurface = dark ? 'rgba(255,255,255,0.06)' : 'rgba(15,23,42,0.05)';
  const cardBorder = dark ? 'rgba(255,255,255,0.16)' : 'rgba(15,23,42,0.14)';

  return (
    <AbsoluteFill
      style={{
        backgroundColor: bg,
        display: 'flex',
        flexDirection: isPortrait ? 'column' : 'row',
        alignItems: 'center',
        justifyContent: 'center',
        gap: isPortrait ? 44 : 64,
        padding: isPortrait ? '72px 52px' : '64px 96px',
        overflow: 'hidden',
      }}
    >
      <div
        style={{
          flex: isPortrait ? '0 0 auto' : '0 0 40%',
          opacity: enter,
          transform: `translate3d(0, ${((1 - enter) * 24).toFixed(1)}px, 0)`,
          display: 'flex',
          flexDirection: 'column',
          alignItems: isPortrait ? 'center' : 'flex-start',
          textAlign: isPortrait ? 'center' : 'left',
          gap: 18,
        }}
      >
        {captionPill ? (
          <div
            style={{
              display: 'inline-flex',
              padding: '8px 18px',
              borderRadius: 999,
              backgroundColor: `${readableAccent}22`,
              border: `1px solid ${readableAccent}55`,
              color: readableAccent,
              fontFamily: bodyFont,
              fontSize: 22,
              fontWeight: 700,
              letterSpacing: '0.02em',
            }}
          >
            {captionPill}
          </div>
        ) : null}

        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            justifyContent: isPortrait ? 'center' : 'flex-start',
            columnGap: '0.32em',
            rowGap: '0.10em',
            fontFamily: displayFont,
            fontSize: headlinePx,
            fontWeight: 800,
            letterSpacing: '-0.03em',
            lineHeight: 1.12,
          }}
        >
          {words.map((w, idx) => {
            const wNorm = w.toLowerCase().replace(/[.,!?:;«»"']/g, '');
            const isAcc = Boolean(accClean) && (wNorm === accClean || wNorm.includes(accClean));
            return (
              <span
                key={`${idx}-${w}`}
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

        {subline ? (
          <div
            style={{
              fontFamily: bodyFont,
              fontSize: isPortrait ? 28 : 30,
              fontWeight: 500,
              color: ink,
              opacity: 0.78,
              lineHeight: 1.35,
              maxWidth: isPortrait ? '96%' : 580,
            }}
          >
            {subline}
          </div>
        ) : null}
      </div>

      <div
        style={{
          flex: isPortrait ? '0 0 auto' : '1 1 56%',
          width: isPortrait ? '100%' : undefined,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          perspective: 1400,
        }}
      >
        <div
          style={{
            width: '100%',
            maxWidth: isPortrait ? 920 : 980,
            aspectRatio: '16 / 10',
            borderRadius: 24,
            overflow: 'hidden',
            backgroundColor: cardSurface,
            border: `1.5px solid ${cardBorder}`,
            boxShadow: dark
              ? `0 32px 84px rgba(0,0,0,0.65), 0 0 0 1px ${readableAccent}33`
              : `0 28px 72px rgba(15,23,42,0.16), 0 0 0 1px ${readableAccent}26`,
            transform: `scale(${frameScale.toFixed(4)}) rotateY(${rotY.toFixed(2)}deg) rotateX(${rotX.toFixed(2)}deg)`,
            display: 'flex',
            flexDirection: 'column',
          }}
        >
          <div
            style={{
              height: 36,
              padding: '0 16px',
              display: 'flex',
              alignItems: 'center',
              gap: 8,
              borderBottom: `1px solid ${cardBorder}`,
              backgroundColor: dark ? 'rgba(255,255,255,0.03)' : 'rgba(255,255,255,0.6)',
            }}
          >
            <span style={{ width: 10, height: 10, borderRadius: 999, backgroundColor: readableAccent }} />
            <span style={{ width: 10, height: 10, borderRadius: 999, backgroundColor: cardBorder }} />
            <span style={{ width: 10, height: 10, borderRadius: 999, backgroundColor: cardBorder }} />
          </div>

          <div style={{ position: 'relative', flex: 1, overflow: 'hidden' }}>
            {cleanSrc ? (
              mediaKind === 'video' ? (
                <OffthreadVideo
                  src={staticFile(cleanSrc)}
                  muted
                  style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                />
              ) : (
                <Img
                  src={staticFile(cleanSrc)}
                  style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                />
              )
            ) : (
              <div
                style={{
                  width: '100%',
                  height: '100%',
                  padding: 36,
                  display: 'flex',
                  flexDirection: 'column',
                  justifyContent: 'space-between',
                  backgroundImage: `radial-gradient(circle at 80% 20%, ${readableAccent}28 0%, transparent 60%)`,
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <div
                    style={{
                      width: '38%',
                      height: 18,
                      borderRadius: 999,
                      backgroundColor: readableAccent,
                      opacity: 0.85,
                    }}
                  />
                  <div
                    style={{
                      padding: '8px 16px',
                      borderRadius: 999,
                      backgroundColor: cardBorder,
                      fontFamily: bodyFont,
                      fontSize: 20,
                      fontWeight: 600,
                      color: ink,
                    }}
                  >
                    LIVE
                  </div>
                </div>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 20 }}>
                  {[0, 1, 2, 3].map((k) => (
                    <div
                      key={k}
                      style={{
                        height: 82,
                        borderRadius: 16,
                        backgroundColor: dark ? 'rgba(255,255,255,0.05)' : 'rgba(255,255,255,0.75)',
                        border: `1px solid ${cardBorder}`,
                        padding: 16,
                        display: 'flex',
                        flexDirection: 'column',
                        justifyContent: 'space-between',
                      }}
                    >
                      <div
                        style={{
                          width: `${48 + k * 10}%`,
                          height: 12,
                          borderRadius: 6,
                          backgroundColor: k === 0 ? readableAccent : ink,
                          opacity: k === 0 ? 0.9 : 0.35,
                        }}
                      />
                      <div
                        style={{
                          width: '72%',
                          height: 10,
                          borderRadius: 6,
                          backgroundColor: ink,
                          opacity: 0.18,
                        }}
                      />
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </AbsoluteFill>
  );
};
