// One continuous camera move over one board of items (photos or generated cards), with stamps and number roll-ups that land on a
// chosen frame (the frame of the spoken word, from words.json). Own code; the method is documented in SKILL.md.
// Typed text lives in SCREEN space inside the house safe box, never on the board, so a camera move can never push it into the platform UI.
import React from "react";
import { AbsoluteFill, Img, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { CamKey, cameraAt, clamp01, easeOutExpo } from "./cameraMath";
import { TITLE_FONT as HANDJET, ensureTitleFont as ensureHandjet } from "./brandFont";
import house from "../public/brand/house-standards.json"; // copied from shared/house-standards.json

export interface BoardItem { id: string; x: number; y: number; w: number; h: number; rot?: number; src?: string; label?: string; tint?: string }
/** A hit lands on `frame`. fx/fy place it inside the safe box (0..1). */
export interface Hit { frame: number; kind: "stamp" | "number"; text?: string; to?: number; fx: number; fy: number; color?: string }
export interface Hero { from: number; to: number; id: string }
// a type alias (not an interface) so it satisfies Remotion's Record<string, unknown> props constraint
export type BoardProps = { items: BoardItem[]; camera: CamKey[]; hits: Hit[]; heroes: Hero[]; plate?: string };

const Card: React.FC<{ it: BoardItem; dim: number }> = ({ it, dim }) => (
  <div style={{ position: "absolute", left: it.x - it.w / 2, top: it.y - it.h / 2, width: it.w, height: it.h, transform: `rotate(${it.rot ?? 0}deg)`, opacity: dim,
    boxShadow: "0 18px 40px rgba(0,0,0,.55)", background: it.tint ?? "#2a2a4a", border: "10px solid #F4F1DE", boxSizing: "border-box", overflow: "hidden" }}>
    {it.src ? <Img src={staticFile(it.src)} style={{ width: "100%", height: "100%", objectFit: "cover" }} /> : (
      <div style={{ width: "100%", height: "100%", display: "flex", alignItems: "flex-end", padding: 24, fontFamily: HANDJET, fontWeight: 700, fontSize: 72, color: "#F4F1DE",
        background: `linear-gradient(135deg, ${it.tint ?? "#2a2a4a"}, #0b0b1a)` }}>{it.label}</div>
    )}
  </div>
);

const HitView: React.FC<{ h: Hit; box: { left: number; top: number; w: number; h: number } }> = ({ h, box }) => {
  const frame = useCurrentFrame();
  const t = frame - h.frame;
  if (t < 0) return null;
  const x = box.left + h.fx * box.w, y = box.top + h.fy * box.h;
  const base: React.CSSProperties = { position: "absolute", left: x, top: y, transform: "translate(-50%, -50%)", fontFamily: HANDJET, fontWeight: 800, color: h.color ?? "#FFD23F",
    textShadow: "6px 6px 0 #1B1B3A", whiteSpace: "pre", lineHeight: 1 };
  if (h.kind === "stamp") {
    const p = easeOutExpo(t / 6);
    const shake = t < 6 ? Math.sin(t * 2.4) * (6 - t) : 0;
    return <div style={{ ...base, fontSize: 170, transform: `translate(-50%, -50%) rotate(-6deg) scale(${1 + (1 - p) * 1.2}) translateX(${shake}px)`, opacity: clamp01(p * 2), border: "10px solid " + (h.color ?? "#FFD23F"), padding: "8px 28px" }}>{h.text}</div>;
  }
  const v = Math.round((h.to ?? 0) * easeOutExpo(t / 24));
  return <div style={{ ...base, fontSize: 260, opacity: clamp01(t / 4) }}>{v}</div>;
};

export const CameraBoard: React.FC<BoardProps> = ({ items, camera, hits, heroes, plate = "#14142B" }) => {
  ensureHandjet();
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const z = (house as any).safe_zones_1080x1920 as { top: number; bottom: number; right: number; left: number };
  const box = { left: z.left + 64, top: z.top, w: width - z.right - z.left - 128, h: height - z.bottom - z.top };
  const cam = cameraAt(camera, frame);
  const hero = heroes.find((h) => frame >= h.from && frame < h.to)?.id; // the spotlight: one hero per moment
  return (
    <AbsoluteFill style={{ background: plate, overflow: "hidden" }}>
      <div style={{ position: "absolute", left: 0, top: 0, transformOrigin: "0 0", transform: `translate(${width / 2}px, ${height / 2}px) scale(${cam.zoom}) translate(${-cam.x}px, ${-cam.y}px)` }}>
        {items.map((it) => <Card key={it.id} it={it} dim={hero === undefined || hero === it.id ? 1 : 0.4} />)}
      </div>
      {hits.map((h, i) => <HitView key={i} h={h} box={box} />)}
    </AbsoluteFill>
  );
};
