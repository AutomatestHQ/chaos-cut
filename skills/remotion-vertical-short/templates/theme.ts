// Brand-agnostic theme: everything comes from remotion/public/brand/brand-kit.json (see brand-kit-manifest/templates/brand-kit.example.json).
// Geometry (safe box, face zone, dock, caption and sprite boxes) lives in layout.ts, the one source shared with the QA exports.
import kit from "../public/brand/brand-kit.json";
import house from "../public/brand/house-standards.json";   // copied from shared/house-standards.json by render_short.sh: the ONE safe-zone source
import { geometry } from "./layout.ts";
export const KIT = kit as any;
export const G = geometry(KIT, house as any);
export const FPS: number = G.fps;
export const W: number = G.W;
export const H: number = G.H;
export const COLOR = KIT.colors;
export const EMPH = KIT.colors.emphasis as Record<string, string>; // hot / bad / good / info -> storyboard picks the key per word
// Safe zones come from house safe_zones_1080x1920, scaled to the kit size. Keep ALL text, HUD, character inside SAFE_BOX.
export const SAFE_BOX = G.safe;
export const SAFE_W = SAFE_BOX.right - SAFE_BOX.left;
export const SIDE_PAD: number = G.L.sidePad;   // design text margin inside the safe box
export const f = (sec: number) => Math.floor(sec * FPS + 1e-6);   // house motion.time_quantise: floor to the frame, never round up (same as layout.ts frames)
export const SHADOW = (px = 5) => `${px}px ${px}px 0 ${COLOR.shadow}, -2px -2px 0 ${COLOR.shadow}`; // hard pixel shadow = legibility on any shot
// Presenter-shot layout (MEASURE the eyes-to-mouth band per take and layout and set brand-kit.layoutPx.faceZone; the default passes or fails the wrong things).
export const FACE_ZONE = G.L.faceZone;
export const DOCK = G.L.calloutDock;
export const SPRITE_SIDE_PAD: number = G.L.spriteSidePad;
export const SPLIT = G.L.splitPanel;
