import React from 'react';
import { KineticText } from './KineticText';
import { VisualPresetTheme } from '../presets';
import { EmphasisStyle, TextAnimationType } from '../schema';

interface MaskedKineticTextProps {
  text: string;
  accentWord?: string;
  theme: VisualPresetTheme;
  fontSize: number;
  lineHeight?: number;
  align?: 'left' | 'center';
  staggerFrames?: number;
  startFrame?: number;
  instantFirstFrame?: boolean;
  blurDissolve?: boolean;
  textAnimation?: TextAnimationType;
  emphasisStyle?: EmphasisStyle;
  maxWidth?: number | string;
}

export const MaskedKineticText: React.FC<MaskedKineticTextProps> = ({
  blurDissolve = false,
  textAnimation,
  ...rest
}) => {
  const anim: TextAnimationType = textAnimation || (blurDissolve ? 'tracking_resolve' : 'masked_rise');
  return <KineticText {...rest} textAnimation={anim} lineHeight={Math.max(1.18, rest.lineHeight || 1.18)} />;
};
