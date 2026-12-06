import React from 'react';
import { Composition } from 'remotion';
import { ProductLaunchVideo } from './ProductLaunchVideo';
import { VideoTimelineSpec, VideoTimelineSpecSchema } from './schema';

const DEFAULT_LANDSCAPE_PROPS: VideoTimelineSpec = {
  jobId: 'demo_preview',
  fps: 30,
  width: 1920,
  height: 1080,
  aspectRatio: '16:9',
  visualWorld: 'obsidian_cinema',
  storyArc: 'manifesto_fast',
  pacingProfile: 'balanced_keynote',
  referenceBlueprintId: '',
  playbookId: 'obsidian_cinema:manifesto_fast',
  visualPreset: 'apple_obsidian',
  letterboxMode: 'none',
  brollMode: 'motion_video_only',
  textAccentHex: '#60A5FA',
  productName: 'Human',
  language: 'ru',
  fontPairId: 'apple_precision',
  displayFontFamily: '',
  bodyFontFamily: '',
  accentFontFamily: '',
  monoFontFamily: '',
  fontFaces: [],
  filmGrainOpacity: 0.032,
  audioMode: 'music_and_sfx_only',
  musicFile: 'music/obsidian_minimal_tech.wav',
  musicVolume: 0.76,
  voiceoverFile: null,
  beatMap: { bpm: 120, beatFrames: [], dropFrame: 240 },
  scenes: [
    {
      id: 's1_hook',
      type: 'KineticHookScene',
      durationInFrames: 60,
      surfaceMode: 'light',
      layoutVariant: 'centered_minimal',
      textAnimation: 'tracking_resolve',
      emphasisStyle: 'weight_contrast',
      splitPosition: 'left',
      markerLabel: '',
      transitionType: 'hard_cut',
      transitionDurationInFrames: 0,
      cameraBoost: 1.0,
      eyebrow: '',
      headline: 'Human ускоряет каждый релиз',
      accentWord: 'релиз',
      subline: 'Чистый код и автотесты без рутины',
      mediaType: 'none',
      mediaFile: null,
      brollFile: null,
      brollQuery: null,
      noiseVariant: 'fluid_mesh',
      uiWorkspaceLabel: '',
      uiActionLabel: '',
      uiChartLabel: '',
      uiPrompt: '',
      uiOutputTitle: '',
      uiOutputMode: 'chart_metrics',
      uiOutputBullets: [],
      uiCodeLines: [],
      uiStatusBadge: '',
      uiChartValues: [],
      uiScreenshotFile: null,
      rapidBeats: [],
      bentoItems: [],
      montageClips: [],
      metricValue: 0,
      metricSuffix: '',
      metricLabel: '',
      metricSource: '',
      metricIsDemo: false,
      beforeLabel: 'Раньше',
      beforeLines: [],
      afterLabel: 'С Human',
      afterLines: [],
      logoFile: null,
      ctaText: '',
      ctaSubtext: '',
      focusPullTarget: 'none',
      shortcutHud: '',
      backdropStyle: 'solid',
      staccatoWords: [],
      macroHorizonMode: 'horizon',
      typingEndFrameOffset: 86,
      clickFrameOffset: 108,
    },
    {
      id: 's9_lockup',
      type: 'BrandLockupScene',
      durationInFrames: 90,
      surfaceMode: 'dark',
      layoutVariant: 'centered_minimal',
      textAnimation: 'masked_rise',
      emphasisStyle: 'clean_monochrome',
      splitPosition: 'left',
      markerLabel: '',
      transitionType: 'hard_cut',
      transitionDurationInFrames: 0,
      cameraBoost: 1.0,
      eyebrow: '',
      headline: 'Human',
      accentWord: '',
      subline: '',
      mediaType: 'none',
      mediaFile: null,
      brollFile: null,
      brollQuery: null,
      noiseVariant: 'fluid_mesh',
      uiWorkspaceLabel: '',
      uiActionLabel: '',
      uiChartLabel: '',
      uiPrompt: '',
      uiOutputTitle: '',
      uiOutputMode: 'chart_metrics',
      uiOutputBullets: [],
      uiCodeLines: [],
      uiStatusBadge: '',
      uiChartValues: [],
      uiScreenshotFile: null,
      rapidBeats: [],
      bentoItems: [],
      montageClips: [],
      metricValue: 0,
      metricSuffix: '',
      metricLabel: '',
      metricSource: '',
      metricIsDemo: false,
      beforeLabel: 'Раньше',
      beforeLines: [],
      afterLabel: 'С Human',
      afterLines: [],
      logoFile: null,
      ctaText: 'Попробовать сейчас',
      ctaSubtext: 'НАЧНИТЕ СЕГОДНЯ',
      focusPullTarget: 'none',
      shortcutHud: '',
      backdropStyle: 'solid',
      staccatoWords: [],
      macroHorizonMode: 'horizon',
      typingEndFrameOffset: 86,
      clickFrameOffset: 108,
    },
  ],
  sfxEvents: [],
  breathGaps: [],
  breathGapFrames: [],
  transientFlashFrames: [],
};

const DEFAULT_VERTICAL_PROPS: VideoTimelineSpec = {
  ...DEFAULT_LANDSCAPE_PROPS,
  width: 1080,
  height: 1920,
  aspectRatio: '9:16',
};

const DEFAULT_SQUARE_PROPS: VideoTimelineSpec = {
  ...DEFAULT_LANDSCAPE_PROPS,
  width: 1080,
  height: 1080,
  aspectRatio: '1:1',
};

const computeMetadata = ({ props }: { props: VideoTimelineSpec }) => {
  const totalScenes = props.scenes.reduce((acc, s) => acc + s.durationInFrames, 0);
  const totalOverlap = props.scenes.slice(0, -1).reduce((acc, s) => {
    const isCut = s.transitionType === 'cut' || s.transitionType === 'hard_cut' || s.transitionType === 'zoom_cut';
    return acc + (isCut ? 0 : s.transitionDurationInFrames || 0);
  }, 0);
  const fallbackW = props.aspectRatio === '9:16' || props.aspectRatio === '1:1' ? 1080 : 1920;
  const fallbackH = props.aspectRatio === '9:16' ? 1920 : props.aspectRatio === '1:1' ? 1080 : 1080;
  return {
    durationInFrames: Math.max(30, totalScenes - totalOverlap),
    fps: props.fps || 30,
    width: props.width || fallbackW,
    height: props.height || fallbackH,
  };
};

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition
        id="ProductLaunchLandscape"
        component={ProductLaunchVideo}
        durationInFrames={150}
        fps={30}
        width={1920}
        height={1080}
        schema={VideoTimelineSpecSchema}
        defaultProps={DEFAULT_LANDSCAPE_PROPS}
        calculateMetadata={computeMetadata}
      />
      <Composition
        id="ProductLaunchVertical"
        component={ProductLaunchVideo}
        durationInFrames={150}
        fps={30}
        width={1080}
        height={1920}
        schema={VideoTimelineSpecSchema}
        defaultProps={DEFAULT_VERTICAL_PROPS}
        calculateMetadata={computeMetadata}
      />
      <Composition
        id="ProductLaunchSquare"
        component={ProductLaunchVideo}
        durationInFrames={150}
        fps={30}
        width={1080}
        height={1080}
        schema={VideoTimelineSpecSchema}
        defaultProps={DEFAULT_SQUARE_PROPS}
        calculateMetadata={computeMetadata}
      />
    </>
  );
};
