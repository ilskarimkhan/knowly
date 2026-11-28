import { loadFont as loadInter } from '@remotion/google-fonts/Inter';
import { loadFont as loadCormorant } from '@remotion/google-fonts/CormorantGaramond';
import { loadFont as loadJetBrainsMono } from '@remotion/google-fonts/JetBrainsMono';
import { SurfaceMode, VideoTimelineSpec, VisualPresetId } from './schema';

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
  surfaceMode: SurfaceMode;
  bg: string;
  surface: string;
  surfaceElevated: string;
  text: string;
  mutedText: string;
  accent: string;
  accentSecondary: string;
  accentSoft: string;
  hairline: string;
  isDark: boolean;
  sansFont: string;
  displayFont: string;
  serifFont: string;
  monoFont: string;
}

interface PresetAccents {
  accent: string;
  accentSecondary: string;
  accentTextOnFill: string;
  lightBg: string;
  lightSurface: string;
  darkBg: string;
  darkSurface: string;
}

const PRESET_COLORS: Record<VisualPresetId, PresetAccents> = {
  apple_obsidian: {
    accent: '#2997FF',
    accentSecondary: '#0A66C2',
    accentTextOnFill: '#FFFFFF',
    lightBg: '#F5F5F7',
    lightSurface: '#FFFFFF',
    darkBg: '#06070A',
    darkSurface: '#12141B',
  },
  anthropic_editorial: {
    accent: '#C8643B',
    accentSecondary: '#8F3E1E',
    accentTextOnFill: '#FFFDF9',
    lightBg: '#F4EFE6',
    lightSurface: '#FBF8F3',
    darkBg: '#161412',
    darkSurface: '#221E1B',
  },
  google_clean: {
    accent: '#1A73E8',
    accentSecondary: '#1557B0',
    accentTextOnFill: '#FFFFFF',
    lightBg: '#FAFAFC',
    lightSurface: '#FFFFFF',
    darkBg: '#0E1117',
    darkSurface: '#181D27',
  },
  linear_monochrome: {
    accent: '#5E6AD2',
    accentSecondary: '#414BA8',
    accentTextOnFill: '#FFFFFF',
    lightBg: '#F4F5F8',
    lightSurface: '#FFFFFF',
    darkBg: '#08090C',
    darkSurface: '#13161D',
  },
};

export function resolveSurfaceTheme(
  id: VisualPresetId,
  surfaceMode: SurfaceMode = 'dark',
  spec?: Partial<VideoTimelineSpec>
): VisualPresetTheme {
  const c = PRESET_COLORS[id] || PRESET_COLORS.apple_obsidian;
  const sans = spec?.bodyFontFamily ? `'${spec.bodyFontFamily}', ${interLoaded.fontFamily}, sans-serif` : interLoaded.fontFamily;
  const display = spec?.displayFontFamily ? `'${spec.displayFontFamily}', ${interLoaded.fontFamily}, sans-serif` : sans;
  const serif = spec?.accentFontFamily ? `'${spec.accentFontFamily}', ${cormorantLoaded.fontFamily}, serif` : cormorantLoaded.fontFamily;
  const mono = spec?.monoFontFamily ? `'${spec.monoFontFamily}', ${monoLoaded.fontFamily}, monospace` : monoLoaded.fontFamily;

  if (surfaceMode === 'light') {
    return {
      id,
      surfaceMode,
      bg: c.lightBg,
      surface: c.lightSurface,
      surfaceElevated: '#FFFFFF',
      text: '#111216',
      mutedText: '#4F5563',
      accent: c.accent,
      accentSecondary: c.accentSecondary,
      accentSoft: `${c.accent}1A`,
      hairline: 'rgba(17, 18, 22, 0.12)',
      isDark: false,
      sansFont: sans,
      displayFont: display,
      serifFont: serif,
      monoFont: mono,
    };
  }

  if (surfaceMode === 'accent') {
    return {
      id,
      surfaceMode,
      bg: c.accent,
      surface: c.accentSecondary,
      surfaceElevated: c.accentSecondary,
      text: c.accentTextOnFill,
      mutedText: 'rgba(255, 255, 255, 0.84)',
      accent: '#FFFFFF',
      accentSecondary: '#0A0B0E',
      accentSoft: 'rgba(255, 255, 255, 0.18)',
      hairline: 'rgba(255, 255, 255, 0.28)',
      isDark: true,
      sansFont: sans,
      displayFont: display,
      serifFont: serif,
      monoFont: mono,
    };
  }

  // 'dark' or 'media'
  return {
    id,
    surfaceMode,
    bg: c.darkBg,
    surface: c.darkSurface,
    surfaceElevated: '#1A1D26',
    text: '#F5F6FA',
    mutedText: '#A1A6B5',
    accent: c.accent,
    accentSecondary: c.accentSecondary,
    accentSoft: `${c.accent}24`,
    hairline: 'rgba(255, 255, 255, 0.13)',
    isDark: true,
    sansFont: sans,
    displayFont: display,
    serifFont: serif,
    monoFont: mono,
  };
}

export function getPresetTheme(id: VisualPresetId): VisualPresetTheme {
  return resolveSurfaceTheme(id, 'dark');
}
