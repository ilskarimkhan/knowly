import React from 'react';
import { FluidAuraScene } from './FluidAuraScene';
import { VisualPresetTheme } from '../presets';
import { TimelineScene } from '../schema';

interface SceneProps {
  scene: TimelineScene;
  theme: VisualPresetTheme;
  musicFile?: string;
}

export const AbstractRevealScene: React.FC<SceneProps> = (props) => {
  return <FluidAuraScene {...props} />;
};
