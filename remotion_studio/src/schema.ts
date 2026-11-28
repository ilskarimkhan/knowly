import { z } from 'zod';

export const VisualPresetSchema = z.enum([
  'apple_obsidian',
  'anthropic_editorial',
  'google_clean',
  'linear_monochrome',
]);

export const SceneTypeSchema = z.enum([
  'KineticHookScene',
  'BrollCutawayScene',
  'AbstractRevealScene',
  'UiMorphStageScene',
  'BentoFeatureGridScene',
  'MetricProofScene',
  'ContrastSplitScene',
  'BrandLockupScene',
]);

export const TransitionTypeSchema = z.enum(['fade', 'slide', 'wipe']);
export const NoiseVariantSchema = z.enum(['ribbons', 'orbits', 'dot_grid']);

export const BentoItemSchema = z.object({
  title: z.string(),
  detail: z.string().default(''),
  icon: z.enum(['bolt', 'layers', 'chart', 'spark', 'check', 'clock']).default('spark'),
  metricTag: z.string().default(''),
});

export const TimelineSceneSchema = z.object({
  id: z.string(),
  type: SceneTypeSchema,
  durationInFrames: z.number().int().min(30),
  transitionType: TransitionTypeSchema.default('slide'),
  transitionDurationInFrames: z.number().int().min(0).max(30).default(12),
  eyebrow: z.string().default(''),
  headline: z.string(),
  accentWord: z.string().default(''),
  subline: z.string().default(''),
  brollFile: z.string().nullable().default(null),
  brollQuery: z.string().nullable().default(null),
  noiseVariant: NoiseVariantSchema.default('ribbons'),
  uiPrompt: z.string().default(''),
  uiOutputTitle: z.string().default(''),
  uiOutputBullets: z.array(z.string()).default([]),
  uiChartValues: z.array(z.number()).default([]),
  uiScreenshotFile: z.string().nullable().default(null),
  bentoItems: z.array(BentoItemSchema).default([]),
  metricValue: z.number().default(0),
  metricSuffix: z.string().default(''),
  metricLabel: z.string().default(''),
  metricSource: z.string().default(''),
  metricIsDemo: z.boolean().default(false),
  beforeLabel: z.string().default('До'),
  beforeLines: z.array(z.string()).default([]),
  afterLabel: z.string().default('После'),
  afterLines: z.array(z.string()).default([]),
  ctaText: z.string().default(''),
  ctaSubtext: z.string().default(''),
});

export const SfxEventSchema = z.object({
  id: z.string(),
  file: z.string(),
  startFrame: z.number().int().min(0),
  volume: z.number().min(0).max(1).default(0.75),
  peakOffsetFrames: z.number().int().min(0).default(0),
});

export const BeatMapSchema = z.object({
  bpm: z.number().default(120),
  beatFrames: z.array(z.number().int()).default([]),
  dropFrame: z.number().int().default(240),
});

export const VideoTimelineSpecSchema = z.object({
  jobId: z.string(),
  fps: z.number().int().min(24).max(60).default(30),
  width: z.number().int().default(1920),
  height: z.number().int().default(1080),
  aspectRatio: z.enum(['16:9', '9:16']).default('16:9'),
  visualPreset: VisualPresetSchema.default('apple_obsidian'),
  productName: z.string(),
  audioMode: z.enum(['music_and_sfx_only', 'with_voiceover']).default('music_and_sfx_only'),
  musicFile: z.string().default('music/minimal_launch_pulse.wav'),
  musicVolume: z.number().min(0).max(1).default(0.72),
  voiceoverFile: z.string().nullable().default(null),
  beatMap: BeatMapSchema.default({ bpm: 120, beatFrames: [], dropFrame: 240 }),
  scenes: z.array(TimelineSceneSchema).min(1),
  sfxEvents: z.array(SfxEventSchema).default([]),
});

export type VideoTimelineSpec = z.infer<typeof VideoTimelineSpecSchema>;
export type TimelineScene = z.infer<typeof TimelineSceneSchema>;
export type VisualPresetId = z.infer<typeof VisualPresetSchema>;
