import { loadFont as loadInter } from '@remotion/google-fonts/Inter';
import { loadFont as loadCormorant } from '@remotion/google-fonts/CormorantGaramond';
import { loadFont as loadJetBrainsMono } from '@remotion/google-fonts/JetBrainsMono';
import { SurfaceMode, VideoTimelineSpec, VisualPresetId, VisualWorldId } from './schema';
import { ensureWcagTextContrast } from './utils/easing';

const interLoaded = loadInter('normal', {
  weights: ['300', '400', '500', '600', '700', '800'],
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
  visualWorld: VisualWorldId;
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

interface WorldAccents {
  presetCompat: VisualPresetId;
  accent: string;
  accentSecondary: string;
  accentTextOnFill: string;
  lightBg: string;
  lightSurface: string;
  darkBg: string;
  darkSurface: string;
  darkElevated: string;
}

const WORLD_COLORS: Record<VisualWorldId, WorldAccents> = {
  obsidian_cinema: {
    presetCompat: 'apple_obsidian',
    accent: '#3B82F6',
    accentSecondary: '#1D4ED8',
    accentTextOnFill: '#FFFFFF',
    lightBg: '#F4F5F7',
    lightSurface: '#FFFFFF',
    darkBg: '#050507',
    darkSurface: '#111114',
    darkElevated: '#18181D',
  },
  swiss_editorial: {
    presetCompat: 'anthropic_editorial',
    accent: '#C85A2B',
    accentSecondary: '#8F3E1E',
    accentTextOnFill: '#FFFDF9',
    lightBg: '#F6F4EF',
    lightSurface: '#EFECE4',
    darkBg: '#121212',
    darkSurface: '#1E1C1A',
    darkElevated: '#262320',
  },
  kinetic_bold: {
    presetCompat: 'apple_obsidian',
    accent: '#E11D48',
    accentSecondary: '#9F1239',
    accentTextOnFill: '#FFFFFF',
    lightBg: '#FFFFFF',
    lightSurface: '#F4F4F5',
    darkBg: '#09090B',
    darkSurface: '#18181B',
    darkElevated: '#222228',
  },
  clean_studio_light: {
    presetCompat: 'google_clean',
    accent: '#0F766E',
    accentSecondary: '#115E59',
    accentTextOnFill: '#FFFFFF',
    lightBg: '#FFFFFF',
    lightSurface: '#F1F5F9',
    darkBg: '#0F172A',
    darkSurface: '#1E293B',
    darkElevated: '#273549',
  },
  precision_mono: {
    presetCompat: 'linear_monochrome',
    accent: '#10B981',
    accentSecondary: '#047857',
    accentTextOnFill: '#052E16',
    lightBg: '#F1F5F9',
    lightSurface: '#FFFFFF',
    darkBg: '#0A0E17',
    darkSurface: '#111827',
    darkElevated: '#1A2333',
  },
};

const PRESET_TO_WORLD: Record<VisualPresetId, VisualWorldId> = {
  apple_obsidian: 'obsidian_cinema',
  anthropic_editorial: 'swiss_editorial',
  google_clean: 'clean_studio_light',
  linear_monochrome: 'precision_mono',
};

export function resolveSurfaceTheme(
  id: VisualPresetId,
  surfaceMode: SurfaceMode = 'dark',
  spec?: Partial<VideoTimelineSpec>
): VisualPresetTheme {
  const worldId: VisualWorldId = spec?.visualWorld || PRESET_TO_WORLD[id] || 'obsidian_cinema';
  const c = WORLD_COLORS[worldId] || WORLD_COLORS.obsidian_cinema;
  const sans = spec?.bodyFontFamily ? `'${spec.bodyFontFamily}', ${interLoaded.fontFamily}, sans-serif` : interLoaded.fontFamily;
  const display = spec?.displayFontFamily ? `'${spec.displayFontFamily}', ${interLoaded.fontFamily}, sans-serif` : sans;
  const serif = spec?.accentFontFamily ? `'${spec.accentFontFamily}', ${cormorantLoaded.fontFamily}, serif` : cormorantLoaded.fontFamily;
  const mono = spec?.monoFontFamily ? `'${spec.monoFontFamily}', ${monoLoaded.fontFamily}, monospace` : monoLoaded.fontFamily;

  if (surfaceMode === 'light') {
    const safeAccent = ensureWcagTextContrast(c.accent, c.lightBg, 4.5);
    return {
      id: c.presetCompat,
      visualWorld: worldId,
      surfaceMode,
      bg: c.lightBg,
      surface: c.lightSurface,
      surfaceElevated: '#FFFFFF',
      text: '#121212',
      mutedText: '#4B4A46',
      accent: safeAccent,
      accentSecondary: c.accentSecondary,
      accentSoft: `${c.accent}1A`,
      hairline: 'rgba(18, 18, 18, 0.14)',
      isDark: false,
      sansFont: sans,
      displayFont: display,
      serifFont: serif,
      monoFont: mono,
    };
  }

  if (surfaceMode === 'accent') {
    const safeBg = ensureWcagTextContrast('#FFFFFF', c.accent, 4.5) === '#FFFFFF' ? c.accent : c.accentSecondary;
    return {
      id: c.presetCompat,
      visualWorld: worldId,
      surfaceMode,
      bg: safeBg,
      surface: c.accentSecondary,
      surfaceElevated: c.accentSecondary,
      text: '#FFFFFF',
      mutedText: 'rgba(255, 255, 255, 0.90)',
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

  const safeDarkAccent = spec?.textAccentHex || ensureWcagTextContrast(c.accent, c.darkBg, 4.5);
  return {
    id: c.presetCompat,
    visualWorld: worldId,
    surfaceMode,
    bg: c.darkBg,
    surface: c.darkSurface,
    surfaceElevated: c.darkElevated,
    text: '#FAFAFA',
    mutedText: '#B4B4BD',
    accent: safeDarkAccent,
    accentSecondary: c.accentSecondary,
    accentSoft: `${c.accent}24`,
    hairline: 'rgba(255, 255, 255, 0.14)',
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
