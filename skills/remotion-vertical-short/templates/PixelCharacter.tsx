// Mascot / pixel presenter: transparent sprites from brand-kit.assets.character.states ("pop") or .cycles ("animated").
// Sits bottom-left INSIDE the safe box. Its box (incl. bob and shadow) is layout.ts spriteBox: the same box export_overlays.ts hands to the
// face keep-out gate.
// Motion rule (owner 2026-12-12, house shorts_formula.sprite_motion): mode "pop" = pop in, hold ONE still pose (subtle bob only), pop out;
// mode "animated" = a real cycle with >= min_unique_frames distinct drawings. A 2-frame alternation (A-B-A-B) is banned: it looks bad.
// An invalid mode or cycle throws, so the render stops instead of shipping the banned look. One SpriteTrack per contiguous run of shots
// that carry `pixel`, so a persistent sprite never re-pops between shots.
import React from "react";
import { Img, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { COLOR, G, KIT } from "./theme";
import house from "../public/brand/house-standards.json";
import { spriteBox } from "./layout.ts";
import { frameAt, popScale, specOf, spriteRules, validateSprite, type SpriteMotionSpec } from "./spriteMotion.ts";

export const SpriteTrack: React.FC<{ shots: { pixel?: string; pixelMotion?: SpriteMotionSpec }[]; holdFrames: number; corner?: "left" | "right" }> = ({ shots, holdFrames, corner = "left" }) => {
  const frame = useCurrentFrame(), { fps } = useVideoConfig(), s = G.L.sprite, box = spriteBox(G, corner);
  const rulesFromHouse = spriteRules(house);
  const specs = shots.map((sh) => specOf(sh, rulesFromHouse));
  const bad = specs.flatMap((sp, i) => validateSprite(sp, rulesFromHouse, holdFrames, fps).map((m) => `shot ${i + 1} of the sprite run: ${m}`));
  const modes = new Set(specs.map((sp) => sp.mode));
  if (modes.size > 1) bad.push(`one sprite appearance mixes modes ${[...modes].join(" and ")}; split it with a gap so each appearance has one mode`);
  if (bad.length) throw new Error("PixelCharacter: " + bad.join("; "));
  // which shot of the run is on screen, and the frame shown
  const ch = KIT.assets.character;
  const lens = shots.map((sh: any) => Math.max(1, Math.floor(sh.to * fps + 1e-6) - Math.floor(sh.from * fps + 1e-6)));
  let idx = 0, start = 0;
  while (idx < lens.length - 1 && frame >= start + lens[idx]) { start += lens[idx]; idx++; }
  const spec = specs[idx];
  const name = frameAt(spec, frame, holdFrames, fps, rulesFromHouse);
  const file = spec.mode === "animated" ? `${ch.dir}/${(typeof ch.cycles?.[name] === "string" ? ch.cycles[name] : undefined) ?? ch.states?.[name] ?? name}` : `${ch.dir}/${ch.states[name] ?? ch.states.idle}`;
  const bob = Math.round(Math.sin((frame / fps) * Math.PI) * Math.min(2, s.bob));
  const scale = popScale(frame, holdFrames, rulesFromHouse);
  if (scale <= 0) return null;
  return (
    <div style={{ position: "absolute", left: box.x, top: box.y + s.bob + bob, width: s.size, height: s.size, backgroundColor: "rgba(17,17,17,0.88)",
      border: `${s.border}px solid ${COLOR.text}`, boxShadow: `${s.shadow}px ${s.shadow}px 0 ${COLOR.shadow}`, boxSizing: "border-box", display: "flex", alignItems: "flex-end", justifyContent: "center",
      overflow: "hidden", transform: `scale(${scale})`, transformOrigin: corner === "right" ? "bottom right" : "bottom left" }}>
      <Img src={staticFile(file)} style={{ width: s.size - 10, height: s.size - 10, imageRendering: "pixelated", objectFit: "contain" }} />
    </div>
  );
};

// Back-compatible single-shot sprite: one state held for `holdFrames` (default: no exit pop when the length is unknown).
export const PixelCharacter: React.FC<{ state: string; mode?: "pop" | "animated"; frames?: string[]; cycleFps?: number; loop?: boolean; holdFrames?: number; corner?: "left" | "right" }> =
  ({ state, mode, frames, cycleFps, loop, holdFrames, corner = "left" }) =>
    <SpriteTrack shots={[{ pixel: state, pixelMotion: { mode, state, frames, cycleFps, loop } }]} holdFrames={holdFrames ?? 1e9} corner={corner} />;
