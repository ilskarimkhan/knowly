import React from 'react';
import { AbsoluteFill, Audio, Sequence, staticFile } from 'remotion';
import { TransitionSeries, springTiming } from '@remotion/transitions';
import { fade } from '@remotion/transitions/fade';
import { slide } from '@remotion/transitions/slide';
import { wipe } from '@remotion/transitions/wipe';
import { getPresetTheme } from './presets';
import { TimelineScene, VideoTimelineSpec } from './schema';
import { AbstractRevealScene } from './scenes/AbstractRevealScene';
import { BentoFeatureGridScene } from './scenes/BentoFeatureGridScene';
import { BrandLockupScene } from './scenes/BrandLockupScene';
import { BrollCutawayScene } from './scenes/BrollCutawayScene';
import { ContrastSplitScene } from './scenes/ContrastSplitScene';
import { KineticHookScene } from './scenes/KineticHookScene';
import { MetricProofScene } from './scenes/MetricProofScene';
import { UiMorphStageScene } from './scenes/UiMorphStageScene';

const renderScene = (scene: TimelineScene, spec: VideoTimelineSpec) => {
  const theme = getPresetTheme(spec.visualPreset);
  const props = { scene, theme, musicFile: spec.musicFile };

  switch (scene.type) {
    case 'KineticHookScene':
      return <KineticHookScene {...props} />;
    case 'BrollCutawayScene':
      return <BrollCutawayScene {...props} />;
    case 'AbstractRevealScene':
      return <AbstractRevealScene {...props} />;
    case 'UiMorphStageScene':
      return <UiMorphStageScene {...props} />;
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
  const theme = getPresetTheme(spec.visualPreset);

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg }}>
      {/* Main Background Music */}
      {spec.musicFile ? (
        <Audio src={staticFile(spec.musicFile)} volume={spec.musicVolume} />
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

      {/* Beat-Synced Scene Transitions via TransitionSeries */}
      <TransitionSeries>
        {spec.scenes.map((scene, idx) => {
          const isLast = idx === spec.scenes.length - 1;
          const transDur = isLast ? 0 : Math.max(0, scene.transitionDurationInFrames || 12);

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
                    config: { damping: 20, stiffness: 160 },
                    durationInFrames: transDur,
                  })}
                />
              ) : null}
            </React.Fragment>
          );
        })}
      </TransitionSeries>
    </AbsoluteFill>
  );
};
