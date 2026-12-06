import React from 'react';
import {
  AbsoluteFill,
  Audio,
  Sequence,
  interpolate,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import {
  TransitionPresentation,
  TransitionPresentationComponentProps,
  TransitionSeries,
  springTiming,
} from '@remotion/transitions';
import { slide } from '@remotion/transitions/slide';
import { wipe } from '@remotion/transitions/wipe';
import { FilmOverlay } from './components/FilmOverlay';
import { FontLoader } from './components/FontLoader';
import { DynamicLetterbox } from './components/DynamicLetterbox';
import { TransientFlashOverlay } from './components/TransientFlashOverlay';
import { resolveSurfaceTheme } from './presets';
import { TimelineScene, VideoTimelineSpec } from './schema';
import { BentoFeatureGridScene } from './scenes/BentoFeatureGridScene';
import { BrandLockupScene } from './scenes/BrandLockupScene';
import { BrollCutawayScene } from './scenes/BrollCutawayScene';
import { ContrastSplitScene } from './scenes/ContrastSplitScene';
import { FluidAuraScene } from './scenes/FluidAuraScene';
import { FramedCinemaScene } from './scenes/FramedCinemaScene';
import { KineticHookScene } from './scenes/KineticHookScene';
import { MaskedTypeScene } from './scenes/MaskedTypeScene';
import { MetricProofScene } from './scenes/MetricProofScene';
import { RapidBrollMontageScene } from './scenes/RapidBrollMontageScene';
import { RapidKineticBeatsScene } from './scenes/RapidKineticBeatsScene';
import { SplitEditorialScene } from './scenes/SplitEditorialScene';
import { StaccatoStutterScene } from './scenes/StaccatoStutterScene';
import { SubSecondMacroMontageScene } from './scenes/SubSecondMacroMontageScene';
import { SwissAsymmetricScene } from './scenes/SwissAsymmetricScene';
import { UiMorphStageScene } from './scenes/UiMorphStageScene';
import { WireframeSplitUiScene } from './scenes/WireframeSplitUiScene';
import { Continuous3DUiWorld } from './scenes/Continuous3DUiWorld';
import { AppleKineticTypeScene } from './scenes/AppleKineticTypeScene';
import { FullBleedMotionBrollScene } from './scenes/FullBleedMotionBrollScene';

const WhipPanComponent: React.FC<TransitionPresentationComponentProps<Record<string, never>>> = ({
  children,
  presentationDirection,
  presentationProgress,
}) => {
  const active = presentationProgress > 0.001 && presentationProgress < 0.999;
  if (!active) {
    return <AbsoluteFill style={{ overflow: 'hidden' }}>{children}</AbsoluteFill>;
  }
  const isEntering = presentationDirection === 'entering';
  const offsetPct = isEntering
    ? interpolate(presentationProgress, [0, 1], [100, 0])
    : interpolate(presentationProgress, [0, 1], [0, -100]);
  const motionBlur = Math.sin(presentationProgress * Math.PI) * 7.0;
  const skewX = (isEntering ? 1 : -1) * Math.sin(presentationProgress * Math.PI) * 3.0;
  const scaleX = 1 + Math.sin(presentationProgress * Math.PI) * 0.16;
  return (
    <AbsoluteFill
      style={{
        overflow: 'hidden',
        transform: `translateX(${offsetPct}%) skewX(${skewX.toFixed(2)}deg) scaleX(${scaleX.toFixed(4)})`,
        filter: motionBlur > 0.25 ? `blur(${motionBlur.toFixed(1)}px)` : undefined,
      }}
    >
      {children}
    </AbsoluteFill>
  );
};

const whipPanPresentation = (): TransitionPresentation<Record<string, never>> => ({
  component: WhipPanComponent,
  props: {},
});

/** Opaque 8-frame vertical shutter wipe with zero semi-transparent ghost text overlap. */
const VerticalShutterWipeComponent: React.FC<TransitionPresentationComponentProps<Record<string, never>>> = ({
  children,
  presentationDirection,
  presentationProgress,
}) => {
  const isEntering = presentationDirection === 'entering';
  if (!isEntering) {
    const push = interpolate(presentationProgress, [0, 1], [0, -6]);
    return (
      <AbsoluteFill style={{ overflow: 'hidden', transform: `translateY(${push.toFixed(2)}%)` }}>
        {children}
      </AbsoluteFill>
    );
  }
  const topPct = interpolate(presentationProgress, [0, 1], [100, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  return (
    <AbsoluteFill
      style={{
        overflow: 'hidden',
        transform: `translateY(${topPct.toFixed(2)}%)`,
      }}
    >
      {children}
    </AbsoluteFill>
  );
};

const verticalShutterWipePresentation = (): TransitionPresentation<Record<string, never>> => ({
  component: VerticalShutterWipeComponent,
  props: {},
});

const renderScene = (scene: TimelineScene, spec: VideoTimelineSpec) => {
  const theme = resolveSurfaceTheme(spec.visualPreset, scene.surfaceMode || 'dark', spec);
  const props = { scene, theme, musicFile: spec.musicFile };

  switch (scene.type) {
    case 'KineticHookScene':
      return <KineticHookScene {...props} />;
    case 'BrollCutawayScene':
      return <BrollCutawayScene {...props} />;
    case 'SplitEditorialScene':
      return <SplitEditorialScene {...props} />;
    case 'FramedCinemaScene':
      return <FramedCinemaScene {...props} />;
    case 'SwissAsymmetricScene':
      return <SwissAsymmetricScene {...props} />;
    case 'RapidBrollMontageScene':
      return <RapidBrollMontageScene {...props} />;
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
    case 'Continuous3DUiWorld':
      return <Continuous3DUiWorld {...props} />;
    case 'AppleKineticTypeScene':
      return <AppleKineticTypeScene {...props} />;
    case 'FullBleedMotionBrollScene':
      return <FullBleedMotionBrollScene {...props} />;
    case 'staccato_stutter':
      return <StaccatoStutterScene {...props} />;
    case 'subsecond_macro_montage':
      return <SubSecondMacroMontageScene {...props} />;
    case 'wireframe_split_ui':
      return <WireframeSplitUiScene {...props} />;
    default:
      return <KineticHookScene {...props} />;
  }
};

export const ProductLaunchVideo: React.FC<VideoTimelineSpec> = (spec) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const baseTheme = resolveSurfaceTheme(spec.visualPreset, 'dark', spec);
  let activeMode: string = spec.scenes[0]?.surfaceMode || 'dark';
  let activeSceneType: string = spec.scenes[0]?.type || 'KineticHookScene';
  let activeSceneLocalFrame = frame;
  let modeCur = 0;
  for (let i = 0; i < spec.scenes.length; i++) {
    const sc = spec.scenes[i];
    const isCut =
      sc.transitionType === 'cut' ||
      sc.transitionType === 'hard_cut' ||
      sc.transitionType === 'zoom_cut' ||
      i === spec.scenes.length - 1;
    const step = sc.durationInFrames - (isCut ? 0 : sc.transitionDurationInFrames || 0);
    if (frame < modeCur + step || i === spec.scenes.length - 1) {
      activeMode = sc.surfaceMode || 'dark';
      activeSceneType = sc.type || 'KineticHookScene';
      activeSceneLocalFrame = Math.max(0, frame - modeCur);
      break;
    }
    modeCur += step;
  }

  const effectiveGaps = [...(spec.breathGaps || [])];
  for (const bgFrame of spec.breathGapFrames || []) {
    if (!effectiveGaps.some((g) => Math.abs(g.startFrame - bgFrame) <= 6)) {
      effectiveGaps.push({
        startFrame: bgFrame,
        endFrame: bgFrame + 9,
        duckDb: -28,
        fadeFrames: 3,
      });
    }
  }

  return (
    <AbsoluteFill style={{ backgroundColor: baseTheme.bg }}>
      <FontLoader fontFaces={spec.fontFaces || []} />

      {spec.musicFile ? (
        <Audio
          src={staticFile(spec.musicFile)}
          volume={(f) => {
            const fadeIn = interpolate(f, [0, 12], [0.25, 1], {
              extrapolateLeft: 'clamp',
              extrapolateRight: 'clamp',
            });
            const fadeOut = interpolate(
              f,
              [Math.max(0, durationInFrames - 36), Math.max(1, durationInFrames - 1)],
              [1, 0.08],
              { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' }
            );
            let breathMult = 1.0;
            for (const gap of effectiveGaps) {
              const fade = Math.max(1, gap.fadeFrames || 4);
              const duckGain = Math.pow(10, (gap.duckDb ?? -28) / 20);
              const enterF = Math.max(0, gap.startFrame - fade);
              const exitF = gap.endFrame + fade;
              if (f >= enterF && f <= exitF) {
                const mult =
                  f < gap.startFrame
                    ? interpolate(f, [enterF, gap.startFrame], [1, duckGain], {
                        extrapolateLeft: 'clamp',
                        extrapolateRight: 'clamp',
                      })
                    : f <= gap.endFrame
                      ? duckGain
                      : interpolate(f, [gap.endFrame, exitF], [duckGain, 1], {
                          extrapolateLeft: 'clamp',
                          extrapolateRight: 'clamp',
                        });
                breathMult = Math.min(breathMult, mult);
              }
            }
            return spec.musicVolume * fadeIn * fadeOut * breathMult;
          }}
        />
      ) : null}

      {spec.voiceoverFile ? (
        <Sequence from={6}>
          <Audio src={staticFile(spec.voiceoverFile)} volume={0.95} />
        </Sequence>
      ) : null}

      {spec.sfxEvents.map((ev) => (
        <Sequence key={ev.id} from={ev.startFrame}>
          <Audio src={staticFile(ev.file)} volume={ev.volume} />
        </Sequence>
      ))}

      <TransitionSeries>
        {spec.scenes.map((scene, idx) => {
          const isLast = idx === spec.scenes.length - 1;
          const isCut =
            scene.transitionType === 'cut' ||
            scene.transitionType === 'hard_cut' ||
            scene.transitionType === 'zoom_cut';
          const transDur = isLast || isCut ? 0 : Math.max(0, scene.transitionDurationInFrames || 8);

          const transitionPresentation =
            scene.transitionType === 'whip_pan'
              ? whipPanPresentation()
              : scene.transitionType === 'shutter_wipe'
                ? verticalShutterWipePresentation()
                : scene.transitionType === 'wipe'
                  ? wipe({ direction: 'from-right' })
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
                    config: { damping: 22, stiffness: 250 },
                    durationInFrames: transDur,
                  })}
                />
              ) : null}
            </React.Fragment>
          );
        })}
      </TransitionSeries>

      <DynamicLetterbox
        mode={spec.letterboxMode || 'none'}
        activeSceneType={activeSceneType}
        sceneLocalFrame={activeSceneLocalFrame}
      />
      <TransientFlashOverlay flashFrames={spec.transientFlashFrames || []} />
      <FilmOverlay grainOpacity={spec.filmGrainOpacity ?? 0.032} isDark={activeMode !== 'light'} />
    </AbsoluteFill>
  );
};
