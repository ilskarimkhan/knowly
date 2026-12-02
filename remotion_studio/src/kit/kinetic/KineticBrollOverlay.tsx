import React from 'react';
import {
  AbsoluteFill,
  Easing,
  OffthreadVideo,
  interpolate,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import { ensureReadableAccent } from '../color';

export interface KineticBrollOverlayProps {
  src: string;
  headline: string;
  accentWord?: string;
  subline?: string;
  layout?: 'giant_center' | 'split_bands' | 'video_in_text';
  scrimOpacity?: number;
  durationInFrames: number;
  accent: string;
  displayFont: string;
  bodyFont: string;
  accentFont?: string;
}

/** Bold centered/split-band kinetic typography composited over graded live .mp4 B-Roll (never tucked in corner). */
export const KineticBrollOverlay: React.FC<KineticBrollOverlayProps> = ({
  src,
  headline,
  accentWord,
  subline,
  layout = 'giant_center',
  scrimOpacity = 0.58,
  durationInFrames,
  accent,
  displayFont,
  bodyFont,
  accentFont,
}) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const isPortrait = height > width;
  const baseDim = isPortrait ? Math.round(width * 1.1) : width;

  const cleanSrc = String(src || '').replace(/\\/g, '/').replace(/^\/+/, '');
  const safeAccent = ensureReadableAccent(accent, '#050507', 5.2);

  const zoom = interpolate(frame, [0, Math.max(24, durationInFrames)], [1.0, 1.1], {
    easing: Easing.inOut(Easing.quad),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const enterProg = interpolate(frame, [0, 12], [0, 1], {
    easing: Easing.out(Easing.cubic),
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const textScale = interpolate(frame, [0, durationInFrames], [0.95, 1.04], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const words = String(headline || '').trim().split(/\s+/).filter(Boolean);
  const accClean = (accentWord || '').trim().toLowerCase().replace(/[.,!?:;«»"']/g, '');
  const fontSize = Math.max(54, Math.min(118, Math.round(baseDim * 0.056)));
  const effScrim = Math.max(0.35, Math.min(0.85, scrimOpacity));

  return (
    <AbsoluteFill style={{ backgroundColor: '#050507', overflow: 'hidden' }}>
      {cleanSrc ? (
        <AbsoluteFill style={{ transform: `scale(${zoom.toFixed(4)})` }}>
          <OffthreadVideo
            src={staticFile(cleanSrc)}
            muted
            style={{
              width: '100%',
              height: '100%',
              objectFit: 'cover',
              filter: 'contrast(1.08) saturate(0.92)',
            }}
          />
        </AbsoluteFill>
      ) : null}

      {/* Mandatory high-contrast readability scrim */}
      <AbsoluteFill
        style={{
          background:
            layout === 'split_bands'
              ? `linear-gradient(90deg, rgba(5,5,7,${Math.min(0.9, effScrim + 0.14).toFixed(2)}) 0%, rgba(5,5,7,${effScrim.toFixed(2)}) 50%, rgba(5,5,7,${Math.min(0.9, effScrim + 0.14).toFixed(2)}) 100%)`
              : `radial-gradient(circle at 50% 50%, rgba(5,5,7,${Math.max(0.38, effScrim - 0.12).toFixed(2)}) 0%, rgba(5,5,7,${Math.min(0.9, effScrim + 0.1).toFixed(2)}) 100%)`,
        }}
      />

      {layout === 'split_bands' ? (
        <AbsoluteFill
          style={{
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'space-between',
            padding: isPortrait ? '72px 52px' : '72px 96px',
            opacity: enterProg,
          }}
        >
          <div style={{ width: '100%', borderTop: `2px solid ${safeAccent}`, height: 12 }} />

          <div
            style={{
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
            }}
          >
            <div
              style={{
                transform: `scale(${textScale.toFixed(4)})`,
                fontFamily: displayFont,
                fontSize,
                fontWeight: 800,
                letterSpacing: '-0.035em',
                lineHeight: 1.12,
                textAlign: 'center',
                padding: '18px 0',
                textShadow: '0 8px 36px rgba(0,0,0,0.55)',
              }}
            >
              <div
                style={{
                  display: 'flex',
                  flexWrap: 'wrap',
                  justifyContent: 'center',
                  columnGap: '0.32em',
                  rowGap: '0.10em',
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
                        color: isAcc ? safeAccent : '#FFFFFF',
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
            </div>

            {subline ? (
              <div
                style={{
                  marginTop: 12,
                  fontFamily: bodyFont,
                  fontSize: 34,
                  fontWeight: 600,
                  color: 'rgba(250,250,250,0.92)',
                  textAlign: 'center',
                  maxWidth: 960,
                  textShadow: '0 4px 20px rgba(0,0,0,0.65)',
                }}
              >
                {subline}
              </div>
            ) : null}
          </div>

          <div style={{ width: '100%', borderBottom: `2px solid ${safeAccent}`, height: 12 }} />
        </AbsoluteFill>
      ) : (
        <AbsoluteFill
          style={{
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            padding: isPortrait ? '0 52px' : '0 110px',
            opacity: enterProg,
          }}
        >
          <div
            style={{
              transform: `scale(${textScale.toFixed(4)})`,
              fontFamily: displayFont,
              fontSize,
              fontWeight: 800,
              letterSpacing: '-0.035em',
              lineHeight: 1.12,
              textAlign: 'center',
              padding: '18px 0',
              textShadow: '0 10px 40px rgba(0,0,0,0.62)',
            }}
          >
            <div
              style={{
                display: 'flex',
                flexWrap: 'wrap',
                justifyContent: 'center',
                columnGap: '0.32em',
                rowGap: '0.10em',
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
                      color: isAcc ? safeAccent : '#FFFFFF',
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
          </div>

          {subline ? (
            <div
              style={{
                marginTop: 14,
                fontFamily: bodyFont,
                fontSize: 32,
                fontWeight: 500,
                color: 'rgba(250,250,250,0.90)',
                textAlign: 'center',
                maxWidth: 960,
                textShadow: '0 4px 20px rgba(0,0,0,0.65)',
              }}
            >
              {subline}
            </div>
          ) : null}
        </AbsoluteFill>
      )}
    </AbsoluteFill>
  );
};
