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
  visualPreset: 'apple_obsidian',
  productName: 'Knowly',
  audioMode: 'music_and_sfx_only',
  musicFile: 'music/minimal_launch_pulse.wav',
  musicVolume: 0.72,
  voiceoverFile: null,
  beatMap: { bpm: 120, beatFrames: [], dropFrame: 240 },
  scenes: [
    {
      id: 's1_hook',
      type: 'KineticHookScene',
      durationInFrames: 105,
      transitionType: 'wipe',
      transitionDurationInFrames: 12,
      eyebrow: 'PRODUCT LAUNCH',
      headline: 'Учёба без хаоса и рутины',
      accentWord: 'рутины',
      subline: 'AI-сервис для домашних заданий и конспектов с графиками',
      brollFile: null,
      brollQuery: null,
      noiseVariant: 'ribbons',
      uiPrompt: '',
      uiOutputTitle: '',
      uiOutputBullets: [],
      uiChartValues: [],
      uiScreenshotFile: null,
      bentoItems: [],
      metricValue: 0,
      metricSuffix: '',
      metricLabel: '',
      metricSource: '',
      metricIsDemo: false,
      beforeLabel: 'До',
      beforeLines: [],
      afterLabel: 'После',
      afterLines: [],
      ctaText: '',
      ctaSubtext: '',
    },
    {
      id: 's7_lockup',
      type: 'BrandLockupScene',
      durationInFrames: 105,
      transitionType: 'fade',
      transitionDurationInFrames: 0,
      eyebrow: 'PRODUCT LAUNCH',
      headline: 'Knowly',
      accentWord: 'Knowly',
      subline: 'Парсит домашки и собирает конспекты с графиками',
      brollFile: null,
      brollQuery: null,
      noiseVariant: 'dot_grid',
      uiPrompt: '',
      uiOutputTitle: '',
      uiOutputBullets: [],
      uiChartValues: [],
      uiScreenshotFile: null,
      bentoItems: [],
      metricValue: 0,
      metricSuffix: '',
      metricLabel: '',
      metricSource: '',
      metricIsDemo: false,
      beforeLabel: 'До',
      beforeLines: [],
      afterLabel: 'После',
      afterLines: [],
      ctaText: 'Попробовать сейчас',
      ctaSubtext: 'Доступно сегодня',
    },
  ],
  sfxEvents: [],
};

const DEFAULT_VERTICAL_PROPS: VideoTimelineSpec = {
  ...DEFAULT_LANDSCAPE_PROPS,
  width: 1080,
  height: 1920,
  aspectRatio: '9:16',
};

const computeMetadata = ({ props }: { props: VideoTimelineSpec }) => {
  const totalScenes = props.scenes.reduce((acc, s) => acc + s.durationInFrames, 0);
  const totalOverlap = props.scenes
    .slice(0, -1)
    .reduce((acc, s) => acc + (s.transitionDurationInFrames || 0), 0);
  return {
    durationInFrames: Math.max(30, totalScenes - totalOverlap),
    fps: props.fps || 30,
    width: props.width || (props.aspectRatio === '9:16' ? 1080 : 1920),
    height: props.height || (props.aspectRatio === '9:16' ? 1920 : 1080),
  };
};

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition
        id="ProductLaunchLandscape"
        component={ProductLaunchVideo}
        durationInFrames={198}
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
        durationInFrames={198}
        fps={30}
        width={1080}
        height={1920}
        schema={VideoTimelineSpecSchema}
        defaultProps={DEFAULT_VERTICAL_PROPS}
        calculateMetadata={computeMetadata}
      />
    </>
  );
};
