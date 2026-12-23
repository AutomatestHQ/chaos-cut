// Cold open BEFORE the voice: at least the house minimum (cold_open.min_s) total = quick build-in (<= 0.3 s) + >= 2 s READABLE hold with light motion + a short (0.15-0.3 s) cross-zoom/dissolve into the presenter.
// No full-screen checkerboard/block wipe, no second title box over the presenter afterwards, no voice. Arabic/RTL titles need the long hold: humans must read the name.
// Use: <Sequence from={0} durationInFrames={COLD_FRAMES}><ColdOpen title=... /></Sequence> then wrap the presenter shot in <Sequence from={COLD_FRAMES - OVERLAP}>.
// Regenerate the BGM for the new length; hold the raw (un-pocketed) BGM stem here (no voice) and measure this section's loudness separately.
// Frame 0 is the platform thumbnail: if the title builds from covered cells, start with part of it already revealed (cells with a negative start) so frame 0 is not blank; fully built by about frame 7.
// Frameless cold open BEFORE the voice: animated studio background (zero static plates), soft radial contrast vignette
// (no rigid dark card box), kinetic speed streaks, and >= 90% visible Arabic/RTL title at Frame 0 strictly inside centerSafeBox (x in [144, 936]).
import React from "react";
import { AbsoluteFill, Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { COLOR, FPS, KIT, SHADOW } from "./theme";
import { AnimatedStudioBg } from "./AnimatedStudioBg";
import house from "../public/brand/house-standards.json";   // copied from shared/house-standards.json by render_short.sh

export const COLD_FRAMES = Math.round((house as any).cold_open.house_s * FPS);   // house cold_open.house_s at the kit fps
export const ColdOpen: React.FC<{
  title: React.ReactNode;
  badge?: string;
  zoomFrames?: number;
  gameLogo?: string;
  releaseLine?: string;
  useChannelLogo?: boolean;
  noOfficialLogo?: boolean;
}> = ({ title, badge, zoomFrames = 8, gameLogo, releaseLine, useChannelLogo = false, noOfficialLogo = false }) => {
  const frame = useCurrentFrame(), { fps } = useVideoConfig();
  const beat1 = interpolate(frame, [0, 7, 20], [0.94, 1, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const beat2 = spring({ frame: Math.max(0, frame - 20), fps, durationInFrames: 24, config: { damping: 14, stiffness: 180 } });
  const beat3 = interpolate(frame, [50, 90], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const sc = spring({ frame, fps, durationInFrames: 9, config: { damping: 16 } });
  const bob = Math.sin((frame / fps) * Math.PI * 2) * 5;
  const runeRot = (frame * 2.8) % 360;
  const sweepX = interpolate(frame, [16, 46], [-520, 1240], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const out = interpolate(frame, [COLD_FRAMES - zoomFrames, COLD_FRAMES], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const titleLen = typeof title === "string" ? title.length : 0;
  const titleFontPx = titleLen > 26 ? 68 : titleLen > 20 ? 74 : 84;
  const resolvedLogo = !useChannelLogo && !noOfficialLogo ? (gameLogo ?? (KIT as any)?.assets?.gameLogo) : undefined;
  const logoSrc = resolvedLogo ? (/^(https?:|data:|\/)/.test(resolvedLogo) ? resolvedLogo : staticFile(resolvedLogo)) : undefined;
  const emberDrift = (idx: number) => ({
    x: 160 + ((idx * 197) % 760) + Math.sin(frame * 0.08 + idx) * 28,
    y: 420 + ((idx * 233) % 860) - ((frame * (1.4 + (idx % 3) * 0.5)) % 220),
    opacity: 0.25 + 0.35 * Math.sin(frame * 0.14 + idx),
  });
  return (
    <AbsoluteFill style={{ backgroundColor: COLOR.bg, opacity: 1 - out, transform: `scale(${1 + 0.35 * out})` }}>
      <AnimatedStudioBg src={KIT.assets?.studioBackground} baseOpacity={0.56} maxZoom={1.035} />
      <AbsoluteFill style={{ background: "radial-gradient(ellipse 86% 42% at 50% 48%, rgba(6,10,22,0.88) 0%, rgba(8,13,28,0.58) 54%, rgba(8,13,28,0.12) 100%)" }} />
      {[0, 1, 2, 3, 4].map((idx) => {
        const e = emberDrift(idx);
        return <div key={idx} style={{ position: "absolute", left: e.x, top: e.y, width: 6, height: 6, backgroundColor: idx % 2 ? COLOR.gold : COLOR.primary, boxShadow: `0 0 12px ${COLOR.primary}`, opacity: e.opacity }} />;
      })}
      <div style={{ position: "absolute", left: sweepX, top: 620, width: 380, height: 4, background: `linear-gradient(90deg, transparent, ${COLOR.primary}, ${COLOR.gold}, transparent)` }} />
      <div style={{ position: "absolute", left: 144, right: 144, top: logoSrc ? 540 + bob : 700 + bob, maxWidth: 792, boxSizing: "border-box", paddingInline: 12, textAlign: "center", opacity: beat1, transform: `scale(${0.94 + 0.06 * sc})` }}>
        {badge ? <div style={{ display: "inline-block", maxWidth: "100%", overflowWrap: "break-word", color: COLOR.gold, fontSize: 28, marginBottom: 18, fontFamily: "'Press Start 2P', monospace", textShadow: SHADOW(4), opacity: 0.94 + 0.06 * beat2, transform: `translateY(${(1 - beat2) * 8}px)` }}>{badge}</div> : null}
        {logoSrc ? (
          <div style={{ position: "relative", margin: "0 auto 18px", width: 340, height: 266, display: "flex", alignItems: "center", justifyContent: "center" }}>
            <Img src={logoSrc} style={{ width: 340, height: 266, objectFit: "contain", filter: `drop-shadow(0 0 14px ${COLOR.primary})` }} />
          </div>
        ) : (
          <div style={{ position: "relative", margin: "0 auto 18px", width: 96, height: 96, display: "flex", alignItems: "center", justifyContent: "center" }}>
            <svg width="96" height="96" viewBox="0 0 96 96" style={{ transform: `rotate(${runeRot}deg)`, filter: `drop-shadow(0 0 12px ${COLOR.primary})` }}>
              <polygon points="48,6 78,18 90,48 78,78 48,90 18,78 6,48 18,18" fill="none" stroke={COLOR.gold} strokeWidth="4" strokeDasharray="18 10" />
              <polygon points="48,18 70,28 78,48 70,70 48,78 26,70 18,48 26,28" fill="none" stroke={COLOR.primary} strokeWidth="2.5" strokeDasharray="10 8" />
            </svg>
          </div>
        )}
        <div dir="auto" style={{ maxWidth: "100%", overflowWrap: "break-word", wordBreak: "break-word", whiteSpace: "normal", color: COLOR.text, fontSize: titleFontPx, lineHeight: 1.25, textShadow: `0 0 ${22 + Math.round(10 * beat3)}px ${COLOR.primary}, ${SHADOW(6)}` }}>{title}</div>
        {releaseLine ? <div style={{ marginTop: 12, color: COLOR.gold, fontSize: 24, fontFamily: "'Press Start 2P', monospace", textShadow: SHADOW(4), opacity: 0.94 }}>{releaseLine}</div> : null}
      </div>
    </AbsoluteFill>
  );
};
