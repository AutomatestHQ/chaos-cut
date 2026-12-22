import React from "react";
import { AbsoluteFill, Audio, Img, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";

// Deterministic 12x20 8-bit mosaic dissolve (14 frames = 0.45s) revealing the 1.95s retro Post-Speech Outro
export const PixelMosaicOutro: React.FC<{
  outroBg?: string;
  sfxPath?: string;
  handle?: string;
  creatorCredit?: string;
}> = ({
  outroBg = "shared/brand/omg_outro_bumper_1080x1920.png",
  sfxPath = "shared/brand/sfx_omg_outro_chime.wav",
  handle = "@example-channel",
  creatorCredit = "- the presenter -",
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const cols = 12;
  const rows = 20;
  const progress = Math.min(1, frame / 14);
  const pop = spring({ frame: Math.max(0, frame - 6), fps, config: { damping: 14, stiffness: 190 } });

  return (
    <AbsoluteFill style={{ zIndex: 50 }}>
      {/* Mosaic block reveal mask during first 14 frames */}
      {progress < 1 ? (
        <AbsoluteFill style={{ display: "grid", gridTemplateColumns: `repeat(${cols}, 1fr)`, gridTemplateRows: `repeat(${rows}, 1fr)` }}>
          {Array.from({ length: cols * rows }).map((_, idx) => {
            const threshold = ((idx * 37) % 100) / 100;
            return (
              <div
                key={idx}
                style={{
                  backgroundColor: progress >= threshold ? "#1E4D5C" : "transparent",
                }}
              />
            );
          })}
        </AbsoluteFill>
      ) : null}

      {frame >= 6 && (
        <AbsoluteFill style={{ opacity: Math.min(1, (frame - 6) / 6) }}>
          <Img src={staticFile(outroBg)} style={{ width: "100%", height: "100%", objectFit: "cover" }} />
          <AbsoluteFill
            style={{
              justifyContent: "center",
              alignItems: "center",
              transform: `scale(${0.86 + pop * 0.14})`,
              textAlign: "center",
            }}
          >
            <div
              style={{
                fontFamily: "'Press Start 2P', monospace",
                fontSize: 98,
                color: "#FFFFFF",
                textShadow: "8px 8px 0px #111111",
                letterSpacing: 6,
              }}
            >
              retro
            </div>
            <div
              style={{
                marginTop: 18,
                padding: "10px 24px",
                backgroundColor: "#111111",
                border: "3px solid #FFFFFF",
                fontFamily: "'Pixelify Sans', sans-serif",
                fontSize: 34,
                fontWeight: 700,
                color: "#FFFFFF",
                letterSpacing: 6,
              }}
            >
              RETRO GAMING
            </div>
            <div
              style={{
                marginTop: 28,
                fontFamily: "'Pixelify Sans', sans-serif",
                fontSize: 26,
                color: "#FFD54F",
                textShadow: "3px 3px 0px #111111",
              }}
            >
              {creatorCredit}
            </div>
            <div
              style={{
                marginTop: 14,
                padding: "8px 22px",
                backgroundColor: "rgba(17, 17, 17, 0.90)",
                border: "3px solid #26C6DA",
                borderRadius: 999,
                fontFamily: "'Pixelify Sans', sans-serif",
                fontSize: 22,
                color: "#FFFFFF",
              }}
            >
              {handle}
            </div>
          </AbsoluteFill>
          <Audio src={staticFile(sfxPath)} volume={0.85} />
        </AbsoluteFill>
      )}
    </AbsoluteFill>
  );
};
