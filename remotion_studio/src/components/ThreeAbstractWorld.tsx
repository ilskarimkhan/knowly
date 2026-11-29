import React, { useMemo } from 'react';
import { ThreeCanvas } from '@remotion/three';
import { useAudioData, visualizeAudio } from '@remotion/media-utils';
import { AbsoluteFill, staticFile, useCurrentFrame, useVideoConfig } from 'remotion';
import * as THREE from 'three';
import { VisualPresetTheme } from '../presets';

interface ThreeAbstractWorldProps {
  theme: VisualPresetTheme;
  musicFile?: string;
  intensity?: number;
  variant?: 'prism' | 'silk' | 'orbits';
}

interface SceneInnerProps {
  frame: number;
  fps: number;
  width: number;
  height: number;
  accentHex: string;
  secondaryHex: string;
  bgHex: string;
  bass: number;
  intensity: number;
  variant: 'prism' | 'silk' | 'orbits';
}

const ThreeWorldContent: React.FC<SceneInnerProps> = ({
  frame,
  fps,
  accentHex,
  secondaryHex,
  bgHex,
  bass,
  intensity,
  variant,
}) => {
  const t = frame / Math.max(24, fps);
  const pulse = 1 + bass * 0.24 * intensity;

  const ribbonGeo = useMemo(() => {
    const geo = new THREE.PlaneGeometry(11.5, 6.5, 42, 24);
    const pos = geo.attributes.position as THREE.BufferAttribute;
    for (let i = 0; i < pos.count; i++) {
      const x = pos.getX(i);
      const y = pos.getY(i);
      const z = Math.sin(x * 0.65 + t * 1.15) * 0.42 + Math.cos(y * 0.9 - t * 0.9) * 0.28;
      pos.setZ(i, z);
    }
    geo.computeVertexNormals();
    return geo;
  }, [t]);

  const camX = Math.sin(t * 0.35) * 0.28;
  const camY = Math.cos(t * 0.28) * 0.16;

  return (
    <>
      <color attach="background" args={[bgHex]} />
      <fog attach="fog" args={[bgHex, 4.5, 13]} />
      <ambientLight intensity={0.45} />
      <directionalLight position={[4.5, 5, 4]} intensity={2.2} color="#FFFFFF" />
      <pointLight position={[-3.2, -1.8, 3.0]} intensity={3.8 * intensity} color={accentHex} />
      <pointLight position={[3.2, 2.2, 2.2]} intensity={2.4 * intensity} color={secondaryHex} />

      <group position={[camX, camY, 0]}>
        {/* Undulating 3D silky wave plane behind hero sculpture */}
        <mesh
          geometry={ribbonGeo}
          position={[0, -0.5, -2.6]}
          rotation={[-0.45, 0.12 * Math.sin(t * 0.4), 0]}
        >
          <meshStandardMaterial
            color={secondaryHex}
            emissive={accentHex}
            emissiveIntensity={0.18 + bass * 0.28}
            roughness={0.28}
            metalness={0.78}
            wireframe={false}
          />
        </mesh>

        {/* Hero volumetric crystal / torus sculpture */}
        <group
          position={[variant === 'orbits' ? 2.1 : 1.75, 0.1, -0.8]}
          rotation={[t * 0.36, t * 0.52, t * 0.18]}
          scale={[pulse, pulse, pulse]}
        >
          {variant === 'prism' ? (
            <mesh>
              <torusKnotGeometry args={[1.05, 0.32, 110, 20, 2, 3]} />
              <meshPhysicalMaterial
                color="#0F172A"
                emissive={accentHex}
                emissiveIntensity={0.22 + bass * 0.25}
                roughness={0.16}
                metalness={0.85}
                clearcoat={1.0}
                clearcoatRoughness={0.08}
              />
            </mesh>
          ) : (
            <mesh>
              <icosahedronGeometry args={[1.3, 1]} />
              <meshPhysicalMaterial
                color={accentHex}
                emissive={secondaryHex}
                emissiveIntensity={0.28 + bass * 0.24}
                roughness={0.22}
                metalness={0.8}
                wireframe={variant === 'orbits'}
              />
            </mesh>
          )}
        </group>

        {/* Luminous orbital ring framing composition */}
        <mesh
          position={[1.75, 0.1, -0.8]}
          rotation={[Math.PI * 0.34 + t * 0.12, t * 0.26, 0]}
          scale={[1.15 * pulse, 1.15 * pulse, 1.15 * pulse]}
        >
          <torusGeometry args={[2.05, 0.025, 16, 96]} />
          <meshBasicMaterial color={accentHex} transparent opacity={0.52} />
        </mesh>

        <mesh
          position={[-1.9, -0.45, -1.6]}
          rotation={[-Math.PI * 0.28, t * 0.32, 0.4]}
        >
          <torusGeometry args={[1.45, 0.018, 12, 80]} />
          <meshBasicMaterial color="#FFFFFF" transparent opacity={0.16 + bass * 0.18} />
        </mesh>
      </group>
    </>
  );
};

const ThreeWorldWithAudio: React.FC<
  ThreeAbstractWorldProps & { resolvedMusicFile: string; width: number; height: number; frame: number; fps: number }
> = ({ resolvedMusicFile, theme, intensity = 0.85, variant = 'prism', width, height, frame, fps }) => {
  const audioData = useAudioData(staticFile(resolvedMusicFile));
  const bass = useMemo(() => {
    if (!audioData) return 0.12;
    try {
      const spectrum = visualizeAudio({ fps, frame, audioData, numberOfSamples: 32 });
      const low = spectrum.slice(0, 6);
      const avg = low.reduce((acc, v) => acc + v, 0) / Math.max(1, low.length);
      return Math.min(1, avg * 2.2);
    } catch {
      return 0.12;
    }
  }, [audioData, frame, fps]);

  return (
    <ThreeCanvas width={width} height={height} camera={{ position: [0, 0, 5.4], fov: 44 }}>
      <ThreeWorldContent
        frame={frame}
        fps={fps}
        width={width}
        height={height}
        accentHex={theme.accent}
        secondaryHex={theme.accentSecondary}
        bgHex={theme.bg}
        bass={bass}
        intensity={intensity}
        variant={variant}
      />
    </ThreeCanvas>
  );
};

/** Real Three.js / React Three Fiber 3D WebGL backdrop synced deterministically with Remotion frames. */
export const ThreeAbstractWorld: React.FC<ThreeAbstractWorldProps> = ({
  theme,
  musicFile,
  intensity = 0.85,
  variant = 'prism',
}) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();

  return (
    <AbsoluteFill style={{ overflow: 'hidden', pointerEvents: 'none' }}>
      {musicFile ? (
        <ThreeWorldWithAudio
          resolvedMusicFile={musicFile}
          theme={theme}
          intensity={intensity}
          variant={variant}
          width={width}
          height={height}
          frame={frame}
          fps={fps}
        />
      ) : (
        <ThreeCanvas width={width} height={height} camera={{ position: [0, 0, 5.4], fov: 44 }}>
          <ThreeWorldContent
            frame={frame}
            fps={fps}
            width={width}
            height={height}
            accentHex={theme.accent}
            secondaryHex={theme.accentSecondary}
            bgHex={theme.bg}
            bass={0.14 + 0.08 * Math.sin(frame * 0.12)}
            intensity={intensity}
            variant={variant}
          />
        </ThreeCanvas>
      )}
      {/* Soft radial readability veil keeping foreground typography razor-sharp */}
      <AbsoluteFill
        style={{
          background:
            'radial-gradient(circle at 38% 50%, rgba(5,5,7,0.34) 0%, rgba(5,5,7,0.78) 88%)',
        }}
      />
    </AbsoluteFill>
  );
};
