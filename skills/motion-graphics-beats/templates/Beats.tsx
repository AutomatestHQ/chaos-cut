// Motion-graphics beat templates (REVAMP 2026-12-11), from the measured prototype in references/house/revamp-quality-findings.md 8.6.
// Copy next to the remotion-vertical-short templates (it imports ./theme and ./fonts). Brand-agnostic: colours, fonts and
// safe zones come from brand-kit.json via theme.ts; SFX paths are props (use your own retro-sfx-synth kit).
// Fixes vs the prototype: kinetic words dock in the callout band (DOCK, above the shoulders) on a caption plate instead of
// y 1180-1300 over the chest logo; the hidden duplicate word layer in beat 3 is gone (one layer per word).
import React from "react";
import { AbsoluteFill, Audio, Sequence, interpolate, random, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { COLOR, DOCK, EMPH, SAFE_BOX, SAFE_W, SHADOW, W, H } from "./theme";
import { AR_FONT, LATIN_DISPLAY } from "./fonts";

const ACCENT = EMPH.hot ?? COLOR.primary;

// Spring punch-in on a speech beat: 1.00 -> 1 + amount and back; origin at the eyes. One effect per beat, never on the face itself.
export const PunchIn: React.FC<{ at: number; amount?: number; holdFrames?: number; originY?: string; children: React.ReactNode }> = ({ at, amount = 0.08, holdFrames = 40, originY = "28%", children }) => {
  const f = useCurrentFrame(); const { fps } = useVideoConfig();
  const s = spring({ frame: f - at, fps, config: { damping: 14, stiffness: 180, mass: 0.6 } });
  const out = spring({ frame: f - (at + holdFrames), fps, config: { damping: 200 } });
  return <AbsoluteFill style={{ transform: `scale(${1 + amount * s - amount * out})`, transformOrigin: `50% ${originY}` }}>{children}</AbsoluteFill>;
};

// Impact shake: 10 frames, exponential decay, seeded (deterministic across renders).
export const Shake: React.FC<{ at: number; amp?: number; children: React.ReactNode }> = ({ at, amp = 18, children }) => {
  const t = useCurrentFrame() - at; const a = t >= 0 && t < 10 ? amp * Math.exp(-t / 3) : 0;
  const x = (random(`x${t}`) - 0.5) * 2 * a, y = (random(`y${t}`) - 0.5) * 2 * a;
  return <AbsoluteFill style={{ transform: `translate(${x}px, ${y}px)` }}>{children}</AbsoluteFill>;
};

// Caption plate in the callout dock: keeps words off the face band and off the chest logo, inside the safe zones.
const DockPlate: React.FC<{ children: React.ReactNode; opacity?: number }> = ({ children, opacity = 1 }) => (
  <div style={{ position: "absolute", left: SAFE_BOX.left, width: SAFE_W, top: DOCK.top, height: DOCK.bottom - DOCK.top, display: "flex", alignItems: "center", justifyContent: "center",
    background: `${COLOR.bg}CC`, borderRadius: 18, opacity }}>{children}</div>
);

// Kinetic word pop on a stressed word (overshoot + accent glow flash). Arabic stays one isolated RTL run (connected glyphs).
export const KineticWord: React.FC<{ text: string; at: number; size?: number; color?: string; dir?: "rtl" | "ltr" }> = ({ text, at, size = 120, color = COLOR.text, dir = "rtl" }) => {
  const f = useCurrentFrame(); const { fps } = useVideoConfig();
  const s = spring({ frame: f - at, fps, config: { damping: 9, stiffness: 220, mass: 0.5 } });
  const flash = interpolate(f - at, [0, 3, 8], [1, 1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  return <DockPlate opacity={Math.min(1, s * 1.5)}><span style={{ direction: dir, unicodeBidi: "isolate", fontFamily: dir === "rtl" ? AR_FONT : LATIN_DISPLAY, fontSize: size, fontWeight: 800, color,
    transform: `scale(${s}) rotate(${(1 - s) * -6}deg)`, textShadow: `0 0 ${24 * flash}px ${ACCENT}, ${SHADOW(6)}` }}>{text}</span></DockPlate>;
};

// Staggered per-word phrase (8 frames apart), 1 highlighted word; ONE layer per word (no hidden duplicate layer).
export const PhrasePop: React.FC<{ words: string[]; hot?: number; stagger?: number; size?: number; dir?: "rtl" | "ltr" }> = ({ words, hot = -1, stagger = 8, size = 96, dir = "rtl" }) => {
  const f = useCurrentFrame(); const { fps } = useVideoConfig();
  return <DockPlate><div style={{ display: "flex", flexDirection: dir === "rtl" ? "row-reverse" : "row", justifyContent: "center", gap: 22, flexWrap: "wrap", direction: dir }}>
    {words.map((w, i) => { const s = spring({ frame: f - i * stagger, fps, config: { damping: 10, stiffness: 200, mass: 0.5 } });
      return <span key={`${i}-${w}`} style={{ fontFamily: dir === "rtl" ? AR_FONT : LATIN_DISPLAY, fontSize: size, fontWeight: 800, color: i === hot ? ACCENT : COLOR.text, unicodeBidi: "isolate", display: "inline-block",
        transform: `translateY(${(1 - s) * 60}px) scale(${0.6 + 0.4 * s})`, opacity: s, textShadow: SHADOW(6) }}>{w}</span>; })}
  </div></DockPlate>;
};

// 8-bit pixel dissolve for topic shifts: 12x22 grid, seeded order, ~10 frames. Full-frame, so keep it short and off the payoff.
export const PixelDissolve: React.FC<{ len?: number; reverse?: boolean; cols?: number; rows?: number }> = ({ len = 10, reverse, cols = 12, rows = 22 }) => {
  const p = useCurrentFrame() / len; const cw = W / cols, rh = H / rows; const cells = [];
  for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
    const th = random(`c${r}-${c}`); if (reverse ? th > p : th < p)
      cells.push(<div key={`${r}-${c}`} style={{ position: "absolute", left: c * cw, top: r * rh, width: cw + 1, height: rh + 1, background: (r + c) % 7 === 0 ? ACCENT : COLOR.bg }} />);
  }
  return <AbsoluteFill>{cells}</AbsoluteFill>;
};

// Optional SFX on a beat (self-synthesised kit only; ducked under the voice in the mix).
export const BeatSfx: React.FC<{ at: number; src?: string; volume?: number }> = ({ at, src, volume = 0.4 }) =>
  src ? <Sequence from={at}><Audio src={staticFile(src)} volume={volume} /></Sequence> : null;

// Seek-safe kinetic prop pop / burst (no CSS transitions; register matching box in storyboard.shots[].beats).
export const PropPop: React.FC<{ label: string; at: number; x?: number; y?: number; w?: number; h?: number; color?: string }> = ({ label, at, x = SAFE_BOX.left, y = DOCK.top, w = SAFE_W, h = DOCK.bottom - DOCK.top, color = ACCENT }) => {
  const f = useCurrentFrame(); const { fps } = useVideoConfig();
  const s = spring({ frame: Math.max(0, f - at), fps, config: { damping: 11, stiffness: 230, mass: 0.55 } });
  const ring = interpolate(f - at, [0, 12], [0.6, 1.35], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const ringOp = interpolate(f - at, [0, 4, 12], [0, 0.85, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  if (f < at) return null;
  return (
    <div style={{ position: "absolute", left: x, top: y, width: w, height: h, display: "flex", alignItems: "center", justifyContent: "center", pointerEvents: "none" }}>
      <div style={{ position: "absolute", width: Math.min(w, h) * 0.9, height: Math.min(w, h) * 0.9, borderRadius: "50%", border: `4px solid ${color}`, opacity: ringOp, transform: `scale(${ring})` }} />
      <div style={{ padding: "12px 24px", backgroundColor: `${COLOR.bg}E6`, border: `3px solid ${color}`, boxShadow: `6px 6px 0 ${COLOR.shadow}`, color: COLOR.text, fontFamily: LATIN_DISPLAY, fontSize: 44, transform: `scale(${0.65 + 0.35 * s})`, opacity: Math.min(1, s * 1.4) }}>{label}</div>
    </div>
  );
};

// Seek-safe animated stat / counter / timeline badge (register matching box as kind "stat_badge" or "timeline_card").
export const StatBadge: React.FC<{ value: number; unit?: string; caption: string; at: number; durFrames?: number; x?: number; y?: number; w?: number; h?: number; color?: string }> = ({ value, unit = "", caption, at, durFrames = 24, x = SAFE_BOX.left, y = DOCK.top, w = SAFE_W, h = DOCK.bottom - DOCK.top, color = COLOR.gold }) => {
  const f = useCurrentFrame(); const { fps } = useVideoConfig();
  const s = spring({ frame: Math.max(0, f - at), fps, config: { damping: 14, stiffness: 200 } });
  const p = interpolate(f - at, [0, Math.max(1, durFrames)], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  if (f < at) return null;
  return (
    <div style={{ position: "absolute", left: x, top: y, width: w, height: h, display: "flex", alignItems: "center", justifyContent: "center", pointerEvents: "none" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 18, padding: "12px 26px", backgroundColor: `${COLOR.bg}EC`, border: `3px solid ${color}`, boxShadow: `6px 6px 0 ${COLOR.shadow}`, opacity: s, transform: `translateY(${(1 - s) * 20}px)` }}>
        <span style={{ fontFamily: LATIN_DISPLAY, fontSize: 58, color, textShadow: SHADOW(4) }}>{Math.round(value * p)}{unit}</span>
        <span dir="rtl" style={{ unicodeBidi: "isolate", fontFamily: AR_FONT, fontSize: 30, fontWeight: 700, color: COLOR.text }}>{caption}</span>
      </div>
    </div>
  );
};

// Seek-safe myth-bust / stamp card (register matching box in storyboard.shots[].beats).
export const StampCard: React.FC<{ text: string; at: number; x?: number; y?: number; w?: number; h?: number; color?: string }> = ({ text, at, x = SAFE_BOX.left, y = DOCK.top, w = SAFE_W, h = DOCK.bottom - DOCK.top, color = ACCENT }) => {
  const f = useCurrentFrame(); const { fps } = useVideoConfig();
  const slam = spring({ frame: Math.max(0, f - at), fps, config: { damping: 9, stiffness: 280, mass: 0.5 } });
  if (f < at) return null;
  return (
    <div style={{ position: "absolute", left: x, top: y, width: w, height: h, display: "flex", alignItems: "center", justifyContent: "center", pointerEvents: "none" }}>
      <div dir="rtl" style={{ unicodeBidi: "isolate", padding: "10px 28px", border: `5px solid ${color}`, backgroundColor: `${COLOR.bg}E6`, color, fontFamily: AR_FONT, fontSize: 42, fontWeight: 800, boxShadow: `6px 6px 0 ${COLOR.shadow}`, transform: `scale(${1.6 - 0.6 * slam}) rotate(-4deg)`, opacity: Math.min(1, slam * 1.6) }}>{text}</div>
    </div>
  );
};

// Caption-safe split seam divider: sits inside SAFE_BOX strictly above the caption band; register box as kind "divider".
export const SplitSeamDivider: React.FC<{ top: number; height?: number; color?: string }> = ({ top, height = 8, color = COLOR.primary }) => {
  const f = useCurrentFrame();
  const sweepX = interpolate(f % 45, [0, 44], [-220, SAFE_W + 60], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  return (
    <div style={{ position: "absolute", left: SAFE_BOX.left, width: SAFE_W, top, height, backgroundColor: color, overflow: "hidden", boxShadow: `0 2px 0 ${COLOR.shadow}` }}>
      <div style={{ position: "absolute", left: sweepX, top: 0, width: 180, height, background: `linear-gradient(90deg, transparent, ${COLOR.gold}, #FFFFFF, transparent)` }} />
    </div>
  );
};
