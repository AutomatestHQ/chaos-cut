// Pixel transformation intro, ported from the retro "Control" v4 render (retro-studio/remotion/src/revamp-proto/RerenderV4.tsx: PixelWipe, ColdOpen, KWord).
// Sequence at 30 fps: spring punch-in + decaying shake on the A-roll (hook word pops) -> 12-frame stepped 8-bit pixel dissolve that never covers
// the face -> hard cut to a typed retro title card with a sprite pop -> (outside this file) the same dissolve in reverse into the main plate.
// Every number is the v4 number; only text, colours, fonts, plate and sprite became props. All motion is frame-driven (useCurrentFrame, spring):
// no CSS transitions, no blur, no resampling of the picture. Arabic stays one isolated RTL run so its letters connect.
import React from "react";
import { AbsoluteFill, Img, Sequence, interpolate, random, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { Box, V4_ACCENT, V4_GRID, V4_INK, V4_LEN_FRAMES, WipeParams, glitchOn, keepoutBox, typedChars, wipeCells } from "./pixel_math";

export type Colors = { ink: string; accent: string; cyan: string; gold: string; text: string; shadow: string };
export const V4_COLORS: Colors = { ink: V4_INK, accent: V4_ACCENT, cyan: "#38BDF8", gold: "#FFD23F", text: "#fff", shadow: "#000" };
export const COLD_OPEN_FRAMES = 96;          // main plate starts here
export const COLD_SEQUENCE_FRAMES = 102;     // the intro sequence runs 6 frames under the reverse dissolve
export const DISSOLVE_AT = 40;               // dissolve starts, plate keeps playing underneath
export const TITLE_CARD_AT = 52;             // hard cut to the title card
export const REVERSE_DISSOLVE_AT = 90;       // reverse dissolve into the main plate (COLD_OPEN_FRAMES - 6)

const sp = (f: number, fps: number, damping = 14) => spring({ frame: f, fps, config: { damping, stiffness: 180, mass: 0.6 } });

/** Stepped pixel dissolve. Put it inside a <Sequence> so useCurrentFrame() is the dissolve-local frame. `box`/`boxAt` is the face box to keep clear. */
export const PixelWipe: React.FC<{ len?: number; reverse?: boolean; box?: Box | null; boxAt?: (localFrame: number) => Box | null; colors?: Pick<Colors, "ink" | "accent">; grid?: WipeParams }> = ({
  len = V4_LEN_FRAMES, reverse = false, box, boxAt, colors = V4_COLORS, grid = V4_GRID }) => {
  const f = useCurrentFrame();
  const cells = wipeCells(f, len, reverse, boxAt ? boxAt(f) : box, grid);
  return <AbsoluteFill>{cells.map(({ r, c, kind }) => <div key={r + "-" + c} style={{ position: "absolute", left: c * grid.pitchX, top: r * grid.pitchY, width: grid.cellW, height: grid.cellH, background: kind === "accent" ? colors.accent : colors.ink }} />)}</AbsoluteFill>;
};

const KWord: React.FC<{ text: string; at: number; size: number; color: string; ltr?: boolean; y: number; end?: number; font: string; colors: Colors }> = ({ text, at, size, color, ltr, y, end = 9999, font, colors }) => {
  const f = useCurrentFrame(); const { fps } = useVideoConfig();
  const s = spring({ frame: f - at, fps, config: { damping: 9, stiffness: 220, mass: 0.5 } });
  const flash = interpolate(f - at, [0, 3, 8], [1, 1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  if (f < at || f >= end) return null;
  return <div dir={ltr ? "ltr" : "rtl"} style={{ position: "absolute", left: 60, width: 876, top: y, textAlign: "center", unicodeBidi: "isolate", fontFamily: font, fontSize: size, fontWeight: 800, color,
    transform: `scale(${s}) rotate(${(1 - s) * -6}deg)`, opacity: Math.min(1, s * 1.5), textShadow: `0 0 ${24 * flash}px ${colors.accent}, 6px 6px 0 ${colors.shadow}, -2px -2px 0 ${colors.shadow}` }}>{text}</div>;
};

export type PixelTransformIntroProps = {
  plate: React.ReactNode;                           // the A-roll under the punch-in (v4: <OffthreadVideo muted startFrom={560} src=... />)
  keepoutAt?: (frame: number) => Box | null;        // raw face box of the plate at sequence frame f (frame pixels, before the punch-in zoom)
  titleBg?: string;                                 // staticFile() path of the title-card backdrop, shown at 35 %
  title: string;                                    // v4: "CONTROL"
  typedLine: string;                                // v4: "THE BUILDING > ENEMY"
  arabicLine?: string;                              // v4: the yellow Arabic line under the typed text
  hookWord?: string;                                // Arabic word that pops over the plate before the title word
  brandWord?: string;                               // Latin word that follows it, in the accent colour
  sprite?: { frames: string[]; popAt?: number };    // staticFile() paths; cycled every 5 frames. REQUIRED in retro videos (pixel companion), optional elsewhere
  fonts: { ar: string; en: string };
  colors?: Colors;
};

export const PixelTransformIntro: React.FC<PixelTransformIntroProps> = ({ plate, keepoutAt, titleBg, title, typedLine, arabicLine, hookWord, brandWord, sprite, fonts, colors = V4_COLORS }) => {
  const f = useCurrentFrame(); const { fps } = useVideoConfig();
  const pin = spring({ frame: f - 6, fps, config: { damping: 14, stiffness: 180, mass: 0.6 } }); const scale = 1 + 0.06 * pin;
  const st = f - 22; const amp = st >= 0 && st < 10 ? 18 * Math.exp(-st / 3) : 0;
  const dx = (random(`cx${f}`) - 0.5) * 2 * amp, dy = (random(`cy${f}`) - 0.5) * 2 * amp;
  const typed = typedLine.slice(0, typedChars(f));
  const s2 = sp(f - 62, fps, 12);
  const spriteFrame = sprite ? sprite.frames[Math.floor(f / 5) % sprite.frames.length] : null;
  return <AbsoluteFill style={{ background: colors.ink }}>
    {f < TITLE_CARD_AT && <AbsoluteFill style={{ transform: `translate(${dx}px,${dy}px)` }}>
      <AbsoluteFill style={{ transform: `scale(${scale})`, transformOrigin: "50% 22%" }}>{plate}</AbsoluteFill>
      {hookWord && <KWord text={hookWord} at={6} size={104} end={22} color={colors.text} y={1388} font={fonts.ar} colors={colors} />}
      {brandWord && <KWord text={brandWord} at={22} size={60} ltr color={colors.accent} y={1404} font={fonts.en} colors={colors} />}
    </AbsoluteFill>}
    {f >= DISSOLVE_AT && f < TITLE_CARD_AT && (() => {
      const box = keepoutBox(keepoutAt ? keepoutAt(f) : null, scale, 540, 422, 12);
      return <Sequence from={DISSOLVE_AT} layout="none"><PixelWipe len={V4_LEN_FRAMES} box={box} colors={colors} /></Sequence>;
    })()}
    {f >= TITLE_CARD_AT && <AbsoluteFill>
      {titleBg && <Img src={staticFile(titleBg)} style={{ width: 1080, height: 1920, opacity: 0.35 }} />}
      <AbsoluteFill style={{ backgroundImage: "repeating-linear-gradient(0deg, rgba(255,255,255,0.05) 0 2px, transparent 2px 6px)" }} />
      <div style={{ position: "absolute", top: 600, left: 60, width: 876, textAlign: "center", fontFamily: fonts.en, fontSize: 104, color: colors.accent, textShadow: `6px 6px 0 ${colors.shadow}, ${glitchOn(f) ? -8 : 0}px 0 0 ${colors.cyan}` }}>{title}</div>
      <div style={{ position: "absolute", top: 760, left: 60, width: 876, textAlign: "center", fontFamily: fonts.en, fontSize: 38, color: colors.cyan, lineHeight: 1.5 }}>{typed}<span style={{ opacity: f % 10 < 5 ? 1 : 0 }}>_</span></div>
      {arabicLine && <div dir="rtl" style={{ position: "absolute", top: 880, left: 60, width: 876, textAlign: "center", fontFamily: fonts.ar, fontSize: 104, fontWeight: 800, color: colors.gold, opacity: s2, transform: `scale(${0.8 + 0.2 * s2})`, textShadow: `5px 5px 0 ${colors.shadow}` }}>{arabicLine}</div>}
      {spriteFrame && <Img src={staticFile(spriteFrame)} style={{ position: "absolute", left: 440, top: 1090, width: 200, imageRendering: "pixelated", transform: `scale(${sp(f - (sprite?.popAt ?? 56), fps, 9)})`, transformOrigin: "50% 100%", filter: `drop-shadow(5px 5px 0 ${colors.shadow})` }} />}
    </AbsoluteFill>}
  </AbsoluteFill>;
};

/** The reverse dissolve into the main plate (v4: 12 frames starting 6 frames before the plate). Mount it in the root composition. */
export const PixelDissolveIn: React.FC<{ boxAt?: (localFrame: number) => Box | null; colors?: Colors }> = ({ boxAt, colors = V4_COLORS }) =>
  <Sequence from={REVERSE_DISSOLVE_AT} durationInFrames={V4_LEN_FRAMES}><PixelWipe len={V4_LEN_FRAMES} reverse boxAt={boxAt} colors={colors} /></Sequence>;
