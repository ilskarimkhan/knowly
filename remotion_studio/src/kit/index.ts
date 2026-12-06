export { useGsapTimeline, seekGsapTimeline, beatProgress } from './useGsapTimeline';
export { ensureReadableAccent, isDarkColor, contrastRatio } from './color';
export { AmbientLightMesh } from './AmbientLightMesh';
export type { AmbientLightMeshProps, PaletteTokens } from './AmbientLightMesh';
export { EditorialType } from './EditorialType';
export type { EditorialTypeProps, EditorialVariant, EditorialAnimation } from './EditorialType';
export { CinematicBroll } from './CinematicBroll';
export type { CinematicBrollProps, BrollFramingMode } from './CinematicBroll';
export { CleanStageCamera } from './CleanStageCamera';
export type { CleanStageCameraProps, CameraPhase } from './CleanStageCamera';
export {
  HardCutOnBeat,
  WhipCut,
  CleanMaskWipe,
  SceneTransitionWrapper,
  transitionOverlapFrames,
  HARD_CUT_FRAMES,
  WHIP_CUT_FRAMES,
  CLEAN_MASK_WIPE_FRAMES,
} from './transitions';
export type { CleanTransitionKind, SceneTransitionProps } from './transitions';
export * from './kinetic';

export interface BespokeFontFace {
  family: string;
  weight: number;
  style: 'normal' | 'italic';
  file: string;
}

export interface BespokeAudioCue {
  id: string;
  file: string;
  fromFrame: number;
  durationFrames: number;
  volume: number;
  eventFrame: number;
  peakOffsetFrames: number;
}

export interface BespokeSceneProps {
  durationInFrames: number;
  beatFrames: number[];
  palette: {
    bg: string;
    primary: string;
    secondary: string;
    accent: string;
    ink: string;
  };
  fonts: {
    display: string;
    body: string;
    accent: string;
    mono: string;
  };
}
