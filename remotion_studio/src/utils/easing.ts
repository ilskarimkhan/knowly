import { Easing, interpolate } from 'remotion';

/** Professional After Effects-inspired motion curves */
export const expoInOut = Easing.bezier(0.85, 0, 0.15, 1);
export const quartOut = Easing.bezier(0.25, 1, 0.5, 1);
export const overshootSnap = Easing.bezier(0.34, 1.38, 0.64, 1);

/** Delayed progress 0..1 for shadows, highlights, and secondary layers */
export function secondaryDelay(
  frame: number,
  offsetFrames: number = 3,
  durationFrames: number = 18,
  curve: (t: number) => number = quartOut
): number {
  const start = Math.max(0, offsetFrames);
  const end = start + Math.max(2, durationFrames);
  return interpolate(frame, [start, end], [0, 1], {
    easing: curve,
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
}

function parseHexRgb(hex: string): [number, number, number] {
  const clean = (hex || '').replace('#', '').trim();
  const full =
    clean.length === 3
      ? clean
          .split('')
          .map((c) => c + c)
          .join('')
      : clean.padEnd(6, '0').slice(0, 6);
  const num = parseInt(full, 16);
  if (Number.isNaN(num)) {
    return [255, 255, 255];
  }
  return [(num >> 16) & 255, (num >> 8) & 255, num & 255];
}

function relLuminance([r, g, b]: [number, number, number]): number {
  const lin = [r, g, b].map((c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
}

export function wcagContrastRatio(fgHex: string, bgHex: string): number {
  const l1 = relLuminance(parseHexRgb(fgHex));
  const l2 = relLuminance(parseHexRgb(bgHex));
  const hi = Math.max(l1, l2);
  const lo = Math.min(l1, l2);
  return (hi + 0.05) / (lo + 0.05);
}

/** Lightens or darkens accent hex incrementally until WCAG AA (>= 4.5:1) against bgHex is met */
export function ensureWcagTextContrast(fgHex: string, bgHex: string, minRatio = 4.5): string {
  if (wcagContrastRatio(fgHex, bgHex) >= minRatio) {
    return fgHex;
  }
  const bgLum = relLuminance(parseHexRgb(bgHex));
  const target: [number, number, number] = bgLum < 0.35 ? [255, 255, 255] : [14, 16, 20];
  const base = parseHexRgb(fgHex);
  for (let step = 1; step <= 20; step++) {
    const t = step / 20;
    const mixed: [number, number, number] = [
      Math.round(base[0] + (target[0] - base[0]) * t),
      Math.round(base[1] + (target[1] - base[1]) * t),
      Math.round(base[2] + (target[2] - base[2]) * t),
    ];
    const hex =
      '#' +
      mixed
        .map((v) => Math.max(0, Math.min(255, v)).toString(16).padStart(2, '0'))
        .join('')
        .toUpperCase();
    if (wcagContrastRatio(hex, bgHex) >= minRatio) {
      return hex;
    }
  }
  return bgLum < 0.35 ? '#FFFFFF' : '#111216';
}
