import React from 'react';
import { VisualPresetTheme } from '../presets';

interface FocusPullOsWindowProps {
  workspaceLabel: string;
  theme: VisualPresetTheme;
  focusedZone: 'all' | 'input' | 'left' | 'right';
  blurStrength?: number;
  headerSlot?: React.ReactNode;
  leftPane?: React.ReactNode;
  rightPane?: React.ReactNode;
  bodySlot?: React.ReactNode;
  rotateX?: number;
  rotateY?: number;
  width?: number;
  padding?: number;
}

/** Realistic macOS OS window chrome with glass inner border + Depth-of-Field blur on unfocused zones. */
export const FocusPullOsWindow: React.FC<FocusPullOsWindowProps> = ({
  workspaceLabel,
  theme,
  focusedZone,
  blurStrength = 4.2,
  headerSlot,
  leftPane,
  rightPane,
  bodySlot,
  rotateX = 0,
  rotateY = 0,
  width = 1280,
  padding = 32,
}) => {
  const zoneStyle = (zone: 'input' | 'left' | 'right'): React.CSSProperties => {
    if (focusedZone === 'all' || focusedZone === zone) {
      return {
        opacity: 1,
        filter: 'blur(0px)',
        transform: focusedZone === zone ? 'translateY(-3px) scale(1.012)' : 'none',
        transition: 'none',
      };
    }
    return {
      opacity: 0.55,
      filter: `blur(${blurStrength.toFixed(1)}px)`,
      transform: 'scale(0.992)',
    };
  };

  return (
    <div style={{ perspective: 1450, width, maxWidth: '100%' }}>
      <div
        style={{
          position: 'relative',
          backgroundColor: theme.isDark ? 'rgba(18, 20, 26, 0.92)' : theme.surfaceElevated,
          border: `1px solid ${theme.isDark ? 'rgba(255,255,255,0.14)' : theme.hairline}`,
          borderRadius: 24,
          padding,
          transform: `rotateX(${rotateX.toFixed(2)}deg) rotateY(${rotateY.toFixed(2)}deg)`,
          boxShadow: theme.isDark
            ? '0 44px 110px rgba(0,0,0,0.72), 0 12px 32px rgba(0,0,0,0.45), inset 0 1px 0 rgba(255,255,255,0.12)'
            : '0 30px 80px rgba(17,18,22,0.16), 0 8px 20px rgba(17,18,22,0.08), inset 0 1px 0 rgba(255,255,255,0.7)',
        }}
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            paddingBottom: 16,
            marginBottom: 20,
            borderBottom: `1px solid ${theme.hairline}`,
          }}
        >
          <div style={{ display: 'flex', gap: 9 }}>
            <div style={{ width: 12, height: 12, borderRadius: 6, backgroundColor: 'rgba(255,255,255,0.22)' }} />
            <div style={{ width: 12, height: 12, borderRadius: 6, backgroundColor: 'rgba(255,255,255,0.15)' }} />
            <div style={{ width: 12, height: 12, borderRadius: 6, backgroundColor: 'rgba(255,255,255,0.10)' }} />
          </div>
          <div style={{ fontFamily: theme.monoFont, fontSize: 19, color: theme.mutedText }}>
            {workspaceLabel}
          </div>
        </div>

        {headerSlot ? <div style={zoneStyle('input')}>{headerSlot}</div> : null}

        {leftPane || rightPane ? (
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: '1.05fr 1.15fr',
              gap: 20,
            }}
          >
            <div style={zoneStyle('left')}>{leftPane}</div>
            <div style={zoneStyle('right')}>{rightPane}</div>
          </div>
        ) : null}

        {bodySlot}
      </div>
    </div>
  );
};
