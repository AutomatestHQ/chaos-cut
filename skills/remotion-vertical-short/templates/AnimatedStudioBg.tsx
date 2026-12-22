import React from "react";
import { AbsoluteFill, Img, interpolate, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { COLOR, KIT } from "./theme";

// Smoothly animated studio backdrop (zero frozen static stills):
// subtle slow zoom drift, soft CRT scanlines, breathing screen/LED glows,
// gentle distant corner electric glow accents, and drifting atmospheric motes.
const MOTES = [
  { x: 92, y0: 1580, vy: 55, r: 6, accent: false, phase: 0.4 },
  { x: 175, y0: 1320, vy: 42, r: 5, accent: true, phase: 1.7 },
  { x: 130, y0: 940, vy: 48, r: 4, accent: false, phase: 2.9 },
  { x: 225, y0: 520, vy: 38, r: 5, accent: false, phase: 4.1 },
  { x: 865, y0: 1510, vy: 50, r: 6, accent: true, phase: 0.9 },
  { x: 950, y0: 1180, vy: 44, r: 5, accent: false, phase: 2.2 },
  { x: 910, y0: 760, vy: 52, r: 4, accent: false, phase: 3.6 },
  { x: 1005, y0: 440, vy: 40, r: 6, accent: true, phase: 5.0 },
];

export const AnimatedStudioBg: React.FC<{
  src?: string;
  baseOpacity?: number;
  maxZoom?: number;
}> = ({ src = KIT.assets?.studioBackground ?? KIT.assets?.outroBackdrop, baseOpacity = 0.56, maxZoom = 1.035 }) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();
  const t = frame / fps;
  const zoom = interpolate(frame, [0, Math.max(1, durationInFrames - 1)], [1.0, maxZoom], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const crtGlow = 0.12 + 0.07 * Math.sin(t * 7.2) + 0.04 * Math.sin(t * 17.5);
  const ledPulse = 0.14 + 0.10 * (0.5 + 0.5 * Math.sin(t * 2.4));

  const pulseEnv = (t0: number) => {
    const dt = frame - t0;
    if (dt < 0 || dt > 18) return 0;
    return dt < 2 ? dt / 2 : Math.exp(-0.24 * (dt - 2));
  };
  const cornerGlowL = pulseEnv(14);
  const cornerGlowR = Math.max(pulseEnv(54), pulseEnv(16));

  return (
    <AbsoluteFill style={{ backgroundColor: COLOR.bg, overflow: "hidden" }}>
      {src ? (
        <Img
          src={staticFile(src)}
          style={{
            width: 1080,
            height: 1920,
            objectFit: "cover",
            opacity: baseOpacity,
            transform: `scale(${zoom})`,
            transformOrigin: "50% 45%",
          }}
        />
      ) : null}
      <AbsoluteFill
        style={{
          backgroundImage: "repeating-linear-gradient(0deg, rgba(56,189,248,0.035) 0 2px, transparent 2px 6px)",
          transform: `translateY(${Math.round((frame * 0.6) % 6)}px)`,
        }}
      />
      <div
        style={{
          position: "absolute", left: 10, top: 680, width: 360, height: 340, borderRadius: "50%",
          background: "radial-gradient(circle, rgba(56,189,248,0.55) 0%, rgba(0,137,207,0.18) 50%, transparent 75%)",
          opacity: crtGlow, filter: "blur(18px)",
        }}
      />
      <div
        style={{
          position: "absolute", left: 660, top: 560, width: 410, height: 440, borderRadius: "50%",
          background: `radial-gradient(circle, ${COLOR.primary}8c 0%, rgba(56,189,248,0.15) 55%, transparent 78%)`,
          opacity: ledPulse, filter: "blur(20px)",
        }}
      />
      {cornerGlowL > 0.02 && (
        <div
          style={{
            position: "absolute", left: -40, top: -30, width: 420, height: 320,
            background: "radial-gradient(circle at 38% 36%, rgba(56,189,248,0.75) 0%, rgba(0,137,207,0.32) 45%, transparent 76%)",
            opacity: cornerGlowL * 0.72, filter: "blur(14px)",
          }}
        />
      )}
      {cornerGlowR > 0.02 && (
        <div
          style={{
            position: "absolute", right: -40, top: -30, width: 420, height: 320,
            background: "radial-gradient(circle at 62% 36%, rgba(56,189,248,0.75) 0%, rgba(0,137,207,0.32) 45%, transparent 76%)",
            opacity: cornerGlowR * 0.72, filter: "blur(14px)",
          }}
        />
      )}
      {MOTES.map((m, idx) => {
        const y = ((m.y0 - m.vy * t) % 1620 + 1620) % 1620 + 120;
        const x = m.x + Math.sin(t * 1.5 + m.phase) * 12;
        const a = 0.25 + 0.16 * Math.sin(t * 3.0 + m.phase);
        const col = m.accent ? COLOR.gold : "#38BDF8";
        return (
          <div
            key={idx}
            style={{
              position: "absolute", left: x, top: y, width: m.r * 2, height: m.r * 2, borderRadius: "50%",
              backgroundColor: col, opacity: a, boxShadow: `0 0 ${m.r * 3}px ${col}`,
            }}
          />
        );
      })}
    </AbsoluteFill>
  );
};
