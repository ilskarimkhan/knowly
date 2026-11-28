import React from 'react';
import { AbsoluteFill, Audio, Sequence, interpolate, staticFile, useCurrentFrame, useVideoConfig } from 'remotion';
import { TransitionSeries, springTiming } from '@remotion/transitions';
import { fade } from '@remotion/transitions/fade';
import { slide } from '@remotion/transitions/slide';
import { wipe } from '@remotion/transitions/wipe';
import { FilmOverlay } from './components/FilmOverlay';
import { FontLoader } from './components/FontLoader';
import { resolveSurfaceTheme } from './presets';
import { TimelineScene, VideoTimelineSpec } from './schema';
import { BentoFeatureGridScene } from './scenes/BentoFeatureGridScene';
import { BrandLockupScene } from './scenes/BrandLockupScene';
import { BrollCutawayScene } from './scenes/BrollCutawayScene';
import { ContrastSplitScene } from './scenes/ContrastSplitScene';
import { FluidAuraScene } from './scenes/FluidAuraScene';
import { KineticHookScene } from './scenes/KineticHookScene';
import { MaskedTypeScene } from './scenes/MaskedTypeScene';
import { MetricProofScene } from './scenes/MetricProofScene';
import { RapidKineticBeatsScene } from './scenes/RapidKineticBeatsScene';
import { UiMorphStageScene } from './scenes/UiMorphStageScene';

const renderScene = (scene: TimelineScene, spec: VideoTimelineSpec) => {
  const theme = resolveSurfaceTheme(spec.visualPreset, scene.surfaceMode || 'dark', spec);
  const props = { scene, theme, musicFile: spec.musicFile };

  switch (scene.type) {
    case 'KineticHookScene':
      return <KineticHookScene {...props} />;
    case 'BrollCutawayScene':
      return <BrollCutawayScene {...props} />;
    case 'MaskedTypeScene':
      return <MaskedTypeScene {...props} />;
    case 'FluidAuraScene':
      return <FluidAuraScene {...props} />;
    case 'AbstractRevealScene':
      return <FluidAuraScene {...props} />;
    case 'UiMorphStageScene':
      return <UiMorphStageScene {...props} />;
    case 'RapidKineticBeatsScene':
      return <RapidKineticBeatsScene scene={scene} theme={theme} spec={spec} />;
    case 'BentoFeatureGridScene':
      return <BentoFeatureGridScene {...props} />;
    case 'MetricProofScene':
      return <MetricProofScene {...props} />;
    case 'ContrastSplitScene':
      return <ContrastSplitScene {...props} />;
    case 'BrandLockupScene':
      return <BrandLockupScene {...props} />;
    default:
      return <KineticHookScene {...props} />;
  }
};

export const ProductLaunchVideo: React.FC<VideoTimelineSpec> = (spec) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const baseTheme = resolveSurfaceTheme(spec.visualPreset, 'dark', spec);
  let activeMode: string = spec.scenes[0]?.surfaceMode || 'dark';
  let modeCur = 0;
  for (let i = 0; i < spec.scenes.length; i++) {
    const sc = spec.scenes[i];
    const isCut = sc.transitionType === 'cut' || sc.transitionType === 'zoom_cut' || i === spec.scenes.length - 1;
    const step = sc.durationInFrames - (isCut ? 0 : sc.transitionDurationInFrames || 0);
    if (frame < modeCur + step || i === spec.scenes.length - 1) {
      activeMode = sc.surfaceMode || 'dark';
      break;
    }
    modeCur += step;
  }

  return (
    <AbsoluteFill style={{ backgroundColor: baseTheme.bg }}>
      <FontLoader fontFaces={spec.fontFaces || []} />

      {/* Main Background Music with smooth fade-in and tail fade-out */}
      {spec.musicFile ? (
        <Audio
          src={staticFile(spec.musicFile)}
          volume={(f) => {
            const fadeIn = interpolate(f, [0, 12], [0.25, 1], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' });
            const fadeOut = interpolate(
              f,
              [Math.max(0, durationInFrames - 36), Math.max(1, durationInFrames - 1)],
              [1, 0.08],
              { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' }
            );
            return spec.musicVolume * fadeIn * fadeOut;
          }}
        />
      ) : null}

      {/* Optional edge-tts Voiceover */}
      {spec.voiceoverFile ? (
        <Sequence from={6}>
          <Audio src={staticFile(spec.voiceoverFile)} volume={0.95} />
        </Sequence>
      ) : null}

      {/* Frame-accurate Peak-Aligned SFX Layers */}
      {spec.sfxEvents.map((ev) => (
        <Sequence key={ev.id} from={ev.startFrame}>
          <Audio src={staticFile(ev.file)} volume={ev.volume} />
        </Sequence>
      ))}

      {/* Crisp Beat Cuts (0ms ghost-free) and Opaque Wipes */}
      <TransitionSeries>
        {spec.scenes.map((scene, idx) => {
          const isLast = idx === spec.scenes.length - 1;
          const isCut = scene.transitionType === 'cut' || scene.transitionType === 'zoom_cut';
          const transDur = isLast || isCut ? 0 : Math.max(0, scene.transitionDurationInFrames || 10);

          const transitionPresentation =
            scene.transitionType === 'wipe'
              ? wipe({ direction: 'from-right' })
              : scene.transitionType === 'fade'
                ? fade()
                : slide({ direction: 'from-right' });

          return (
            <React.Fragment key={scene.id}>
              <TransitionSeries.Sequence durationInFrames={scene.durationInFrames}>
                {renderScene(scene, spec)}
              </TransitionSeries.Sequence>
              {!isLast && transDur > 0 ? (
                <TransitionSeries.Transition
                  presentation={transitionPresentation as never}
                  timing={springTiming({
                    config: { damping: 22, stiffness: 200 },
                    durationInFrames: transDur,
                  })}
                />
              ) : null}
            </React.Fragment>
          );
        })}
      </TransitionSeries>

      {/* Global Subtle Film Grain & Context-Aware Vignette */}
      <FilmOverlay grainOpacity={spec.filmGrainOpacity ?? 0.032} isDark={activeMode !== 'light'} />
    </AbsoluteFill>
  );
};
