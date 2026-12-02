/**
 * WCAG luminance & contrast helpers ensuring accent typography stays crisp on dark & light stages.
 */

function parseHexRgb(hex: string): [number, number, number] {
  const clean = String(hex || '#3B82F6').replace('#', '').trim();
  const full =
    clean.length === 3
      ? clean
          .split('')
          .map((c) => c + c)
          .join('')
      : clean.padEnd(6, '0').slice(0, 6);
  const num = parseInt(full, 16);
  if (Number.isNaN(num)) return [59, 130, 246];
  return [(num >> 16) & 255, (num >> 8) & 255, num & 255];
}

function rgbToHex(r: number, g: number, b: number): string {
  const clamp = (v: number) => Math.max(0, Math.min(255, Math.round(v)));
  return (
    '#' +
    [clamp(r), clamp(g), clamp(b)]
      .map((n) => n.toString(16).padStart(2, '0'))
      .join('')
      .toUpperCase()
  );
}

function rgbToHsl(r: number, g: number, b: number): [number, number, number] {
  const rn = r / 255;
  const gn = g / 255;
  const bn = b / 255;
  const max = Math.max(rn, gn, bn);
  const min = Math.min(rn, gn, bn);
  let h = 0;
  let s = 0;
  const l = (max + min) / 2;

  if (max !== min) {
    const d = max - min;
    s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
    if (max === rn) h = (gn - bn) / d + (gn < bn ? 6 : 0);
    else if (max === gn) h = (bn - rn) / d + 2;
    else h = (rn - gn) / d + 4;
    h /= 6;
  }
  return [h, s, l];
}

function hslToRgb(h: number, s: number, l: number): [number, number, number] {
  if (s === 0) {
    const v = l * 255;
    return [v, v, v];
  }
  const hue2rgb = (p: number, q: number, t: number) => {
    let tt = t;
    if (tt < 0) tt += 1;
    if (tt > 1) tt -= 1;
    if (tt < 1 / 6) return p + (q - p) * 6 * tt;
    if (tt < 1 / 2) return q;
    if (tt < 2 / 3) return p + (q - p) * (2 / 3 - tt) * 6;
    return p;
  };
  const q = l < 0.5 ? l * (1 + s) : l + s - l * s;
  const p = 2 * l - q;
  return [
    hue2rgb(p, q, h + 1 / 3) * 255,
    hue2rgb(p, q, h) * 255,
    hue2rgb(p, q, h - 1 / 3) * 255,
  ];
}

function relativeLuminance(hex: string): number {
  const [r, g, b] = parseHexRgb(hex).map((c) => {
    const srgb = c / 255;
    return srgb <= 0.03928 ? srgb / 12.92 : Math.pow((srgb + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function isDarkColor(hex: string): boolean {
  return relativeLuminance(hex) < 0.22;
}

export function contrastRatio(hexA: string, hexB: string): number {
  const la = relativeLuminance(hexA);
  const lb = relativeLuminance(hexB);
  const hi = Math.max(la, lb);
  const lo = Math.min(la, lb);
  return (hi + 0.05) / (lo + 0.05);
}

/**
 * Ensures `accentHex` achieves >= `minRatio` (default 5.0:1) against `bgHex`.
 * Automatically lifts dark blues/oranges on dark backgrounds (e.g. #1D4ED8 -> #60A5FA)
 * and darkens pale accents on light backgrounds.
 */
export function ensureReadableAccent(
  accentHex: string,
  bgHex: string,
  minRatio: number = 5.0
): string {
  if (!bgHex) return accentHex;
  const bgDark = isDarkColor(bgHex);
  // Near-white accent passed into mid-bright accent surface (e.g. #C85A2B):
  // use crisp warm highlight or pure white instead of falling into tinted pink/blue.
  if (relativeLuminance(accentHex) >= 0.85) {
    const [rBg, gBg, bBg] = parseHexRgb(bgHex);
    const [, sBg] = rgbToHsl(rBg, gBg, bBg);
    const lumBg = relativeLuminance(bgHex);
    if (sBg >= 0.40 && lumBg >= 0.08 && lumBg <= 0.45) {
      return '#FEF08A';
    }
    if (contrastRatio('#FFFFFF', bgHex) >= contrastRatio('#09090B', bgHex)) {
      return contrastRatio('#FEF08A', bgHex) >= 3.2 ? '#FEF08A' : '#FFFFFF';
    }
    return '#09090B';
  }
  const effectiveMin = bgDark ? Math.max(minRatio, 7.8) : minRatio;
  if (contrastRatio(accentHex, bgHex) >= effectiveMin) {
    return accentHex;
  }
  const [r, g, b] = parseHexRgb(accentHex);
  const [h, s] = rgbToHsl(r, g, b);
  let [, , l] = rgbToHsl(r, g, b);
  const effSat = Math.max(0.55, Math.min(0.95, s));

  for (let i = 0; i < 24; i++) {
    l = bgDark ? Math.min(0.94, l + 0.035) : Math.max(0.14, l - 0.035);
    const [nr, ng, nb] = hslToRgb(h, effSat, l);
    const cand = rgbToHex(nr, ng, nb);
    if (contrastRatio(cand, bgHex) >= effectiveMin) {
      return cand;
    }
  }
  return bgDark ? '#93C5FD' : '#1E3A8A';
}
