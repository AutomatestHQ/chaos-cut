import React from "react";
import { AbsoluteFill, Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";

export const ColdOpenCard: React.FC<{
  studioBg: string;
  gameTitleEn: string;
  hookLine1Ar: string;
  hookLine2Ar: string;
  highlightWordAr?: string;
  accentColor: string;
  durationInFrames?: number; // Default 93 frames (3.10s) + 11-frame cross-dissolve
}> = ({
  studioBg,
  gameTitleEn,
  hookLine1Ar,
  hookLine2Ar,
  accentColor,
  durationInFrames = 93,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const pop = spring({ frame, fps, config: { damping: 14, stiffness: 200 } });
  const seriesLabel = "retro // GAME STORY";
  const typedCount = Math.min(seriesLabel.length, Math.max(0, Math.floor((frame - 12) * 0.6)));
  const fadeOut = interpolate(frame, [durationInFrames - 11, durationInFrames], [1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <AbsoluteFill style={{ opacity: fadeOut, zIndex: 40 }}>
      <Img src={staticFile(studioBg)} style={{ width: "100%", height: "100%", objectFit: "cover" }} />
      <AbsoluteFill
        style={{
          justifyContent: "center",
          alignItems: "center",
          padding: "0 72px",
          textAlign: "center",
          transform: `scale(${0.9 + pop * 0.1})`,
        }}
      >
        <div
          style={{
            fontFamily: "'Press Start 2P', monospace",
            fontSize: 72,
            color: accentColor,
            textShadow: "6px 6px 0px #111111",
            marginBottom: 36,
          }}
        >
          {gameTitleEn}
        </div>
        <div
          dir="rtl"
          style={{
            fontFamily: "'Handjet', sans-serif",
            fontSize: 82,
            fontWeight: 800,
            color: "#FFFFFF",
            lineHeight: 1.22,
            textShadow: "6px 6px 0px #111111",
          }}
        >
          <div>{hookLine1Ar}</div>
          <div style={{ color: accentColor }}>{hookLine2Ar}</div>
        </div>
        <div
          style={{
            marginTop: 76,
            fontFamily: "'Press Start 2P', monospace",
            fontSize: 24,
            color: "#FFD54F",
            letterSpacing: 2,
            textShadow: "4px 4px 0px #111111",
            minHeight: 32,
          }}
        >
          {seriesLabel.slice(0, typedCount)}
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
