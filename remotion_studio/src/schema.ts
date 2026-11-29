import { z } from 'zod';

export const VisualPresetSchema = z.enum([
  'apple_obsidian',
  'anthropic_editorial',
  'google_clean',
  'linear_monochrome',
]);

export const VisualWorldSchema = z.enum([
  'obsidian_cinema',
  'swiss_editorial',
  'kinetic_bold',
  'clean_studio_light',
  'precision_mono',
]);

export const StoryArcSchema = z.enum([
  'manifesto_fast',
  'tension_to_clarity',
  'editorial_showcase',
  'high_energy_reel',
]);

export const PacingProfileSchema = z.enum(['hyper', 'balanced_keynote', 'cinematic']);

export const LayoutVariantSchema = z.enum([
  'centered_minimal',
  'split_50_50',
  'framed_cinema',
  'swiss_asymmetric',
  'full_bleed_montage',
  'masked_word_zoom',
  'ui_stage',
  'kinetic_grid',
  'full_curtain',
]);

export const TextAnimationSchema = z.enum([
  'masked_rise',
  'tracking_resolve',
  'word_spotlight',
  'opposing_split',
  'beat_punch',
  'vertical_stack',
]);

export const EmphasisStyleSchema = z.enum([
  'weight_contrast',
  'accent_color',
  'editorial_italic',
  'clean_monochrome',
]);

export const FontPairIdSchema = z.enum([
  'editorial_luxury',
  'anthropic_editorial',
  'apple_precision',
  'bold_launch',
  'bold_tech',
  'dev_minimal',
  'linear_dev',
  'magazine_contrast',
  'luxury_contrast',
  'nordic_clean',
  'studio_clean',
]);

export const SurfaceModeSchema = z.enum(['light', 'dark', 'accent', 'media']);

export const SceneTypeSchema = z.enum([
  'KineticHookScene',
  'BrollCutawayScene',
  'SplitEditorialScene',
  'FramedCinemaScene',
  'SwissAsymmetricScene',
  'RapidBrollMontageScene',
  'MaskedTypeScene',
  'FluidAuraScene',
  'AbstractRevealScene',
  'UiMorphStageScene',
  'RapidKineticBeatsScene',
  'BentoFeatureGridScene',
  'MetricProofScene',
  'ContrastSplitScene',
  'BrandLockupScene',
  'Continuous3DUiWorld',
  'AppleKineticTypeScene',
  'FullBleedMotionBrollScene',
  'staccato_stutter',
  'subsecond_macro_montage',
  'wireframe_split_ui',
]);
export const BrollModeSchema = z.enum(['pure_3d_motion', 'motion_video_only']);

export const LetterboxModeSchema = z.enum(['none', 'cinema_punch', 'always_239']);
export const BackdropStyleSchema = z.enum(['silky_cloth', 'liquid_mesh', 'solid']);
export const FocusPullTargetSchema = z.enum(['none', 'input', 'code', 'preview', 'button']);

export const TransitionTypeSchema = z.enum([
  'cut',
  'hard_cut',
  'shutter_wipe',
  'wipe',
  'zoom_cut',
  'whip_pan',
  'zoom_blur',
  'fade',
  'slide',
]);

export const NoiseVariantSchema = z.enum(['ribbons', 'orbits', 'dot_grid', 'fluid_mesh', 'grid_3d']);

export const FontFaceSchema = z.object({
  family: z.string(),
  weight: z.number().int().default(400),
  style: z.enum(['normal', 'italic']).default('normal'),
  file: z.string(),
  unicodeRange: z.string().default(''),
});

export const BentoItemSchema = z.object({
  title: z.string(),
  detail: z.string().default(''),
  icon: z.enum(['bolt', 'layers', 'chart', 'spark', 'check', 'clock']).default('spark'),
  metricTag: z.string().default(''),
});

export const RapidBeatItemSchema = z.object({
  text: z.string(),
  accentWord: z.string().default(''),
  surfaceMode: SurfaceModeSchema.default('dark'),
  durationInFrames: z.number().int().min(20).default(33),
});

export const MontageClipSchema = z.object({
  mediaType: z.enum(['none', 'video', 'image']).default('none'),
  mediaFile: z.string().nullable().default(null),
  caption: z.string().default(''),
  accentWord: z.string().default(''),
  durationInFrames: z.number().int().min(18).default(26),
});

export const TimelineSceneSchema = z.object({
  id: z.string(),
  type: SceneTypeSchema,
  durationInFrames: z.number().int().min(22),
  surfaceMode: SurfaceModeSchema.default('dark'),
  layoutVariant: LayoutVariantSchema.default('centered_minimal'),
  textAnimation: TextAnimationSchema.default('masked_rise'),
  emphasisStyle: EmphasisStyleSchema.default('weight_contrast'),
  splitPosition: z.enum(['left', 'right']).default('left'),
  markerLabel: z.string().default(''),
  transitionType: TransitionTypeSchema.default('hard_cut'),
  transitionDurationInFrames: z.number().int().min(0).max(24).default(0),
  cameraBoost: z.number().min(0.8).max(2.0).default(1.0),
  eyebrow: z.string().default(''),
  headline: z.string(),
  accentWord: z.string().default(''),
  subline: z.string().default(''),
  mediaType: z.enum(['none', 'video', 'image']).default('none'),
  mediaFile: z.string().nullable().default(null),
  brollFile: z.string().nullable().default(null),
  brollQuery: z.string().nullable().default(null),
  noiseVariant: NoiseVariantSchema.default('fluid_mesh'),
  uiWorkspaceLabel: z.string().default(''),
  uiActionLabel: z.string().default(''),
  uiChartLabel: z.string().default(''),
  uiPrompt: z.string().default(''),
  uiOutputTitle: z.string().default(''),
  uiOutputMode: z.enum(['code_preview', 'chart_metrics']).default('chart_metrics'),
  uiOutputBullets: z.array(z.string()).default([]),
  uiCodeLines: z.array(z.string()).default([]),
  uiStatusBadge: z.string().default(''),
  uiChartValues: z.array(z.number()).default([]),
  uiScreenshotFile: z.string().nullable().default(null),
  rapidBeats: z.array(RapidBeatItemSchema).default([]),
  bentoItems: z.array(BentoItemSchema).default([]),
  montageClips: z.array(MontageClipSchema).default([]),
  metricValue: z.number().default(0),
  metricSuffix: z.string().default(''),
  metricLabel: z.string().default(''),
  metricSource: z.string().default(''),
  metricIsDemo: z.boolean().default(false),
  beforeLabel: z.string().default('Раньше'),
  beforeLines: z.array(z.string()).default([]),
  afterLabel: z.string().default('Теперь'),
  afterLines: z.array(z.string()).default([]),
  logoFile: z.string().nullable().default(null),
  ctaText: z.string().default(''),
  ctaSubtext: z.string().default(''),
  focusPullTarget: FocusPullTargetSchema.default('none'),
  shortcutHud: z.string().default(''),
  backdropStyle: BackdropStyleSchema.default('solid'),
  staccatoWords: z.array(z.string()).default([]),
  macroHorizonMode: z.enum(['center', 'horizon']).default('horizon'),
  typingEndFrameOffset: z.number().int().min(10).default(86),
  clickFrameOffset: z.number().int().min(12).default(108),
});

export const SfxEventSchema = z.object({
  id: z.string(),
  file: z.string(),
  startFrame: z.number().int().min(0),
  volume: z.number().min(0).max(1).default(0.75),
  peakOffsetFrames: z.number().int().min(0).default(0),
});

export const BreathGapSchema = z.object({
  startFrame: z.number().int().min(0),
  endFrame: z.number().int().min(1),
  duckDb: z.number().min(-60).max(0).default(-28),
  fadeFrames: z.number().int().min(1).max(12).default(4),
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
  aspectRatio: z.enum(['16:9', '9:16', '1:1']).default('16:9'),
  visualWorld: VisualWorldSchema.default('obsidian_cinema'),
  storyArc: StoryArcSchema.default('manifesto_fast'),
  pacingProfile: PacingProfileSchema.default('balanced_keynote'),
  referenceBlueprintId: z.string().default(''),
  playbookId: z.string().default('apple_dont_blink'),
  visualPreset: VisualPresetSchema.default('apple_obsidian'),
  letterboxMode: LetterboxModeSchema.default('none'),
  brollMode: BrollModeSchema.default('pure_3d_motion'),
  textAccentHex: z.string().default(''),
  productName: z.string(),
  language: z.string().default('ru'),
  fontPairId: FontPairIdSchema.default('editorial_luxury'),
  displayFontFamily: z.string().default(''),
  bodyFontFamily: z.string().default(''),
  accentFontFamily: z.string().default(''),
  monoFontFamily: z.string().default(''),
  fontFaces: z.array(FontFaceSchema).default([]),
  filmGrainOpacity: z.number().min(0).max(0.12).default(0.032),
  audioMode: z.enum(['music_and_sfx_only', 'with_voiceover']).default('music_and_sfx_only'),
  musicFile: z.string().default('music/obsidian_minimal_tech.wav'),
  musicVolume: z.number().min(0).max(1).default(0.76),
  voiceoverFile: z.string().nullable().default(null),
  beatMap: BeatMapSchema.default({ bpm: 120, beatFrames: [], dropFrame: 240 }),
  scenes: z.array(TimelineSceneSchema).min(1),
  sfxEvents: z.array(SfxEventSchema).default([]),
  breathGaps: z.array(BreathGapSchema).default([]),
  breathGapFrames: z.array(z.number().int().min(0)).default([]),
  transientFlashFrames: z.array(z.number().int().min(0)).default([]),
});

export type VideoTimelineSpec = z.infer<typeof VideoTimelineSpecSchema>;
export type TimelineScene = z.infer<typeof TimelineSceneSchema>;
export type VisualPresetId = z.infer<typeof VisualPresetSchema>;
export type VisualWorldId = z.infer<typeof VisualWorldSchema>;
export type TextAnimationType = z.infer<typeof TextAnimationSchema>;
export type EmphasisStyle = z.infer<typeof EmphasisStyleSchema>;
export type SurfaceMode = z.infer<typeof SurfaceModeSchema>;
export type FontFaceItem = z.infer<typeof FontFaceSchema>;
