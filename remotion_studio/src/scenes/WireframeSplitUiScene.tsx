import React from 'react';
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';
import { ChoreographedCursor } from '../components/ChoreographedCursor';
import { FocusPullOsWindow } from '../components/FocusPullOsWindow';
import { KeycapHud } from '../components/KeycapHud';
import { KineticText } from '../components/KineticText';
import { LiquidMeshShader } from '../components/LiquidMeshShader';
import { SilkyClothBackdrop } from '../components/SilkyClothBackdrop';
import { VisualPresetTheme } from '../presets';
import { TimelineScene } from '../schema';

interface SceneProps {
  scene: TimelineScene;
  theme: VisualPresetTheme;
  musicFile?: string;
}

/** Framer + Stripe + Raycast WireframeMorphStage & LiveSplitPane with DoF Focus Pull + KeycapHud. */
export const WireframeSplitUiScene: React.FC<SceneProps> = ({ scene, theme, musicFile }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isVertical = height > width;
  const dur = Math.max(72, scene.durationInFrames || 150);

  const wireEnd = 14;
  const splitFrame = Math.floor(dur * 0.50);
  const clickFrame = splitFrame - 3;
  const boost = Math.max(0.85, scene.cameraBoost ?? 1.0);

  // Wireframe bounding boxes snap out as macOS FocusPullOsWindow settles
  const wireOp = interpolate(frame, [0, 8, wireEnd, wireEnd + 5], [0.95, 1.0, 0.85, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const winReveal = spring({
    frame: Math.max(0, frame - 4),
    fps,
    config: { damping: 18, stiffness: 170, mass: 0.75 },
  });
  const winScale = interpolate(winReveal, [0, 1], [0.94, 1.0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  // 3-phase CameraRig: overview (0..14fr) -> zoom left code/input (14..50%) -> pan right Live Preview (50..100%)
  const camScale = interpolate(
    frame,
    [0, wireEnd, Math.floor(dur * 0.34), splitFrame, Math.floor(dur * 0.74), dur - 1],
    [0.95, 1.02, 1.28 * boost, 1.28 * boost, 1.08 * boost, 1.12 * boost],
    { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' }
  );
  const originX = interpolate(frame, [wireEnd, splitFrame, Math.floor(dur * 0.74)], [50, 32, 68], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const originY = interpolate(frame, [wireEnd, splitFrame, Math.floor(dur * 0.74)], [50, 48, 56], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

  const focusedZone: 'all' | 'left' | 'right' =
    frame < wireEnd ? 'all' : frame < splitFrame ? 'left' : 'right';

  const promptText = scene.uiPrompt || 'Создай FastAPI роут с JWT авторизацией';
  const typeProg = interpolate(frame, [wireEnd, splitFrame - 6], [0, promptText.length], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const typedPrompt = promptText.slice(0, Math.floor(typeProg));
  const caretBlink = Math.floor(frame / 7) % 2 === 0;

  const codeLines =
    scene.uiCodeLines && scene.uiCodeLines.length > 0
      ? scene.uiCodeLines.slice(0, 5)
      : [
          '@router.post("/auth/login")',
          'async def login(payload: Credentials):',
          '    token = await verify_jwt(payload)',
          '    return {"access": token, "ok": True}',
        ];
  const bullets =
    scene.uiOutputBullets && scene.uiOutputBullets.length > 0
      ? scene.uiOutputBullets.slice(0, 3)
      : ['Чистый код без рутины', 'Контроль архитектуры', 'Тесты пройдены'];
  const chartVals = scene.uiChartValues && scene.uiChartValues.length > 0 ? scene.uiChartValues.slice(0, 5) : [38, 56, 74, 88, 97];

  const badgeSpring = spring({
    frame: Math.max(0, frame - (splitFrame + 8)),
    fps,
    config: { damping: 14, stiffness: 215, mass: 0.6 },
  });
  const phaseBoost = frame >= splitFrame ? 0.85 : frame >= wireEnd ? 0.35 : 0.1;

  const winW = isVertical ? 920 : 1280;
  const actionLabel = scene.uiActionLabel || 'Собрать';
  const workspaceLabel = scene.uiWorkspaceLabel || `${scene.headline.split(' ')[0]} · рабочая среда`;

  const leftPane = (
    <div
      style={{
        backgroundColor: 'rgba(10, 12, 18, 0.92)',
        border: `1px solid ${focusedZone === 'left' ? theme.accent : theme.hairline}`,
        borderRadius: 16,
        padding: 22,
        display: 'flex',
        flexDirection: 'column',
        gap: 14,
        minHeight: 330,
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <span style={{ fontFamily: theme.monoFont, fontSize: 16, color: '#94A3B8' }}>
          задача · auth_router.py
        </span>
        <span
          style={{
            padding: '7px 14px',
            borderRadius: 8,
            backgroundColor: theme.accent,
            color: '#FFFFFF',
            fontFamily: theme.sansFont,
            fontSize: 16,
            fontWeight: 600,
          }}
        >
          {actionLabel}
        </span>
      </div>

      <div
        style={{
          padding: '12px 14px',
          borderRadius: 10,
          backgroundColor: 'rgba(255,255,255,0.04)',
          border: `1px solid ${theme.hairline}`,
          fontFamily: theme.monoFont,
          fontSize: 18,
          color: '#F8FAFC',
          whiteSpace: 'nowrap',
          overflow: 'hidden',
          textOverflow: 'ellipsis',
        }}
      >
        {typedPrompt}
        <span style={{ opacity: caretBlink ? 1 : 0, color: theme.accent }}>|</span>
      </div>

      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          gap: 6,
          fontFamily: theme.monoFont,
          fontSize: 16,
          lineHeight: 1.45,
        }}
      >
        {codeLines.map((ln, idx) => {
          const lnProg = spring({
            frame: Math.max(0, frame - (wireEnd + idx * 4)),
            fps,
            config: { damping: 18, stiffness: 175 },
          });
          const isDeco = ln.trim().startsWith('@');
          const isKw = ln.trim().startsWith('from ') || ln.trim().startsWith('async ') || ln.trim().startsWith('return ');
          return (
            <div
              key={idx}
              style={{
                opacity: lnProg,
                color: isDeco ? '#60A5FA' : isKw ? '#C084FC' : '#E2E8F0',
                whiteSpace: 'pre',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
              }}
            >
              {ln}
            </div>
          );
        })}
      </div>
    </div>
  );

  const rightPane = (
    <div
      style={{
        backgroundColor: theme.isDark ? 'rgba(22, 25, 34, 0.94)' : theme.surface,
        border: `1px solid ${focusedZone === 'right' ? theme.accent : theme.hairline}`,
        borderRadius: 16,
        padding: 22,
        display: 'flex',
        flexDirection: 'column',
        justifyContent: 'space-between',
        gap: 14,
        minHeight: 330,
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <span style={{ fontFamily: theme.sansFont, fontSize: 20, fontWeight: 700, color: theme.text }}>
          {scene.uiOutputTitle || 'Живой предпросмотр'}
        </span>
        <span
          style={{
            opacity: badgeSpring,
            transform: `scale(${interpolate(badgeSpring, [0, 1], [0.78, 1.0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' }).toFixed(3)})`,
            padding: '6px 13px',
            borderRadius: 999,
            backgroundColor: 'rgba(16, 185, 129, 0.16)',
            border: '1px solid rgba(52, 211, 153, 0.45)',
            color: '#34D399',
            fontFamily: theme.monoFont,
            fontSize: 15,
            fontWeight: 600,
          }}
        >
          {scene.uiStatusBadge || '✓ Тесты пройдены'}
        </span>
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        {bullets.map((b, i) => {
          const bProg = spring({
            frame: Math.max(0, frame - (splitFrame + i * 4)),
            fps,
            config: { damping: 16, stiffness: 185 },
          });
          return (
            <div
              key={i}
              style={{
                opacity: bProg,
                padding: '9px 14px',
                borderRadius: 10,
                backgroundColor: i === 0 && frame >= splitFrame + 6 ? theme.accentSoft : 'rgba(255,255,255,0.04)',
                border: `1px solid ${i === 0 && frame >= splitFrame + 6 ? theme.accent : theme.hairline}`,
                fontFamily: theme.sansFont,
                fontSize: 18,
                color: theme.text,
              }}
            >
              {b}
            </div>
          );
        })}
      </div>

      <div style={{ display: 'flex', alignItems: 'flex-end', gap: 10, height: 86 }}>
        {chartVals.map((val, idx) => {
          const barProg = spring({
            frame: Math.max(0, frame - (splitFrame + 2 + idx * 3)),
            fps,
            config: { damping: 15, stiffness: 160 },
          });
          return (
            <div
              key={idx}
              style={{
                flex: 1,
                height: `${(Math.max(14, Math.min(100, val)) * barProg).toFixed(1)}%`,
                borderRadius: 7,
                backgroundColor: idx === chartVals.length - 1 ? theme.accent : theme.accentSoft,
                border: `1px solid ${theme.hairline}`,
              }}
            />
          );
        })}
      </div>
    </div>
  );

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: 'hidden' }}>
      {scene.backdropStyle === 'silky_cloth' ? (
        <SilkyClothBackdrop theme={theme} musicFile={musicFile} phaseBoost={phaseBoost} />
      ) : scene.backdropStyle === 'liquid_mesh' ? (
        <LiquidMeshShader theme={theme} variant="fluid_mesh" musicFile={musicFile} intensity={1.15} />
      ) : null}

      <AbsoluteFill
        style={{
          padding: `${isVertical ? 96 : 48}px ${isVertical ? 56 : 104}px`,
          display: 'flex',
          flexDirection: 'column',
          justifyContent: 'center',
          alignItems: 'center',
          transform: `scale(${camScale.toFixed(4)})`,
          transformOrigin: `${originX.toFixed(1)}% ${originY.toFixed(1)}%`,
        }}
      >
        <div style={{ marginBottom: 22, textAlign: 'center' }}>
          <KineticText
            text={scene.headline}
            accentWord={scene.accentWord}
            theme={theme}
            fontSize={isVertical ? 54 : 62}
            lineHeight={1.18}
            align="center"
            textAnimation={scene.textAnimation}
            emphasisStyle={scene.emphasisStyle}
          />
        </div>

        <div style={{ position: 'relative', width: winW, maxWidth: '100%', transform: `scale(${winScale.toFixed(4)})` }}>
          <FocusPullOsWindow
            workspaceLabel={workspaceLabel}
            theme={theme}
            focusedZone={focusedZone}
            blurStrength={4.2}
            leftPane={leftPane}
            rightPane={rightPane}
            width={winW}
            padding={28}
          />

          {/* Wireframe Bounding Box Construction Overlay (first ~14 frames) */}
          {wireOp > 0.02 ? (
            <div
              style={{
                position: 'absolute',
                inset: -8,
                border: `1.5px dashed ${theme.accent}`,
                borderRadius: 26,
                pointerEvents: 'none',
                opacity: wireOp,
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'flex-start',
                padding: '6px 14px',
              }}
            >
              <span
                style={{
                  fontFamily: theme.monoFont,
                  fontSize: 13,
                  backgroundColor: theme.accent,
                  color: '#FFFFFF',
                  padding: '2px 8px',
                  borderRadius: 6,
                }}
              >
                1440 × 900 · split 50/50
              </span>
              <span
                style={{
                  fontFamily: theme.monoFont,
                  fontSize: 13,
                  backgroundColor: 'rgba(15,17,23,0.9)',
                  border: `1px solid ${theme.accent}`,
                  color: theme.accent,
                  padding: '2px 8px',
                  borderRadius: 6,
                }}
              >
                gap: 20px
              </span>
            </div>
          ) : null}

          <ChoreographedCursor
            startFrame={wireEnd + 4}
            arriveFrame={clickFrame - 2}
            clickFrame={clickFrame}
            fadeOutFrame={clickFrame + 16}
            startX={winW * 0.34}
            startY={320}
            endX={winW * 0.45}
            endY={112}
            accentColor={theme.accent}
          />

          <KeycapHud
            shortcut={scene.shortcutHud || '⌘ K'}
            triggerFrame={clickFrame - 2}
            theme={theme}
            durationFrames={18}
          />
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
