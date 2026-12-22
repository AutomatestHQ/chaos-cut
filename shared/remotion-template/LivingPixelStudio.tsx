import React from "react";
import { AbsoluteFill, Img, staticFile, useCurrentFrame, useVideoConfig } from "remotion";

// Renders a clean 9:16 pixel studio wall + 8fps flickering torch + bobbing isometric game props + drifting particles
export const LivingPixelStudio: React.FC<{
  cleanWallSrc: string;
  torchFrames?: string[];
  floatingProps?: { src: string; x: number; y: number; size?: number; phase?: number }[];
  particleSrc?: string;
  glowColorRgb?: string;
}> = ({ cleanWallSrc, torchFrames = [], floatingProps = [], particleSrc, glowColorRgb = "255,170,50" }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const t = frame / fps;

  const torchIdx = torchFrames.length > 0 ? Math.floor(t * 8) % torchFrames.length : -1;
  const glowPulse = 0.22 + 0.07 * Math.sin(t * Math.PI * 7);

  return (
    <AbsoluteFill>
      <Img src={staticFile(cleanWallSrc)} style={{ width: "100%", height: "100%", objectFit: "cover" }} />

      {/* Animated flickering torch + warm radial ember glow */}
      {torchIdx >= 0 && (
        <>
          <div
            style={{
              position: "absolute",
              left: 150,
              top: 120,
              width: 240,
              height: 240,
              borderRadius: "50%",
              background: `radial-gradient(circle, rgba(${glowColorRgb},${glowPulse}) 0%, rgba(${glowColorRgb},0) 70%)`,
            }}
          />
          <Img
            src={staticFile(torchFrames[torchIdx])}
            style={{
              position: "absolute",
              left: 215,
              top: 165,
              width: 110,
              height: 110,
              imageRendering: "pixelated",
            }}
          />
        </>
      )}

      {/* Staggered sine-bobbing isometric game props along safe top/outer shelves */}
      {floatingProps.map((p, idx) => {
        const bob = Math.round(Math.sin(t * 2.4 + (p.phase ?? idx * 1.3)) * 8);
        const sz = p.size ?? 136;
        return (
          <Img
            key={idx}
            src={staticFile(p.src)}
            style={{
              position: "absolute",
              left: p.x,
              top: p.y + bob,
              width: sz,
              height: sz,
              imageRendering: "pixelated",
              filter: "drop-shadow(6px 8px 0px rgba(10,12,16,0.85))",
            }}
          />
        );
      })}

      {/* Rising ambient pixel XP/dust particles */}
      {particleSrc &&
        [0, 1, 2, 3, 4].map((i) => {
          const px = 110 + ((i * 215) % 860);
          const py = 1480 - (((frame * (1.4 + i * 0.35) + i * 260) % 1250));
          const op = 0.35 + 0.25 * Math.sin(t * 3 + i);
          return (
            <Img
              key={i}
              src={staticFile(particleSrc)}
              style={{
                position: "absolute",
                left: px,
                top: py,
                width: 26,
                height: 26,
                opacity: op,
                imageRendering: "pixelated",
              }}
            />
          );
        })}
    </AbsoluteFill>
  );
};
