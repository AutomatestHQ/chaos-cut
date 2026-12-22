// End card = the LAST thing in the timeline, AFTER the final voice/video frame. No captions, no presenter audio over it.
// Uses AnimatedStudioBg (zero static frozen stills) + soft radial contrast vignette + optional keyed stinger + centered lockup.
import React from "react";
import { AbsoluteFill, OffthreadVideo, interpolate, spring, staticFile, useCurrentFrame } from "remotion";
import { COLOR, FPS, KIT, SHADOW } from "./theme";
import { AR_FONT, LATIN_DISPLAY, LATIN_FONT, LATIN_UI } from "./fonts";
import { AnimatedStudioBg } from "./AnimatedStudioBg";

export const EndCard: React.FC<{ plate?: { top: number; height: number }; stingerScale?: number; ctaQuestion?: string }> = ({ plate = { top: 660, height: 140 }, stingerScale = 0.92, ctaQuestion }) => {
  const frame = useCurrentFrame();
  const s = spring({ frame, fps: FPS, config: { damping: 12, stiffness: 200 } });
  const cta = spring({ frame: Math.max(0, frame - 4), fps: FPS, config: { damping: 13, stiffness: 190 } });
  const credit = spring({ frame: Math.max(0, frame - 8), fps: FPS, config: { damping: 14, stiffness: 180 } });
  const loopPulse = 1 + 0.03 * Math.sin((frame / FPS) * Math.PI * 3);
  const barGlow = interpolate(frame, [0, 35], [-120, 792], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const question = (ctaQuestion ?? KIT.brand.ctaQuestion ?? "").trim();
  return (
    <AbsoluteFill style={{ backgroundColor: "#0B1124" }}>
      <AbsoluteFill style={{ filter: "brightness(0.88) saturate(1.18) contrast(1.08)" }}>
        <AnimatedStudioBg src={KIT.assets?.outroBackdrop} baseOpacity={0.58} maxZoom={1.04} />
      </AbsoluteFill>
      <AbsoluteFill style={{ background: "radial-gradient(ellipse 84% 44% at 50% 45%, rgba(250,204,21,0.14) 0%, rgba(15,23,42,0.72) 48%, rgba(6,10,22,0.94) 100%)" }} />
      {KIT.assets?.introStingerKeyed ? (
        <OffthreadVideo src={staticFile(KIT.assets.introStingerKeyed)} muted
          style={{ position: "absolute", inset: 0, width: 1080, height: 1920, mixBlendMode: "screen", transform: `scale(${stingerScale})`, transformOrigin: "50% 50%" }} />
      ) : null}
      <div style={{ position: "absolute", left: 144, width: 792, top: plate.top, textAlign: "center", opacity: Math.max(0.88, s), transform: `scale(${0.92 + 0.08 * s})` }}>
        <div style={{ position: "relative", color: COLOR.primary, fontSize: 64, fontFamily: LATIN_DISPLAY, letterSpacing: 3, textShadow: `0 0 24px ${COLOR.primary}, ${SHADOW(6)}` }}>{KIT.brand.shortName}</div>
        <div style={{ position: "relative", margin: "18px auto 12px", width: 420, height: 5, borderRadius: 3, backgroundColor: "rgba(255,255,255,0.18)", overflow: "hidden" }}>
          <div style={{ position: "absolute", left: barGlow, top: 0, width: 140, height: 5, background: `linear-gradient(90deg, transparent, ${COLOR.gold}, ${COLOR.primary}, transparent)` }} />
        </div>
        <div style={{ color: COLOR.gold, fontSize: 38, fontFamily: LATIN_FONT, fontWeight: 700, textShadow: SHADOW(4) }}>{KIT.brand.name}</div>
      </div>
      {question ? (
        <div dir="rtl" lang="ar" style={{ position: "absolute", left: 144, width: 792, top: plate.top + plate.height + 100, display: "flex", justifyContent: "center", opacity: cta, transform: `scale(${loopPulse})` }}>
          <div style={{ display: "inline-flex", alignItems: "center", gap: 14, padding: "12px 26px", backgroundColor: "rgba(15,23,42,0.92)", border: `2px solid ${COLOR.gold}`, boxShadow: `4px 4px 0 ${COLOR.shadow}`, color: COLOR.text, fontSize: 32, fontFamily: AR_FONT, fontWeight: 700 }}>
            <span>{question}</span>
            <bdi dir="ltr" style={{ color: COLOR.gold, fontFamily: LATIN_UI, margin: "0 12px" }}>↺</bdi>
          </div>
        </div>
      ) : null}
      <div style={{ position: "absolute", left: 144, width: 792, top: plate.top + plate.height + 210, textAlign: "center", fontFamily: LATIN_FONT, fontWeight: 700,
        fontSize: 42, color: COLOR.gold, textShadow: `4px 4px 0 ${COLOR.shadow}, -2px -2px 0 ${COLOR.shadow}`, opacity: credit, transform: `translateY(${(1 - credit) * 14}px)` }}>{KIT.brand.creatorCredit}</div>
    </AbsoluteFill>
  );
};
