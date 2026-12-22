// Pure maths for the Handjet title opener: no React, no Remotion imports, runs under plain node (tests/test_motion_gen_skills.py
// does not need it; the opener_frames_check does the proof on real frames). Seek-safe: every value is a pure function of the frame.
export type Lang = "ar" | "en";
export interface OpenerWord { word: string; lang: Lang; emphasis?: boolean }
export interface OpenerLine { words: OpenerWord[] }

export const clamp01 = (x: number): number => Math.min(1, Math.max(0, x));
/** Fast arrival, long settle (exponential out). Never a linear ramp, never a dead stop. */
export const easeOutExpo = (t: number): number => (t >= 1 ? 1 : 1 - Math.pow(2, -10 * clamp01(t)));
export const easeInCubic = (t: number): number => clamp01(t) ** 3;

/** Frame an entrance starts: floor to the frame, never round up (house motion.time_quantise). staggerMs from house motion.word_stagger_ms. */
export const wordStartFrames = (lines: OpenerLine[], fps: number, staggerMs: number, startFrame = 0): number[][] => {
  const step = Math.max(1, Math.floor((staggerMs / 1000) * fps + 1e-6));
  let n = 0;
  return lines.map((l) => l.words.map(() => startFrame + step * n++));
};

/** The safe box in px from house safe_zones_1080x1920 (top, bottom, right, left are margins). */
export const safeBox = (zones: { top: number; bottom: number; right: number; left: number }, w: number, h: number) => ({
  left: zones.left, top: zones.top, right: w - zones.right, bottom: h - zones.bottom,
});

/** Frame at which the last word has finished entering (the settle frame the QA check starts its hold window from). */
export const settleFrame = (starts: number[][], enterFrames: number): number => Math.max(...starts.flat()) + enterFrames;
