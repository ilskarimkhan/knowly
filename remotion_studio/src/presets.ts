import { loadFont as loadInter } from '@remotion/google-fonts/Inter';
import { loadFont as loadCormorant } from '@remotion/google-fonts/CormorantGaramond';
import { loadFont as loadJetBrainsMono } from '@remotion/google-fonts/JetBrainsMono';
import { VisualPresetId } from './schema';

const interLoaded = loadInter('normal', {
  weights: ['400', '500', '600', '700', '800'],
  subsets: ['cyrillic', 'latin'],
});

const cormorantLoaded = loadCormorant('italic', {
  weights: ['500', '600', '700'],
  subsets: ['cyrillic', 'latin'],
});

const monoLoaded = loadJetBrainsMono('normal', {
  weights: ['400', '500', '600'],
  subsets: ['cyrillic', 'latin'],
});

export interface VisualPresetTheme {
  id: VisualPresetId;
  bg: string;
  surface: string;
  surfaceElevated: string;
  text: string;
  mutedText: string;
  accent: string;
  accentSoft: string;
  hairline: string;
  isDark: boolean;
  sansFont: string;
  serifFont: string;
  monoFont: string;
}

export const PRESET_THEMES: Record<VisualPresetId, VisualPresetTheme> = {
  apple_obsidian: {
    id: 'apple_obsidian',
    bg: '#050507',
    surface: '#0E0F14',
    surfaceElevated: '#15171F',
    text: '#F5F5F7',
    mutedText: '#9498A5',
    accent: '#2997FF',
    accentSoft: 'rgba(41, 151, 255, 0.14)',
    hairline: 'rgba(255, 255, 255, 0.11)',
    isDark: true,
    sansFont: interLoaded.fontFamily,
    serifFont: cormorantLoaded.fontFamily,
    monoFont: monoLoaded.fontFamily,
  },
  anthropic_editorial: {
    id: 'anthropic_editorial',
    bg: '#F4EFE6',
    surface: '#ECE5D8',
    surfaceElevated: '#FBF8F3',
    text: '#191815',
    mutedText: '#6A655C',
    accent: '#C8643B',
    accentSoft: 'rgba(200, 100, 59, 0.12)',
    hairline: 'rgba(25, 24, 21, 0.13)',
    isDark: false,
    sansFont: interLoaded.fontFamily,
    serifFont: cormorantLoaded.fontFamily,
    monoFont: monoLoaded.fontFamily,
  },
  google_clean: {
    id: 'google_clean',
    bg: '#FAFAFC',
    surface: '#FFFFFF',
    surfaceElevated: '#F1F3F6',
    text: '#111318',
    mutedText: '#5B6270',
    accent: '#1A73E8',
    accentSoft: 'rgba(26, 115, 232, 0.10)',
    hairline: 'rgba(17, 19, 24, 0.10)',
    isDark: false,
    sansFont: interLoaded.fontFamily,
    serifFont: cormorantLoaded.fontFamily,
    monoFont: monoLoaded.fontFamily,
  },
  linear_monochrome: {
    id: 'linear_monochrome',
    bg: '#08090A',
    surface: '#101216',
    surfaceElevated: '#171A21',
    text: '#F7F8F8',
    mutedText: '#8A8F98',
    accent: '#5E6AD2',
    accentSoft: 'rgba(94, 106, 210, 0.16)',
    hairline: 'rgba(255, 255, 255, 0.10)',
    isDark: true,
    sansFont: interLoaded.fontFamily,
    serifFont: cormorantLoaded.fontFamily,
    monoFont: monoLoaded.fontFamily,
  },
};

export function getPresetTheme(id: VisualPresetId): VisualPresetTheme {
  return PRESET_THEMES[id] || PRESET_THEMES.apple_obsidian;
}
