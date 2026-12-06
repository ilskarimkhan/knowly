import React, { useEffect, useState } from 'react';
import { continueRender, delayRender, staticFile } from 'remotion';
import { FontFaceItem } from '../schema';

interface FontLoaderProps {
  fontFaces: FontFaceItem[];
}

export const FontLoader: React.FC<FontLoaderProps> = ({ fontFaces }) => {
  const [handle] = useState(() =>
    fontFaces.length > 0 ? delayRender('Loading local Google Fonts') : null
  );

  useEffect(() => {
    if (!handle || fontFaces.length === 0) return;

    let cancelled = false;
    const loadAll = async () => {
      try {
        const loaders = fontFaces.map(async (f) => {
          const face = new FontFace(f.family, `url(${staticFile(f.file)}) format('woff2')`, {
            weight: String(f.weight || 400),
            style: f.style || 'normal',
            unicodeRange: f.unicodeRange || undefined,
            display: 'block',
          });
          const loaded = await face.load();
          document.fonts.add(loaded);
        });
        await Promise.race([
          Promise.allSettled(loaders),
          new Promise((resolve) => setTimeout(resolve, 4500)),
        ]);
      } finally {
        if (!cancelled) {
          continueRender(handle);
        }
      }
    };

    loadAll();
    return () => {
      cancelled = true;
    };
  }, [fontFaces, handle]);

  return null;
};
