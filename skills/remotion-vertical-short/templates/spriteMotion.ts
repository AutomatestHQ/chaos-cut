// Pixel presenter sprite motion rule (owner the owner, 2026-12-12, pt75u): the sprite either has GOOD movement or just pops up and pops out.
// Exactly two modes: "pop" (animated entrance, ONE still pose with an optional subtle bob, pop out) and "animated" (a real motion
// cycle with at least minUniqueFrames distinct drawings). BANNED: alternating between 2 frames (A-B-A-B) while on screen: it looks bad.
// Pure module (no imports): used by PixelCharacter.tsx at render time and by export_overlays.ts to write plan.json sprite entries.
// Numbers come from shared/house-standards.json shorts_formula.sprite_motion (copied to public/brand by render_short.sh).
export type SpriteMode = "pop" | "animated";
export const SPRITE_MODES: SpriteMode[] = ["pop", "animated"];
export interface SpriteMotionSpec { mode?: string; state?: string; frames?: string[]; cycleFps?: number; loop?: boolean }
export interface SpriteRules {
  minUniqueFrames: number; cycleFpsDefault: number; cycleFpsMax: number; bannedUnique: number; bannedReturnsMin: number;
  popMaxPoseFrames: number; entranceFrames: number; exitFrames: number; entranceScaleFrom: number; overshoot: number;
  defaultMode: SpriteMode;
}
export function spriteRules(house: any): SpriteRules {
  const s = house?.shorts_formula?.sprite_motion;
  if (!s) throw new Error("house shorts_formula.sprite_motion missing from public/brand/house-standards.json");
  return {
    minUniqueFrames: s.animated.min_unique_frames, cycleFpsDefault: s.animated.cycle_fps_default, cycleFpsMax: s.animated.cycle_fps_max,
    bannedUnique: s.banned_two_frame_alternation.unique_frames, bannedReturnsMin: s.banned_two_frame_alternation.returns_min,
    popMaxPoseFrames: s.pop.max_pose_frames, entranceFrames: s.pop.entrance_frames, exitFrames: s.pop.exit_frames,
    entranceScaleFrom: s.pop.entrance_scale_from, overshoot: s.pop.entrance_overshoot, defaultMode: s.default_mode,
  };
}

// Contiguous sprite appearances: shots carrying `pixel` whose frames touch form ONE appearance (a persistent track never re-pops).
export interface Appearance<S> { first: number; last: number; shots: S[] }
export function appearances<S extends { from: number; to: number; pixel?: string }>(shots: S[], fps: number): Appearance<S>[] {
  const fr = (sec: number) => Math.floor(sec * fps + 1e-6), out: Appearance<S>[] = [];
  shots.forEach((s, i) => {
    if (!s.pixel) return;
    const prev = out[out.length - 1];
    if (prev && prev.last === i - 1 && shots[prev.last].pixel && fr(shots[prev.last].to) === fr(s.from)) { prev.last = i; prev.shots.push(s); }
    else out.push({ first: i, last: i, shots: [s] });
  });
  return out;
}

export function specOf(shot: { pixel?: string; pixelMotion?: SpriteMotionSpec }, rules: SpriteRules): Required<Pick<SpriteMotionSpec, "mode" | "frames">> & SpriteMotionSpec {
  const m = shot.pixelMotion ?? {};
  const mode = m.mode ?? rules.defaultMode;
  const frames = m.frames && m.frames.length ? m.frames : [m.state ?? shot.pixel ?? "idle"];
  return { ...m, mode, frames };
}

// Returns the list of rule violations (empty = OK). `holdFrames` = length of the appearance on screen.
export function validateSprite(spec: SpriteMotionSpec & { mode: string; frames: string[] }, rules: SpriteRules, holdFrames: number, fps: number): string[] {
  const bad: string[] = [];
  if (!SPRITE_MODES.includes(spec.mode as SpriteMode)) { bad.push(`mode ${JSON.stringify(spec.mode)} is not one of ${SPRITE_MODES.join("|")}`); return bad; }
  const uniq = new Set(spec.frames).size;
  if (spec.mode === "pop") {
    if (spec.frames.length > rules.popMaxPoseFrames || uniq > rules.popMaxPoseFrames)
      bad.push(`pop mode holds one still pose, got ${uniq} drawings (${spec.frames.join(", ")}); use mode "animated" with >= ${rules.minUniqueFrames} frames for movement`);
    return bad;
  }
  if (uniq < rules.minUniqueFrames) bad.push(`animated mode needs >= ${rules.minUniqueFrames} distinct frames per cycle, got ${uniq} (${spec.frames.join(", ")})`);
  const cfps = spec.cycleFps ?? rules.cycleFpsDefault;
  if (!(cfps > 0) || cfps > rules.cycleFpsMax) bad.push(`cycleFps ${cfps} outside (0, ${rules.cycleFpsMax}] (pixel-art drawings hold several video frames)`);
  void holdFrames; void fps;
  return bad;
}

// The drawing shown `local` frames after the appearance starts (entrance included), for a hold of `len` frames.
export function frameAt(spec: SpriteMotionSpec & { mode: string; frames: string[] }, local: number, len: number, fps: number, rules: SpriteRules): string {
  const seq = spec.frames;
  if (spec.mode === "pop") return seq[0];
  const cfps = spec.cycleFps ?? rules.cycleFpsDefault;
  const k = Math.floor((Math.max(0, local) / fps) * cfps + 1e-9);
  return spec.loop === true ? seq[k % seq.length] : seq[Math.min(seq.length - 1, k)];
}

// Scale of the pop entrance/exit at `local` (0..1 visible, with a small overshoot on the entrance).
export function popScale(local: number, len: number, rules: SpriteRules): number {
  const ein = rules.entranceFrames, eout = rules.exitFrames;
  let s = 1;
  if (local < ein) {
    const p = (local + 1) / ein;                       // 1/ein .. 1
    s = rules.entranceScaleFrom + (1 + rules.overshoot - rules.entranceScaleFrom) * p;
    if (local === ein - 1) s = 1 + rules.overshoot;
  }
  if (local >= len - eout) s = Math.min(s, Math.max(0, (len - local - 1) / eout));   // stepped pixel-pop out
  if (local === ein && ein < len - eout) s = 1;         // settle after the overshoot
  return s;
}
