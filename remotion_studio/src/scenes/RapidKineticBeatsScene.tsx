import React from 'react';
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';
import { CameraRig } from '../components/CameraRig';
import { VisualPresetTheme, resolveSurfaceTheme } from '../presets';
import { TimelineScene, VideoTimelineSpec } from '../schema';

interface SceneProps {
  scene: TimelineScene;
  theme: VisualPresetTheme;
  spec?: VideoTimelineSpec;
}

export const RapidKineticBeatsScene: React.FC<SceneProps> = ({ scene, theme, spec }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isVertical = height > width;

  const beats =
    scene.rapidBeats.length > 0
      ? scene.rapidBeats
      : [
          { text: scene.headline, accentWord: scene.accentWord, surfaceMode: 'accent' as const, durationInFrames: 36 },
        ];

  // Determine active rapid sub-beat by cumulative durationInFrames
  let cursor = 0;
  let activeIdx = beats.length - 1;
  let localFrame = frame;
  for (let i = 0; i < beats.length; i++) {
    const d = beats[i].durationInFrames || 36;
    if (frame < cursor + d || i === beats.length - 1) {
      activeIdx = i;
      localFrame = Math.max(0, frame - cursor);
      break;
    }
    cursor += d;
  }

  const activeBeat = beats[activeIdx];
  const beatTheme = resolveSurfaceTheme(theme.id, activeBeat.surfaceMode || 'accent', spec);

  const punch = spring({
    frame: localFrame,
    fps,
    config: { damping: 14, stiffness: 240, mass: 0.55 },
  });
  const punchScale = interpolate(punch, [0, 1], [1.08, 1.0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const idxBlur = interpolate(punch, [0, 1], [8, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const beatWords = activeBeat.text.split(/\s+/).filter(Boolean);
  const cleanAcc = (activeBeat.accentWord || '').toLowerCase().replace(/[.,!?:;«»"'—]/g, '');

  return (
    <AbsoluteFill style={{ backgroundColor: beatTheme.bg, overflow: 'hidden' }}>
      <CameraRig startScale={1.0} endScale={1.075} cameraBoost={scene.cameraBoost ?? 1.0} durationInFrames={scene.durationInFrames}>
        <AbsoluteFill
          style={{
            padding: `${isVertical ? 140 : 90}px ${isVertical ? 80 : 160}px`,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
            alignItems: 'center',
            textAlign: 'center',
            transform: `scale(${punchScale.toFixed(4)})`,
          }}
        >
          {/* Architectural Beat Index Numeral */}
          <div
            style={{
              fontFamily: beatTheme.monoFont,
              fontSize: isVertical ? 26 : 24,
              fontWeight: 600,
              letterSpacing: '0.2em',
              color: beatTheme.mutedText,
              marginBottom: 26,
              filter: idxBlur > 0.2 ? `blur(${idxBlur.toFixed(1)}px)` : undefined,
            }}
          >
            0{activeIdx + 1} / 0{beats.length}
          </div>

          {/* Sub-beat word reveal locked to localFrame */}
          <div
            style={{
              display: 'flex',
              flexWrap: 'wrap',
              justifyContent: 'center',
              gap: `0 ${isVertical ? 22 : 28}px`,
              rowGap: 10,
              maxWidth: isVertical ? 900 : 1440,
            }}
          >
            {beatWords.map((w, wi) => {
              const cleanW = w.toLowerCase().replace(/[.,!?:;«»"'—]/g, '');
              const isAcc = Boolean(cleanAcc) && (cleanW === cleanAcc || cleanW.includes(cleanAcc));
              const wp = spring({
                frame: Math.max(0, localFrame + 3 - wi * 2),
                fps,
                config: { damping: 15, stiffness: 220, mass: 0.6 },
              });
              const ty = interpolate(wp, [0, 1], [65, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' });
              const blur = interpolate(wp, [0, 1], [10, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' });
              const fSize = isVertical ? 88 : 112;
              return (
                <span key={`${activeIdx}-${wi}`} style={{ display: 'inline-block', overflow: 'hidden', paddingBottom: 12 }}>
                  <span
                    style={{
                      display: 'inline-block',
                      transform: `translateY(${ty.toFixed(1)}%)`,
                      filter: blur > 0.2 ? `blur(${blur.toFixed(1)}px)` : undefined,
                      fontFamily: isAcc ? beatTheme.serifFont : beatTheme.displayFont,
                      fontStyle: isAcc ? 'italic' : 'normal',
                      fontWeight: isAcc ? 600 : 800,
                      fontSize: isAcc ? Math.round(fSize * 1.07) : fSize,
                      lineHeight: 1.03,
                      letterSpacing: '-0.035em',
                      color: isAcc ? beatTheme.accent : beatTheme.text,
                    }}
                  >
                    {w}
                  </span>
                </span>
              );
            })}
          </div>
        </AbsoluteFill>
      </CameraRig>
    </AbsoluteFill>
  );
};
