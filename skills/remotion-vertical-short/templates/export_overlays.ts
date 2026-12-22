// Export the QA inputs from the composition's own data and geometry (layout.ts), so the gate checks what renders.
// Usage: node --experimental-strip-types export_overlays.ts REMOTION_DIR OUT_PREFIX
//   reads REMOTION_DIR/public/data/{storyboard,words}.json and public/brand/{brand-kit,house-standards}.json
//   writes OUT_PREFIX.overlays.json (every caption, sprite and callout box with t0/t1 on the final timeline),
//          OUT_PREFIX.captions.json (the caption boxes), OUT_PREFIX.plan.json (cold open, B-roll, mascot, SFX, split panel and beats)
//          and OUT_PREFIX.text_regions.json (the caption plates as text_alignment.py regions = TEXT_REGIONS_JSON for qa_gate.sh).
// Exit 2 on a missing or empty input: an empty overlays list is never a pass.
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { appearances, captionTextColors, exportOverlays, exportPlan, exportSprite, frames, geometry, presenterStartFrame, spriteCornerForAppearance, totalFrames, type Shot, type Storyboard } from "./layout.ts";

const args = process.argv.slice(2);
const subtitlesOnly = args.includes("--subtitles-only");
const posArgs = args.filter((a) => !a.startsWith("--"));
const [dir, prefix] = posArgs;
if (!dir || !prefix) { console.error("usage: export_overlays.ts REMOTION_DIR OUT_PREFIX [--subtitles-only]"); process.exit(2); }
const read = (p: string) => JSON.parse(readFileSync(join(dir, "public", p), "utf-8"));
try {
  const kit = read("brand/brand-kit.json"), house = read("brand/house-standards.json");
  const sb = read("data/storyboard.json") as Storyboard, words = read("data/words.json").words, g = geometry(kit, house);
  if (!Array.isArray(sb.shots) || !sb.shots.length) throw new Error("storyboard has no shots");
  const ovAll = exportOverlays(sb, words, g).map((o) => (o.kind === "caption" ? { ...o, border_px: 1.5 } : o));
  const ov = subtitlesOnly ? ovAll.filter((o) => o.kind === "caption") : ovAll;
  if (!ov.length) throw new Error("no overlays exported (captions, mascot and callouts all missing)");
  const spriteInfo = exportSprite(sb, g, kit, house);
  const corners = appearances(sb.shots, g.fps).map((a, idx) => spriteCornerForAppearance(a.shots, idx));
  const plan = { ...exportPlan(sb, g, kit), sprite: { ...spriteInfo, corners } };
  const pStart = presenterStartFrame(sb);
  const alphaTimeline = {
    schema: "vp.alpha_timeline.v1",
    W: g.W, H: g.H, fps: g.fps,
    total_frames: totalFrames(sb),
    cold_frames: sb.cold_frames,
    overlap_frames: sb.overlap_frames,
    presenter_start_frame: pStart,
    split_panel: { top: g.L.splitPanel.top, bottom: g.L.splitPanel.bottom },
    shots: (sb.shots as Shot[])
      .filter((s) => s.layout === "presenter" || s.layout === "split")
      .map((s: any) => {
        if (!s.alpha) throw new Error(`shot ${s.from}..${s.to} (${s.layout}) missing alpha file`);
        if (s.freezeStill != null || s.freezeAlpha != null || s.freezeAtFrame != null) {
          throw new Error(`shot ${s.from}..${s.to} (${s.layout}) declares a presenter freeze hold (zero-freeze rule)`);
        }
        const localFrom = frames(g, s.from);
        const localTo = frames(g, s.to);
        return {
          layout: s.layout,
          alpha: s.alpha,
          global_from_frame: pStart + localFrom,
          global_to_frame: pStart + localTo,
          trim_before_frame: s.trimBefore === false ? 0 : localFrom,
          zoom: s.zoom ?? [1, 1],
          zoom_ramp_frames: 90,
          freeze_alpha: null,
          freeze_at_frame: null,
        };
      }),
  };
  writeFileSync(prefix + ".overlays.json", JSON.stringify(ov, null, 1) + "\n");
  writeFileSync(prefix + ".captions.json", JSON.stringify(ov.filter((o) => o.kind === "caption"), null, 1) + "\n");
  writeFileSync(prefix + ".plan.json", JSON.stringify(plan, null, 1) + "\n");
  writeFileSync(prefix + ".alpha_timeline.json", JSON.stringify(alphaTimeline, null, 1) + "\n");
  // text_colors: without them text_alignment.py reads "anything unlike the median" as ink, which counts the plate border and the hard shadow as text (centre, pitch and balance then fail on a correct caption).
  const ink = captionTextColors(read("brand/brand-kit.json"));
  const regions = ov.filter((o) => o.kind === "caption").map((c) => ({ id: c.id, kind: "caption", box: { x: c.x, y: c.y, w: c.w, h: c.h }, t0: c.t0, t1: c.t1, align: "center", axis_x: Math.round(c.x + c.w / 2), text_colors: ink, color_tol: 40, inset: 1.5 }));
  writeFileSync(prefix + ".text_regions.json", JSON.stringify({ regions }, null, 1) + "\n");
  console.log("export_overlays: " + ov.length + " overlays, split_panel " + plan.split_panel + ", " + plan.broll.length + " B-roll clips -> " + prefix + ".{overlays,captions,plan}.json");
} catch (e) { console.error("export_overlays: " + (e as Error).message); process.exit(2); }
