import React from 'react';
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';
import { CameraRig } from '../components/CameraRig';
import { VisualPresetTheme } from '../presets';
import { TimelineScene } from '../schema';

interface SceneProps {
  scene: TimelineScene;
  theme: VisualPresetTheme;
  musicFile?: string;
}

export const MetricProofScene: React.FC<SceneProps> = ({ scene, theme }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isVertical = height > width;

  const prog = spring({
    frame: Math.max(0, frame - 4),
    fps,
    config: { damping: 19, stiffness: 90, mass: 1.0 },
  });
  const targetVal = scene.metricValue || 0;
  const currentVal = targetVal * prog;
  const formatted = Number.isInteger(targetVal) ? Math.round(currentVal).toString() : currentVal.toFixed(1);

  const subOp = interpolate(frame, [14, 30], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      <CameraRig startScale={1.0} endScale={1.045} durationInFrames={scene.durationInFrames}>
        <AbsoluteFill
          style={{
            padding: `${isVertical ? 140 : 90}px ${isVertical ? 80 : 160}px`,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
            alignItems: 'center',
            textAlign: 'center',
          }}
        >
          {scene.eyebrow ? (
            <div
              style={{
                fontFamily: theme.monoFont,
                fontSize: 18,
                letterSpacing: '0.22em',
                color: theme.accent,
                marginBottom: 24,
              }}
            >
              {scene.eyebrow}
            </div>
          ) : null}

          <div
            style={{
              fontFamily: theme.sansFont,
              fontSize: isVertical ? 170 : 210,
              fontWeight: 800,
              lineHeight: 0.96,
              letterSpacing: '-0.04em',
              fontVariantNumeric: 'tabular-nums',
              color: theme.text,
            }}
          >
            {formatted}
            <span style={{ color: theme.accent }}>{scene.metricSuffix}</span>
          </div>

          <div
            style={{
              opacity: subOp,
              marginTop: 28,
              fontFamily: theme.sansFont,
              fontSize: isVertical ? 36 : 38,
              fontWeight: 600,
              color: theme.text,
              maxWidth: 920,
            }}
          >
            {scene.metricLabel || scene.headline}
          </div>

          <div
            style={{
              opacity: subOp,
              marginTop: 22,
              padding: '7px 16px',
              borderRadius: 999,
              border: `1px solid ${theme.hairline}`,
              backgroundColor: theme.surface,
              fontFamily: theme.monoFont,
              fontSize: 15,
              color: theme.mutedText,
            }}
          >
            {scene.metricIsDemo ? `Пример расчёта${scene.metricSource ? ` • ${scene.metricSource}` : ''}` : scene.metricSource || 'Проверено пользователем'}
          </div>
        </AbsoluteFill>
      </CameraRig>
    </AbsoluteFill>
  );
};
