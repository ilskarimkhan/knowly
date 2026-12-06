import React from 'react';
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';
import { CameraRig } from '../components/CameraRig';
import { MaskedKineticText } from '../components/MaskedKineticText';
import { VisualPresetTheme } from '../presets';
import { TimelineScene } from '../schema';

interface SceneProps {
  scene: TimelineScene;
  theme: VisualPresetTheme;
  musicFile?: string;
}

const BentoIcon: React.FC<{ icon: string; color: string }> = ({ icon, color }) => {
  switch (icon) {
    case 'bolt':
      return (
        <svg width="26" height="26" viewBox="0 0 24 24" fill="none">
          <path d="M13 2L4 14H11L10 22L20 10H13L13 2Z" stroke={color} strokeWidth="1.9" strokeLinejoin="round" />
        </svg>
      );
    case 'chart':
      return (
        <svg width="26" height="26" viewBox="0 0 24 24" fill="none">
          <path d="M4 20V12M10 20V6M16 20V10M22 20H2" stroke={color} strokeWidth="1.9" strokeLinecap="round" />
        </svg>
      );
    case 'layers':
      return (
        <svg width="26" height="26" viewBox="0 0 24 24" fill="none">
          <path d="M12 3L21 8L12 13L3 8L12 3Z" stroke={color} strokeWidth="1.8" strokeLinejoin="round" />
          <path d="M3 13L12 18L21 13" stroke={color} strokeWidth="1.8" strokeLinejoin="round" />
        </svg>
      );
    case 'check':
      return (
        <svg width="26" height="26" viewBox="0 0 24 24" fill="none">
          <path d="M5 12.5L9.5 17L19 7" stroke={color} strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      );
    default:
      return (
        <svg width="26" height="26" viewBox="0 0 24 24" fill="none">
          <circle cx="12" cy="12" r="7" stroke={color} strokeWidth="1.8" />
          <circle cx="12" cy="12" r="2.5" fill={color} />
        </svg>
      );
  }
};

export const BentoFeatureGridScene: React.FC<SceneProps> = ({ scene, theme }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isVertical = height > width;
  const items = scene.bentoItems.slice(0, 4);

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      <CameraRig startScale={1.0} endScale={1.038} durationInFrames={scene.durationInFrames}>
        <AbsoluteFill
          style={{
            padding: `${isVertical ? 120 : 80}px ${isVertical ? 76 : 130}px`,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
          }}
        >
          <div style={{ marginBottom: isVertical ? 42 : 44 }}>
            {scene.eyebrow ? (
              <div
                style={{
                  fontFamily: theme.monoFont,
                  fontSize: 16,
                  letterSpacing: '0.2em',
                  color: theme.accent,
                  marginBottom: 14,
                }}
              >
                {scene.eyebrow}
              </div>
            ) : null}
            <MaskedKineticText
              text={scene.headline}
              accentWord={scene.accentWord}
              theme={theme}
              fontSize={isVertical ? 64 : 72}
              align="left"
              staggerFrames={3}
              startFrame={0}
              maxWidth={isVertical ? 880 : 1200}
            />
          </div>

          <div
            style={{
              display: 'grid',
              gridTemplateColumns: isVertical ? '1fr' : items.length === 4 ? '1fr 1fr' : '1.2fr 1fr 1fr',
              gap: 22,
            }}
          >
            {items.map((item, idx) => {
              const prog = spring({
                frame: Math.max(0, frame - (8 + idx * 8)),
                fps,
                config: { damping: 16, stiffness: 170, mass: 0.75 },
              });
              const y = interpolate(prog, [0, 1], [28, 0], {
                extrapolateLeft: 'clamp',
                extrapolateRight: 'clamp',
              });
              const isHero = idx === 0;
              return (
                <div
                  key={idx}
                  style={{
                    opacity: prog,
                    transform: `translateY(${y.toFixed(1)}px)`,
                    backgroundColor: isHero ? theme.surfaceElevated : theme.surface,
                    border: `1px solid ${isHero ? theme.accent : theme.hairline}`,
                    borderRadius: 22,
                    padding: isVertical ? 30 : 34,
                    display: 'flex',
                    flexDirection: 'column',
                    justifyContent: 'space-between',
                    minHeight: isVertical ? 220 : 320,
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <div
                      style={{
                        width: 52,
                        height: 52,
                        borderRadius: 14,
                        backgroundColor: theme.accentSoft,
                        border: `1px solid ${theme.hairline}`,
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                      }}
                    >
                      <BentoIcon icon={item.icon} color={theme.accent} />
                    </div>
                    {item.metricTag ? (
                      <div
                        style={{
                          fontFamily: theme.monoFont,
                          fontSize: 14,
                          color: theme.accent,
                          padding: '5px 11px',
                          borderRadius: 8,
                          border: `1px solid ${theme.hairline}`,
                        }}
                      >
                        {item.metricTag}
                      </div>
                    ) : null}
                  </div>

                  <div style={{ marginTop: 28 }}>
                    <div
                      style={{
                        fontFamily: theme.sansFont,
                        fontSize: isVertical ? 30 : 28,
                        fontWeight: 700,
                        lineHeight: 1.2,
                        color: theme.text,
                        marginBottom: 12,
                      }}
                    >
                      {item.title}
                    </div>
                    <div
                      style={{
                        fontFamily: theme.sansFont,
                        fontSize: isVertical ? 22 : 20,
                        lineHeight: 1.45,
                        color: theme.mutedText,
                      }}
                    >
                      {item.detail}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </AbsoluteFill>
      </CameraRig>
    </AbsoluteFill>
  );
};
