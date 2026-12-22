// ONE geometry source for the composition AND the QA exports (overlays.json, captions.json, plan.json).
// Pure module: only spriteMotion.ts (also import-free) is imported, no JSX, runs under node --experimental-strip-types (export_overlays.ts) and inside the Remotion bundle.
// Every box the components draw is computed here, so the exported boxes are the boxes that render (never typed by hand).
export interface Box { x: number; y: number; w: number; h: number }
export type OverlayKind = "caption" | "sprite" | "callout" | "prop_pop" | "stat_badge" | "timeline_card" | "divider" | "stamp" | "end_card" | "cta";
export interface Overlay extends Box { id: string; kind: OverlayKind; t0: number; t1: number; mode?: string }
export interface Callout { title: string; sub?: string; svg?: string; iconBg?: string; t0: number; t1: number; placement?: "below" | "above"; besideSprite?: boolean }
// Episode Short.tsx compositions drawing custom beats/dividers must register matching boxes here so export_overlays.ts tracks collisions & safe zones.
export interface MotionBeat {
  id?: string; kind: Exclude<OverlayKind, "caption" | "sprite">;
  t0: number; t1: number;
  x?: number; y?: number; w?: number; h?: number;
  placement?: "below" | "above"; besideSprite?: boolean; title?: string; sub?: string;
}
import { appearances, frameAt, specOf, spriteRules, validateSprite, type SpriteMotionSpec, type SpriteRules } from "./spriteMotion.ts";
export { appearances };
export type { SpriteMotionSpec };
export interface Shot {
  from: number; to: number;                       // seconds on the presenter (edited) timeline
  layout: "presenter" | "split" | "broll" | "endcard";
  src?: string; alpha?: string; trimBefore?: boolean; zoom?: [number, number];   // presenter take + its matte (same frames) for the alpha pass
  broll?: string; brollFrames?: string; pixel?: string; pixelMotion?: SpriteMotionSpec; pixelCorner?: "left" | "right"; callouts?: Callout[]; beats?: MotionBeat[];
}
export interface Storyboard {
  cold_frames: number; overlap_frames: number; speech_frames: number; outro_frames: number;
  title: string; badge?: string; hook_text_frame0: string; cta_question?: string;
  groups: [number, number][]; shots: Shot[]; sfx: [number, string, number][]; sfx_durations?: Record<string, number>; duck: [number, number][];
  custom_overlays?: MotionBeat[];
}
export const END_CARD_DEFAULTS = { enterSettleS: 0.4, fadeOutS: 0.3 };
export interface WordLike { word: string; start: number; end: number; lang: "ar" | "en"; emph?: string }
export interface ChunkLike<T extends WordLike> { from: number; to: number; words: T[] }

// Layout defaults; a brand kit overrides any of them under layoutPx (measure faceZone per take and layout).
export const LAYOUT_DEFAULTS = {
  faceZone: { top: 210, bottom: 860 }, calloutDock: { top: 930, bottom: 1170 }, spriteSidePad: 22, sidePad: 0,
  splitPanel: { top: 0, bottom: 1060 },           // presenter panel of the top/bottom split (final-frame px); the clip sits below
  caption: { maxLines: 2, fontPx: 78, latinFontPx: 38, lineHeight: 1.25, padTop: 6, padBottom: 14, border: 4, shadow: 6, lift: 10, tailS: 0.45 },
  sprite: { top: 990, size: 230, bob: 4, border: 4, shadow: 6, bottomGap: 10 },
  callout: { height: 200 },
};

export interface Geometry {
  W: number; H: number; fps: number;
  safe: { left: number; right: number; top: number; bottom: number };
  L: typeof LAYOUT_DEFAULTS;
}
export function geometry(kit: any, house: any): Geometry {
  const W = kit.video.width, H = kit.video.height, z = house.safe_zones_1080x1920;
  const lp = kit.layoutPx ?? {};
  const L = { ...LAYOUT_DEFAULTS, ...lp,
    caption: { ...LAYOUT_DEFAULTS.caption, ...(lp.caption ?? {}) }, sprite: { ...LAYOUT_DEFAULTS.sprite, ...(lp.sprite ?? {}) },
    callout: { ...LAYOUT_DEFAULTS.callout, ...(lp.callout ?? {}) }, splitPanel: { ...LAYOUT_DEFAULTS.splitPanel, ...(lp.splitPanel ?? {}) },
    faceZone: { ...LAYOUT_DEFAULTS.faceZone, ...(lp.faceZone ?? {}) }, calloutDock: { ...LAYOUT_DEFAULTS.calloutDock, ...(lp.calloutDock ?? {}) } };
  const safe = { left: z.left * W / 1080, right: W - z.right * W / 1080, top: z.top * H / 1920, bottom: H - z.bottom * H / 1920 };
  return { W, H, fps: kit.video.fps, safe, L };
}
export const frames = (g: Geometry, sec: number) => Math.floor(sec * g.fps + 1e-6);   // house motion.time_quantise: floor to the frame

// Symmetric horizontal box centered on the frame midline (W / 2) while clearing the widest UI safe margin on both sides.
export function centerSafeBox(g: Geometry): { x: number; w: number } {
  const pad = Math.max(g.safe.left, g.W - g.safe.right, 64);
  return { x: pad, w: Math.max(200, g.W - 2 * pad) };
}

export function captionLayoutAt(shots: Shot[], timeSec: number): Shot["layout"] {
  const hit = shots.find((s) => timeSec >= s.from && timeSec < s.to);
  return hit?.layout === "split" ? "split" : "presenter";
}

// Per-chunk seam-sticky layout: keeps one consistent vertical anchor per phrase (no mid-phrase jumping
// and preserves caption_last_hold) while straddling the split seam whenever a split B-roll shot overlaps it.
export function captionLayoutForChunk(shots: Shot[], chunk: { from: number; to: number }): Shot["layout"] {
  return shots.some((s) => s.layout === "split" && Math.min(chunk.to, s.to) - Math.max(chunk.from, s.from) > 0.05)
    ? "split"
    : "presenter";
}

// The caption plate: on presenter shots sits lift px above safe bottom; on split shots straddles the splitPanel seam (splitPanel.bottom)
// so lower gameplay footage stays unobstructed while clearing faceZone.bottom.
export function captionBox(g: Geometry, layout: Shot["layout"] = "presenter"): Box {
  const c = g.L.caption, h = Math.ceil(c.maxLines * c.fontPx * c.lineHeight + c.padTop + c.padBottom + 2 * c.border + c.shadow);
  const { x, w } = centerSafeBox(g);
  if (layout === "split") {
    const seamY = Math.round(g.L.splitPanel.bottom - h / 2);
    const minY = g.L.faceZone.bottom + 8;
    const maxY = g.safe.bottom - c.lift - h;
    return { x, y: Math.max(minY, Math.min(maxY, seamY)), w, h };
  }
  const bottom = g.safe.bottom - c.lift;
  return { x, y: bottom - h, w, h };
}
// The mascot frame including its bob, border and hard shadow (PixelCharacter draws inside this box).
export function spriteBox(g: Geometry, corner: "left" | "right" = "left"): Box {
  const s = g.L.sprite, y = Math.min(s.top, g.safe.bottom - s.size - s.bottomGap);
  const { x } = centerSafeBox(g);
  const w = s.size + s.shadow;
  const h = s.size + 2 * s.bob + s.shadow;
  const leftX = Math.max(g.safe.left, Math.min(x, g.safe.left + 64));
  const rightX = Math.min(g.safe.right - w, Math.max(g.W - leftX - w, g.safe.left));
  return { x: corner === "right" ? rightX : leftX, y: y - s.bob, w, h };
}
export function spriteCornerForAppearance(shots: { from?: number; to?: number; pixel?: string; pixelCorner?: "left" | "right" }[], appearanceIdx: number): "left" | "right" {
  const explicit = shots[0]?.pixelCorner;
  if (explicit === "left" || explicit === "right") return explicit;
  return appearanceIdx % 2 === 0 ? "left" : "right";
}
export function sfxDurationFrames(name: string, fps: number, durationsSec?: Record<string, number>, minFrames = 90): number {
  const sec = durationsSec?.[name];
  if (typeof sec === "number" && sec > 0) return Math.max(minFrames, Math.ceil(sec * fps) + 4);
  return minFrames;
}
export function calloutBox(g: Geometry, c: Callout, layout: Shot["layout"] = "presenter"): Box {
  if (c.placement === "above") {
    const y = g.safe.top + 8;
    if (c.besideSprite) {
      const left = Math.max(g.safe.left, 64) + g.L.sprite.size + g.L.spriteSidePad;
      return { x: left, y, w: g.safe.right - left, h: g.L.callout.height };
    }
    const { x, w } = centerSafeBox(g);
    return { x, y, w, h: g.L.callout.height };
  }
  if (layout === "split") {
    const splitCap = captionBox(g, "split");
    const minTop = g.L.faceZone.bottom + 6;
    const availH = splitCap.y - 8 - minTop;
    const h = Math.min(g.L.callout.height, Math.max(116, availH));
    const y = minTop;
    if (c.besideSprite) {
      const left = Math.max(g.safe.left, 64) + g.L.sprite.size + g.L.spriteSidePad;
      return { x: left, y, w: g.safe.right - left, h };
    }
    const { x, w } = centerSafeBox(g);
    return { x, y, w, h };
  }
  const y = g.L.calloutDock.top;
  if (c.besideSprite) {
    const left = Math.max(g.safe.left, 64) + g.L.sprite.size + g.L.spriteSidePad;
    return { x: left, y, w: g.safe.right - left, h: g.L.callout.height };
  }
  const { x, w } = centerSafeBox(g);
  return { x, y, w, h: g.L.callout.height };
}
export function buildChunks<T extends WordLike>(words: T[], groups: [number, number][], total: number, tailS = LAYOUT_DEFAULTS.caption.tailS): ChunkLike<T>[] {
  return groups.map(([a, b], i) => {
    const next = groups[i + 1], end = words[b].end;
    const to = next ? Math.min(words[next[0]].start, end + tailS) : total;
    return { from: words[a].start, to: Math.max(to, end), words: words.slice(a, b + 1) };
  });
}
// Presenter timeline -> final timeline: the presenter Sequence starts overlap_frames before the cold open ends.
export const presenterStartFrame = (sb: Storyboard) => sb.cold_frames - sb.overlap_frames;
export const totalFrames = (sb: Storyboard) => sb.cold_frames + sb.speech_frames + sb.outro_frames;

export function exportOverlays(sb: Storyboard, words: WordLike[], g: Geometry): Overlay[] {
  const off = presenterStartFrame(sb) / g.fps, out: Overlay[] = [];
  const r = (v: number) => Math.round(v * 1000) / 1000;
  const maxT = sb.speech_frames / g.fps;
  buildChunks(words, sb.groups, maxT, g.L.caption.tailS).forEach((c, i) => {
    const endT = Math.min(c.to, maxT);
    const layout = captionLayoutForChunk(sb.shots, { from: c.from, to: endT });
    out.push({ id: "caption" + (i + 1), kind: "caption", ...captionBox(g, layout), t0: r(off + c.from), t1: r(off + endT) });
  });
  const shotSpriteCorner = new Map<Shot, "left" | "right">();
  appearances(sb.shots, g.fps).forEach((app, idx) => {
    const corner = spriteCornerForAppearance(app.shots, idx);
    app.shots.forEach((sh) => shotSpriteCorner.set(sh, corner));
  });
  sb.shots.forEach((s, i) => {
    const t0 = r(off + frames(g, s.from) / g.fps), t1 = r(off + frames(g, s.to) / g.fps);
    if (s.pixel) out.push({ id: "sprite_shot" + (i + 1), kind: "sprite", mode: s.pixelMotion?.mode ?? "pop", ...spriteBox(g, shotSpriteCorner.get(s) ?? "left"), t0, t1 });
    (s.callouts ?? []).forEach((c, j) => out.push({ id: "callout_shot" + (i + 1) + "_" + (j + 1), kind: "callout", ...calloutBox(g, c, s.layout), t0: r(off + c.t0), t1: r(off + c.t1) }));
    (s.beats ?? []).forEach((b, j) => {
      const box: Box = (typeof b.x === "number" && typeof b.y === "number" && typeof b.w === "number" && typeof b.h === "number")
        ? { x: b.x, y: b.y, w: b.w, h: b.h }
        : calloutBox(g, { title: b.title ?? b.kind, placement: b.placement, besideSprite: b.besideSprite, t0: b.t0, t1: b.t1 }, s.layout);
      out.push({ id: b.id ?? `${b.kind}_shot${i + 1}_${j + 1}`, kind: b.kind, ...box, t0: r(off + b.t0), t1: r(off + b.t1) });
    });
  });
  (sb.custom_overlays ?? []).forEach((b, j) => {
    const box: Box = (typeof b.x === "number" && typeof b.y === "number" && typeof b.w === "number" && typeof b.h === "number")
      ? { x: b.x, y: b.y, w: b.w, h: b.h }
      : calloutBox(g, { title: b.title ?? b.kind, placement: b.placement, besideSprite: b.besideSprite, t0: b.t0, t1: b.t1 }, "presenter");
    out.push({ id: b.id ?? `${b.kind}_custom_${j + 1}`, kind: b.kind, ...box, t0: r(off + b.t0), t1: r(off + b.t1) });
  });
  return out;
}
export function exportPlan(sb: Storyboard, g: Geometry, kit?: any) {
  const off = presenterStartFrame(sb) / g.fps, r = (v: number) => Math.round(v * 1000) / 1000;
  const at = (s: Shot) => ({ t0: r(off + frames(g, s.from) / g.fps), t1: r(off + frames(g, s.to) / g.fps) });
  const split = sb.shots.filter((s) => s.layout === "split");
  const endCardText = String(sb.cta_question ?? kit?.brand?.ctaQuestion ?? "").trim();
  const endCardWords = endCardText ? endCardText.split(/\s+/).filter(Boolean).length : 0;
  const endCardChars = endCardText ? endCardText.replace(/\s+/g, "").length : 0;
  return {
    schema: "short.plan.v1",
    cold_open_s: r(sb.cold_frames / g.fps), duration_s: r(totalFrames(sb) / g.fps),
    hook_text_frame0: sb.hook_text_frame0,
    cta_question: sb.cta_question ?? null,
    end_card_text: endCardText,
    end_card_word_count: endCardWords,
    end_card_char_count: endCardChars,
    end_card_enter_settle_s: END_CARD_DEFAULTS.enterSettleS,
    end_card_fade_out_s: END_CARD_DEFAULTS.fadeOutS,
    broll: sb.shots.filter((s) => s.broll).map((s) => ({ src: s.broll, layout: s.layout, ...at(s) })),
    split_broll: split.filter((s) => s.broll).map((s) => s.broll as string),
    mascot: sb.shots.filter((s) => s.pixel).map((s) => ({ state: s.pixel, ...at(s) })),
    sfx: sb.sfx.map(([t, name]) => ({ t: r(off + t), name })),
    shots: sb.shots.map((s) => ({ layout: s.layout, ...at(s) })),   // beat labels for the SFX density check (talking vs B-roll/split/transition)
    presenter: sb.shots.filter((s) => s.layout === "presenter" || s.layout === "split").map((s) => ({ layout: s.layout, zoom_max: Math.max(...(s.zoom ?? [1, 1])), ...at(s) })),
    end_card: sb.shots.filter((s) => s.layout === "endcard").map(at),
    last_caption_t1: r(off + sb.speech_frames / g.fps),
    split_panel: split.length ? g.L.splitPanel.top + ":" + g.L.splitPanel.bottom : null,
    split_beats: split.length ? split.map((s) => { const a = at(s); return a.t0 + ":" + a.t1; }).join(",") : null,
  };
}

// Sprite plan (house shorts_formula.sprite_motion): one entry per contiguous sprite appearance, with the mode, the drawings it uses,
// the per-video-frame drawing sequence the component shows, the brand kit's sprite identity and whether the kit requires the sprite.
// sprite_motion_check.py validates these entries; the component validates the same rules at render time (spriteMotion.ts).
export function spriteRequired(kit: any, house: any): boolean {
  const c = kit?.assets?.character ?? {};
  if (typeof c.required === "boolean") return c.required;
  const sm = house.shorts_formula.sprite_motion, pack = kit?.style_pack;
  return Array.isArray(sm.required_style_packs) && sm.required_style_packs.includes(pack);
}
export function exportSprite(sb: Storyboard, g: Geometry, kit: any, house: any) {
  const rules: SpriteRules = spriteRules(house), off = presenterStartFrame(sb) / g.fps, r = (v: number) => Math.round(v * 1000) / 1000;
  const ch = kit?.assets?.character ?? {};
  const apps = appearances(sb.shots, g.fps).map((a, n) => {
    const f0 = frames(g, a.shots[0].from), f1 = frames(g, a.shots[a.shots.length - 1].to), len = f1 - f0;
    const specs = a.shots.map((s) => specOf(s, rules));
    const modes = [...new Set(specs.map((s) => s.mode))];
    const sequence: string[] = [];
    for (let k = 0; k < len; k++) {
      let idx = 0, start = 0;
      while (idx < a.shots.length - 1) {
        const l = Math.max(1, frames(g, a.shots[idx].to) - frames(g, a.shots[idx].from));
        if (k < start + l) break;
        start += l; idx++;
      }
      sequence.push(frameAt(specs[idx], k - start, len, g.fps, rules));
    }
    const problems = specs.flatMap((s, i) => validateSprite(s, rules, len, g.fps).map((m) => "shot " + (i + 1) + ": " + m));
    if (modes.length > 1) problems.push("one appearance mixes modes " + modes.join(" and "));
    return {
      id: "sprite" + (n + 1), shots: a.shots.map((s) => sb.shots.indexOf(s) + 1), mode: modes.length === 1 ? modes[0] : modes.join("+"),
      drawings: [...new Set(specs.flatMap((s) => s.frames))], sequence,
      t0: r(off + f0 / g.fps), t1: r(off + f1 / g.fps), problems,
    };
  });
  return { presenter: ch.presenter ?? null, name: ch.name ?? null, dir: ch.dir ?? null, required: spriteRequired(kit, house),
           style_pack: kit?.style_pack ?? null, appearances: apps };
}


// Caption ink, shared by PhraseCaption.tsx (what draws) and export_overlays.ts (what text_alignment.py is told to look for).
// An unspoken word is the fill at CAPTION_DIM_OPACITY over the plate, so its on-screen colour is fill * opacity + plate * (1 - opacity).
export const CAPTION_DIM_OPACITY = 0.62;
export const CAPTION_PLATE_RGB: [number, number, number] = [17, 17, 17];   // the plate is rgba(17,17,17,0.86)
const hexRgb = (h: string): [number, number, number] => {
  const m = /^#?([0-9a-fA-F]{6})$/.exec(String(h).trim());
  if (!m) throw new Error("not a #rrggbb colour: " + h);
  const v = parseInt(m[1], 16);
  return [(v >> 16) & 255, (v >> 8) & 255, v & 255];
};
export function captionPlateRgb(kit: any): [number, number, number] {
  const raw = kit?.colors?.captionPlateRgb ?? kit?.captionPlateRgb;
  if (Array.isArray(raw) && raw.length === 3 && raw.every((v) => typeof v === "number" && Number.isFinite(v))) {
    return [
      Math.max(0, Math.min(255, Math.round(raw[0]))),
      Math.max(0, Math.min(255, Math.round(raw[1]))),
      Math.max(0, Math.min(255, Math.round(raw[2]))),
    ];
  }
  if (typeof raw === "string" && /^#?[0-9a-fA-F]{6}$/.test(raw.trim())) {
    return hexRgb(raw);
  }
  return [...CAPTION_PLATE_RGB];
}
export function captionDimOpacity(kit: any): number {
  const raw = kit?.colors?.captionDimOpacity ?? kit?.captionDimOpacity;
  if (typeof raw === "number" && Number.isFinite(raw) && raw >= 0 && raw <= 1) {
    return raw;
  }
  return CAPTION_DIM_OPACITY;
}
export function captionTextColors(kit: any): number[][] {
  const c = kit.colors ?? {}, fills = [c.text, c.gold, ...Object.values(c.emphasis ?? {})].filter((v) => typeof v === "string") as string[];
  const dim = captionDimOpacity(kit), plate = captionPlateRgb(kit);
  const out: number[][] = [];
  for (const f of fills) {
    const rgb = hexRgb(f);
    for (const col of [rgb, rgb.map((v, i) => Math.round(v * dim + plate[i] * (1 - dim)))]) {
      if (!out.some((o) => o[0] === col[0] && o[1] === col[1] && o[2] === col[2])) out.push(col);
    }
  }
  return out;
}
