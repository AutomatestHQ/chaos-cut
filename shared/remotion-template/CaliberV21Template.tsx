// SPDX-License-Identifier: Apache-2.0
/**
 * Caliber v2.1 self-contained Remotion template, motion law frame budgets [11]..[20],
 * unified 9:16 / 16:9 safe-zone geometry, and mixed AR/EN caption utilities.
 *
 * Pure TypeScript exports above the `CALIBER_V21_REACT_COMPONENTS` marker have zero
 * JSX or runtime dependencies and execute directly under Node 24/26 strip-types.
 */
import React from "react";
import { useCurrentFrame, useVideoConfig } from "remotion";

export const CALIBER_V21_GEOMETRY = "caliber-v1" as const;
export const CALIBER_V21_DESIGN_SYSTEM = "caliber-v2.1" as const;
export const CALIBER_V21_DEFAULT_BRAND = "Example Studio" as const;

export const CALIBER_V21_NEUTRAL_TOKENS = {
  canvas: "#FFFFFF",
  keyline: "#CBD5E1",
  obsidian: "#0F172A",
  raisedDark: "#162033",
  darkKeyline: "#334155",
  deepNavy: "#00335C",
  garnet: "#C4162A",
  titanium: "#526378",
  voxelEmerald: "#4ADE32",
} as const;

export type SupportedCaliberFps = 30 | 60;

export interface CaliberLawDefinition {
  readonly id: string;
  readonly name:
    | "ConfirmPulse"
    | "SharedElementMorph"
    | "OpticalIconSwap"
    | "RubberBandBoundary"
    | "MaskedDirectionalReveal"
    | "StagedFocusScrim"
    | "FrequencyZeroGate"
    | "FittsHitTargetGuard"
    | "HicksProgressiveDisclosure"
    | "DohertyFlowBudget";
  readonly durationMs: number;
  readonly syncFeedbackMs: number;
  readonly reducedMotionFrames: 0;
  readonly rtlLogical: true;
}

export const CALIBER_V21_LAW_DEFINITIONS: readonly CaliberLawDefinition[] = [
  { id: "11", name: "ConfirmPulse", durationMs: 240, syncFeedbackMs: 40, reducedMotionFrames: 0, rtlLogical: true },
  { id: "12", name: "SharedElementMorph", durationMs: 320, syncFeedbackMs: 60, reducedMotionFrames: 0, rtlLogical: true },
  { id: "13", name: "OpticalIconSwap", durationMs: 180, syncFeedbackMs: 40, reducedMotionFrames: 0, rtlLogical: true },
  { id: "14", name: "RubberBandBoundary", durationMs: 280, syncFeedbackMs: 16, reducedMotionFrames: 0, rtlLogical: true },
  { id: "15", name: "MaskedDirectionalReveal", durationMs: 300, syncFeedbackMs: 50, reducedMotionFrames: 0, rtlLogical: true },
  { id: "16", name: "StagedFocusScrim", durationMs: 260, syncFeedbackMs: 40, reducedMotionFrames: 0, rtlLogical: true },
  { id: "17", name: "FrequencyZeroGate", durationMs: 0, syncFeedbackMs: 0, reducedMotionFrames: 0, rtlLogical: true },
  { id: "18", name: "FittsHitTargetGuard", durationMs: 120, syncFeedbackMs: 16, reducedMotionFrames: 0, rtlLogical: true },
  { id: "19", name: "HicksProgressiveDisclosure", durationMs: 240, syncFeedbackMs: 50, reducedMotionFrames: 0, rtlLogical: true },
  { id: "20", name: "DohertyFlowBudget", durationMs: 400, syncFeedbackMs: 100, reducedMotionFrames: 0, rtlLogical: true },
] as const;

export interface CaliberFrameBudgetEntry extends CaliberLawDefinition {
  readonly frames: number;
  readonly syncFrames: number;
}

export const CALIBER_SAFE_ZONES = {
  portrait9x16: {
    width: 1080,
    height: 1920,
    top: 180,
    bottom: 420,
    right: 144,
    left: 0,
    stageXBounds: [144, 936] as readonly [number, number],
    stageWidth: 792,
    centerX: 540,
    centerY: 960,
    bodyYBounds: [339, 1581] as readonly [number, number],
    spokenOutroYBounds: [430, 1491] as readonly [number, number],
  },
  landscape16x9: {
    width: 1920,
    height: 1080,
    top: 48,
    bottom: 48,
    left: 64,
    right: 64,
    youtubeHostedBottomMin: 96,
  },
} as const;

export const CALIBER_FITTS_MIN_HIT = {
  android_dp: 48,
  ios_pt: 44,
  web_px: 40,
  desktop_px: 36,
} as const;

export type CaliberFittsPlatform = keyof typeof CALIBER_FITTS_MIN_HIT;

function assertFinite(value: number, label: string): number {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new RangeError(`${label} must be a finite number`);
  }
  return value;
}

function clamp01(value: number): number {
  if (!Number.isFinite(value) || value <= 0) return 0;
  if (value >= 1) return 1;
  return value;
}

function easeOutCubic(t: number): number {
  const x = clamp01(t);
  const inv = 1 - x;
  return 1 - inv * inv * inv;
}

/** Convert duration in ms to exact integer Remotion frames (0f when reducedMotion or highFrequency or ms===0). */
export function msToCaliberFrames(
  ms: number,
  fps: number,
  opts?: { reducedMotion?: boolean; highFrequency?: boolean },
): number {
  const validMs = assertFinite(ms, "ms");
  const validFps = assertFinite(fps, "fps");
  if (validMs < 0) throw new RangeError("ms must be >= 0");
  if (validFps <= 0) throw new RangeError("fps must be > 0");
  if (opts?.reducedMotion || opts?.highFrequency || validMs === 0) return 0;
  return Math.max(1, Math.round((validMs / 1000) * validFps));
}

function buildFrameBudgetTable(fps: SupportedCaliberFps): readonly CaliberFrameBudgetEntry[] {
  return CALIBER_V21_LAW_DEFINITIONS.map((law) => ({
    ...law,
    frames: msToCaliberFrames(law.durationMs, fps),
    syncFrames: msToCaliberFrames(law.syncFeedbackMs, fps),
  }));
}

export const CALIBER_V21_FRAME_BUDGETS: Readonly<Record<SupportedCaliberFps, readonly CaliberFrameBudgetEntry[]>> = {
  30: buildFrameBudgetTable(30),
  60: buildFrameBudgetTable(60),
};

export interface ConfirmPulseState {
  readonly scale: number;
  readonly progress: number;
  readonly frames: number;
}

/** Law [11] ConfirmPulse: bounded pulse [1.0, 1.04], never zero-scale, 0f under reducedMotion/highFrequency. */
export function resolveConfirmPulseFrame(
  frame: number,
  fps: number,
  opts?: { startFrame?: number; durationMs?: number; peakScale?: number; reducedMotion?: boolean; highFrequency?: boolean },
): ConfirmPulseState {
  const f = assertFinite(frame, "frame");
  const validFps = assertFinite(fps, "fps");
  if (validFps <= 0) throw new RangeError("fps must be > 0");
  const frames = msToCaliberFrames(opts?.durationMs ?? 240, validFps, {
    reducedMotion: opts?.reducedMotion,
    highFrequency: opts?.highFrequency,
  });
  if (frames === 0) return { scale: 1, progress: 1, frames: 0 };
  const startFrame = assertFinite(opts?.startFrame ?? 0, "startFrame");
  const peakScale = Math.min(1.04, Math.max(1, assertFinite(opts?.peakScale ?? 1.035, "peakScale")));
  const p = clamp01((f - startFrame) / frames);
  const bump = Math.sin(p * Math.PI);
  return { scale: 1 + (peakScale - 1) * bump, progress: p, frames };
}

export interface MaskedRevealState {
  readonly clipPath: string;
  readonly progress: number;
  readonly frames: number;
}

/** Law [15] MaskedDirectionalReveal: logical LTR/RTL inset clip-path, 0f under reducedMotion. */
export function resolveMaskedDirectionalRevealFrame(
  frame: number,
  fps: number,
  opts?: { startFrame?: number; durationMs?: number; direction?: "ltr" | "rtl"; reducedMotion?: boolean },
): MaskedRevealState {
  const f = assertFinite(frame, "frame");
  const validFps = assertFinite(fps, "fps");
  if (validFps <= 0) throw new RangeError("fps must be > 0");
  const frames = msToCaliberFrames(opts?.durationMs ?? 300, validFps, {
    reducedMotion: opts?.reducedMotion,
  });
  if (frames === 0) return { clipPath: "inset(0 0% 0 0%)", progress: 1, frames: 0 };
  const startFrame = assertFinite(opts?.startFrame ?? 0, "startFrame");
  const progress = easeOutCubic((f - startFrame) / frames);
  const hiddenPct = Number(((1 - progress) * 100).toFixed(3));
  const dir = opts?.direction ?? "rtl";
  const clipPath = dir === "ltr" ? `inset(0 ${hiddenPct}% 0 0%)` : `inset(0 0% 0 ${hiddenPct}%)`;
  return { clipPath, progress, frames };
}

export interface StagedFocusScrimState {
  readonly scrimOpacity: number;
  readonly contentScale: number;
  readonly progress: number;
  readonly frames: number;
  readonly hasExplicitCloseControl: true;
}

/** Law [16] StagedFocusScrim: non-zero content scale >= 0.96, explicit close control, 0f under reducedMotion. */
export function resolveStagedFocusScrimFrame(
  frame: number,
  fps: number,
  opts?: { startFrame?: number; durationMs?: number; targetOpacity?: number; reducedMotion?: boolean },
): StagedFocusScrimState {
  const f = assertFinite(frame, "frame");
  const validFps = assertFinite(fps, "fps");
  if (validFps <= 0) throw new RangeError("fps must be > 0");
  const targetOpacity = clamp01(opts?.targetOpacity ?? 0.56);
  const frames = msToCaliberFrames(opts?.durationMs ?? 260, validFps, {
    reducedMotion: opts?.reducedMotion,
  });
  if (frames === 0) {
    return {
      scrimOpacity: targetOpacity,
      contentScale: 1,
      progress: 1,
      frames: 0,
      hasExplicitCloseControl: true,
    };
  }
  const startFrame = assertFinite(opts?.startFrame ?? 0, "startFrame");
  const progress = easeOutCubic((f - startFrame) / frames);
  return {
    scrimOpacity: Number((targetOpacity * progress).toFixed(4)),
    contentScale: Number((0.96 + 0.04 * progress).toFixed(4)),
    progress,
    frames,
    hasExplicitCloseControl: true,
  };
}

export interface FrequencyZeroGateState {
  readonly durationFrames: 0;
  readonly syncFrames: 0;
  readonly hardCut: true;
  readonly mode: "instant";
}

/** Law [17] FrequencyZeroGate: strictly 0 frames hard-cut for HUD ticks and high-frequency UI updates. */
export function resolveFrequencyZeroGateFrame(_opts?: { highFrequency?: boolean; reducedMotion?: boolean }): FrequencyZeroGateState {
  return { durationFrames: 0, syncFrames: 0, hardCut: true, mode: "instant" };
}

/** Law [18] FittsHitTargetGuard. */
export function guardFittsHitTarget(platform: CaliberFittsPlatform, size: number): { ok: boolean; min: number; size: number } {
  if (!(platform in CALIBER_FITTS_MIN_HIT)) {
    throw new RangeError(`Unsupported platform: ${String(platform)}`);
  }
  const valid = assertFinite(size, "size");
  const min = CALIBER_FITTS_MIN_HIT[platform];
  return { ok: valid >= min, min, size: valid };
}

/** Law [19] HicksProgressiveDisclosure. */
export function guardHicksProgressiveDisclosure(primaryCtaCount: number): { ok: boolean; max: 1; count: number } {
  const count = assertFinite(primaryCtaCount, "primaryCtaCount");
  return { ok: count >= 0 && count <= 1, max: 1, count };
}

/** Law [20] DohertyFlowBudget. */
export function guardDohertyFlowBudget(syncFeedbackMs: number, settleMs: number): { ok: boolean; syncMax: 100; settleMax: 400 } {
  const sync = assertFinite(syncFeedbackMs, "syncFeedbackMs");
  const settle = assertFinite(settleMs, "settleMs");
  return {
    ok: sync >= 0 && sync <= 100 && settle >= sync && settle <= 400,
    syncMax: 100,
    settleMax: 400,
  };
}

const ARABIC_GLYPH_RE = /[\u0620-\u065F\u066E-\u06D3\u06D5\u06EE-\u06EF\u06FA-\u06FC\u0750-\u077F\u08A0-\u08FF]/;
const CLAUSE_SPLIT_RE = /(?<=[.!?\u061b\u061f\u2026;,\u060c])[ \t]+/;
const NEUTRAL_PUNCT_RE = /^[\s.,!?;:\u060c\u061b\u061f\u2026"'()\[\]{}\-/+]+$/;

const DISPLAY_ACRONYM_PATTERNS: readonly (readonly [RegExp, string])[] = [
  [/\bC(?:[ \t.-]+H[ \t.-]+B|HB)[ \t.-]+(?:1|one)\b/gi, "CHB1"],
  [
    /\bE(?:[ \t.-]+S|S)[ \t.-]+(?:2[ \t.-]+5[ \t.-]+6|256|two[ \t.-]+(?:five[ \t.-]+six|fifty[ \t.-]+six))\b/gi,
    "ES256",
  ],
  [
    /\b(?:A(?:[ \t.-]+G|G)(?:[ \t.-]+(?:dash|hyphen))?|age)[ \t.-]+(?:U[ \t.-]+I|UI)\b/gi,
    "AG-UI",
  ],
] as const;

function escapeRegex(raw: string): string {
  return raw.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/**
 * Normalize spaced/phonetic TTS acronyms back to canonical display forms (CHB1, ES256, AG-UI).
 * Uses inline horizontal separators only so normalization never collapses across newlines.
 * Caller-supplied `extraMap` runs first and takes precedence over built-ins.
 */
export function normalizeDisplayAcronyms(
  text: string,
  extraMap?: Readonly<Record<string, string>>,
): string {
  let out = String(text);
  if (extraMap) {
    const entries = Object.entries(extraMap)
      .filter(([spoken]) => spoken.length > 0)
      .sort((a, b) => b[0].length - a[0].length);
    for (const [spoken, canonical] of entries) {
      const rx = new RegExp(`(?<![A-Za-z0-9])${escapeRegex(spoken)}(?![A-Za-z0-9])`, "gi");
      out = out.replace(rx, () => String(canonical));
    }
  }
  for (const [rx, canonical] of DISPLAY_ACRONYM_PATTERNS) {
    rx.lastIndex = 0;
    out = out.replace(rx, () => canonical);
  }
  return out;
}

export interface CaptionWordInput {
  readonly word: string;
  readonly start?: number;
  readonly end?: number;
  readonly lang?: "ar" | "en";
  readonly color?: string;
}

export interface CaptionCue<T extends CaptionWordInput = CaptionWordInput> {
  readonly lines: readonly string[];
  readonly lineTokens: readonly (readonly T[])[];
  readonly text: string;
  readonly words: readonly string[];
  readonly tokens: readonly T[];
  readonly start?: number;
  readonly end?: number;
}

export interface ChunkCaptionOptions {
  readonly maxCharsPerLine?: number;
  readonly maxLines?: number;
  readonly extraAcronyms?: Readonly<Record<string, string>>;
}

function splitWordKeepPunct(raw: string): { core: string; trailing: string } {
  const m = raw.match(/^(.*?)([.,!?;:\u060c\u061b\u061f\u2026)\]]*)$/);
  if (!m) return { core: raw, trailing: "" };
  return { core: m[1] ?? raw, trailing: m[2] ?? "" };
}

function mergeTokenAcronyms(
  tokens: readonly CaptionWordInput[],
  extraMap?: Readonly<Record<string, string>>,
): CaptionWordInput[] {
  const result: CaptionWordInput[] = [];
  let i = 0;
  while (i < tokens.length) {
    let matched = false;
    const maxSpan = Math.min(6, tokens.length - i);
    for (let span = maxSpan; span >= 2; span -= 1) {
      const slice = tokens.slice(i, i + span);
      const lastSplit = splitWordKeepPunct(slice[span - 1].word);
      const joined = [
        ...slice.slice(0, -1).map((t) => t.word),
        lastSplit.core,
      ].join(" ");
      const normalized = normalizeDisplayAcronyms(joined, extraMap);
      if (normalized !== joined && !/\s/.test(normalized.trim())) {
        const mergedWord = normalized.trim() + lastSplit.trailing;
        const first = slice[0];
        const last = slice[span - 1];
        result.push({
          word: mergedWord,
          start: first.start,
          end: last.end ?? first.end,
          lang: ARABIC_GLYPH_RE.test(mergedWord) ? "ar" : "en",
          color: first.color,
        });
        i += span;
        matched = true;
        break;
      }
    }
    if (!matched) {
      const tok = tokens[i];
      const normWord = normalizeDisplayAcronyms(tok.word, extraMap);
      const hasArabic = ARABIC_GLYPH_RE.test(normWord);
      const isNeutral = !hasArabic && NEUTRAL_PUNCT_RE.test(normWord);
      const resolvedLang: "ar" | "en" | undefined = hasArabic ? "ar" : isNeutral ? tok.lang : "en";
      result.push(
        normWord === tok.word && resolvedLang === tok.lang
          ? tok
          : {
              word: normWord,
              start: tok.start,
              end: tok.end,
              lang: resolvedLang,
              color: tok.color,
            },
      );
      i += 1;
    }
  }
  return result;
}

function wrapWordsBalanced(words: readonly string[], maxCharsPerLine: number, maxLines: number): number[] {
  if (words.length === 0) return [];
  if (maxLines <= 1) return [words.length];
  if (maxLines === 2) {
    const single = words.join(" ");
    if (single.length <= maxCharsPerLine || words.length === 1) {
      return [words.length];
    }
    let bestSplit = 1;
    let bestScore = Number.POSITIVE_INFINITY;
    for (let k = 1; k < words.length; k += 1) {
      const l1 = words.slice(0, k).join(" ").length;
      const l2 = words.slice(k).join(" ").length;
      const overPenalty = (l1 > maxCharsPerLine ? (l1 - maxCharsPerLine) * 100 : 0) + (l2 > maxCharsPerLine ? (l2 - maxCharsPerLine) * 100 : 0);
      const score = overPenalty + Math.abs(l1 - l2);
      if (score < bestScore) {
        bestScore = score;
        bestSplit = k;
      }
    }
    return [bestSplit, words.length];
  }
  const ends: number[] = [];
  let curLen = 0;
  for (let i = 0; i < words.length; i += 1) {
    const wLen = words[i].length;
    const nextLen = curLen === 0 ? wLen : curLen + 1 + wLen;
    if (curLen > 0 && nextLen > maxCharsPerLine && ends.length + 1 < maxLines) {
      ends.push(i);
      curLen = wLen;
    } else {
      curLen = nextLen;
    }
  }
  ends.push(words.length);
  return ends;
}

function fitsCueLines(words: readonly string[], maxCharsPerLine: number, maxLines: number): boolean {
  if (words.length <= 1) return true;
  const ends = wrapWordsBalanced(words, maxCharsPerLine, maxLines);
  if (ends.length > maxLines) return false;
  let start = 0;
  for (const end of ends) {
    const slice = words.slice(start, end);
    const len = slice.join(" ").length;
    if (len > maxCharsPerLine && slice.length > 1) return false;
    start = end;
  }
  return true;
}

function splitTokensToChunks(
  tokens: readonly CaptionWordInput[],
  maxCharsPerLine: number,
  maxLines: number,
): CaptionWordInput[][] {
  if (tokens.length === 0) return [];
  const words = tokens.map((t) => t.word);
  if (tokens.length === 1 || fitsCueLines(words, maxCharsPerLine, maxLines)) {
    return [[...tokens]];
  }
  const total = words.reduce((acc, w, idx) => acc + w.length + (idx > 0 ? 1 : 0), 0);
  let bestK = Math.max(1, Math.floor(tokens.length / 2));
  let bestDiff = Number.POSITIVE_INFINITY;
  let accLen = 0;
  for (let k = 1; k < tokens.length; k += 1) {
    accLen += words[k - 1].length + (k > 1 ? 1 : 0);
    const diff = Math.abs(accLen - total / 2);
    if (diff < bestDiff) {
      bestDiff = diff;
      bestK = k;
    }
  }
  return [
    ...splitTokensToChunks(tokens.slice(0, bestK), maxCharsPerLine, maxLines),
    ...splitTokensToChunks(tokens.slice(bestK), maxCharsPerLine, maxLines),
  ];
}

function tokenFromWord(word: string): CaptionWordInput {
  return { word, lang: ARABIC_GLYPH_RE.test(word) ? "ar" : "en" };
}

/**
 * Proportionally chunk spoken caption text or timed word tokens into <= 2 balanced lines per cue.
 * Preserves 100% of spoken words (never truncates with slice(0, 2)).
 */
export function chunkCaptionTwoLines(
  wordsOrText: string | readonly CaptionWordInput[],
  opts?: ChunkCaptionOptions,
): CaptionCue<CaptionWordInput>[] {
  const maxCharsPerLine = Math.max(8, Math.floor(assertFinite(opts?.maxCharsPerLine ?? 38, "maxCharsPerLine")));
  const maxLines = Math.max(1, Math.floor(assertFinite(opts?.maxLines ?? 2, "maxLines")));

  let clauseGroups: CaptionWordInput[][];
  if (typeof wordsOrText === "string") {
    const clean = normalizeDisplayAcronyms(wordsOrText, opts?.extraAcronyms).replace(/\s+/g, " ").trim();
    if (!clean) return [];
    const clauses = clean
      .split(CLAUSE_SPLIT_RE)
      .map((c) => c.trim())
      .filter((c) => c.length > 0);
    clauseGroups = clauses.map((c) => c.split(/\s+/).filter(Boolean).map((w) => tokenFromWord(w)));
  } else {
    const merged = mergeTokenAcronyms(wordsOrText, opts?.extraAcronyms);
    if (merged.length === 0) return [];
    clauseGroups = [];
    let current: CaptionWordInput[] = [];
    for (const tok of merged) {
      const cleanedWord = tok.word.trim();
      if (!cleanedWord) continue;
      current.push(
        cleanedWord === tok.word
          ? tok
          : {
              word: cleanedWord,
              start: tok.start,
              end: tok.end,
              lang: tok.lang,
              color: tok.color,
            },
      );
      if (/[.!?\u061b\u061f\u2026;,\u060c]$/.test(cleanedWord)) {
        clauseGroups.push(current);
        current = [];
      }
    }
    if (current.length > 0) clauseGroups.push(current);
  }

  const chunked: CaptionWordInput[][] = [];
  let buf: CaptionWordInput[] = [];
  for (const clause of clauseGroups) {
    if (buf.length > 0 && fitsCueLines([...buf, ...clause].map((t) => t.word), maxCharsPerLine, maxLines)) {
      buf = [...buf, ...clause];
      continue;
    }
    if (buf.length > 0) {
      chunked.push(...splitTokensToChunks(buf, maxCharsPerLine, maxLines));
      buf = [];
    }
    if (fitsCueLines(clause.map((t) => t.word), maxCharsPerLine, maxLines)) {
      buf = [...clause];
    } else {
      chunked.push(...splitTokensToChunks(clause, maxCharsPerLine, maxLines));
    }
  }
  if (buf.length > 0) {
    chunked.push(...splitTokensToChunks(buf, maxCharsPerLine, maxLines));
  }

  return chunked.map((tokens) => {
    const words = tokens.map((t) => t.word);
    const ends = wrapWordsBalanced(words, maxCharsPerLine, maxLines);
    const lines: string[] = [];
    const lineTokens: CaptionWordInput[][] = [];
    let cursor = 0;
    for (const end of ends) {
      const slice = tokens.slice(cursor, end);
      if (slice.length > 0) {
        lineTokens.push(slice);
        lines.push(slice.map((t) => t.word).join(" "));
      }
      cursor = end;
    }
    return {
      lines,
      lineTokens,
      text: lines.join("\n"),
      words,
      tokens,
      start: tokens[0]?.start,
      end: tokens[tokens.length - 1]?.end,
    };
  });
}

export interface BidiRun<T extends CaptionWordInput = CaptionWordInput> {
  readonly dir: "rtl" | "ltr";
  readonly words: readonly T[];
  readonly text: string;
  readonly first: number;
}

/**
 * Group mixed Arabic/English caption tokens into bidi runs.
 * Consecutive Latin/ASCII/acronym tokens merge into one `<bdi dir="ltr">` run while
 * keeping Arabic RTL word order and connected ligatures intact (never splits Arabic chars).
 */
export function groupMixedBidiRuns<T extends CaptionWordInput = CaptionWordInput>(
  words: readonly T[],
): BidiRun<T>[] {
  const runs: Array<{ dir: "rtl" | "ltr"; words: T[]; first: number }> = [];
  for (let i = 0; i < words.length; i += 1) {
    const tok = words[i];
    const hasArabic = ARABIC_GLYPH_RE.test(tok.word);
    const isNeutral = !hasArabic && NEUTRAL_PUNCT_RE.test(tok.word);
    let dir: "rtl" | "ltr";
    if (hasArabic) {
      dir = "rtl";
    } else if (isNeutral) {
      dir = runs.length > 0 ? runs[runs.length - 1].dir : tok.lang === "en" ? "ltr" : "rtl";
    } else {
      dir = "ltr";
    }
    const last = runs[runs.length - 1];
    if (last && last.dir === "ltr" && dir === "ltr") {
      last.words.push(tok);
    } else {
      runs.push({ dir, words: [tok], first: i });
    }
  }
  return runs.map((r) => ({
    dir: r.dir,
    words: r.words,
    text: r.words.map((w) => w.word).join(" "),
    first: r.first,
  }));
}

/** Find active caption cue using the cue's [start, end] span so tiny inter-word gaps never flicker off. */
export function findActiveCaptionCue<T extends CaptionWordInput>(
  cues: readonly CaptionCue<T>[],
  currentTime: number,
): CaptionCue<T> | undefined {
  return cues.find((cue) => {
    if (cue.start !== undefined && cue.end !== undefined) {
      return currentTime >= cue.start && currentTime <= cue.end;
    }
    return cue.tokens.some(
      (tok) => tok.start !== undefined && tok.end !== undefined && currentTime >= tok.start && currentTime <= tok.end,
    );
  });
}

// === CALIBER_V21_REACT_COMPONENTS ===

export interface CaliberSafeStageProps {
  readonly variant: "portrait9x16" | "landscape16x9";
  readonly youtubeHosted?: boolean;
  readonly children: React.ReactNode;
  readonly style?: React.CSSProperties;
}

/** Safe-zone wrapper matching `shared/house-standards.json` using logical CSS properties only. */
export const CaliberSafeStage: React.FC<CaliberSafeStageProps> = ({
  variant,
  youtubeHosted = true,
  children,
  style,
}) => {
  if (variant === "portrait9x16") {
    const z = CALIBER_SAFE_ZONES.portrait9x16;
    return (
      <div
        data-caliber-geometry={CALIBER_V21_GEOMETRY}
        data-safe-zone="9x16"
        style={{
          position: "absolute",
          insetInlineStart: z.stageXBounds[0],
          insetInlineEnd: z.width - z.stageXBounds[1],
          top: z.bodyYBounds[0],
          bottom: z.height - z.bodyYBounds[1],
          boxSizing: "border-box",
          ...style,
        }}
      >
        {children}
      </div>
    );
  }
  const z = CALIBER_SAFE_ZONES.landscape16x9;
  const bottomMargin = youtubeHosted ? Math.max(z.bottom, z.youtubeHostedBottomMin) : z.bottom;
  return (
    <div
      data-caliber-geometry={CALIBER_V21_GEOMETRY}
      data-safe-zone="16x9"
      style={{
        position: "absolute",
        insetInlineStart: z.left,
        insetInlineEnd: z.right,
        top: z.top,
        bottom: bottomMargin,
        boxSizing: "border-box",
        ...style,
      }}
    >
      {children}
    </div>
  );
};

export interface CaliberHudTickProps {
  readonly label: string;
  readonly value: string;
  readonly accent?: string;
}

/** Law [17] FrequencyZeroGate HUD tick: strictly 0-frame hard-cut, zero animation. */
export const CaliberHudTick: React.FC<CaliberHudTickProps> = ({
  label,
  value,
  accent = CALIBER_V21_NEUTRAL_TOKENS.voxelEmerald,
}) => {
  const gate = resolveFrequencyZeroGateFrame({ highFrequency: true });
  return (
    <div
      data-law="17-FrequencyZeroGate"
      data-duration-frames={gate.durationFrames}
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: 8,
        paddingInline: 12,
        paddingBlock: 6,
        borderRadius: 6,
        backgroundColor: CALIBER_V21_NEUTRAL_TOKENS.raisedDark,
        border: `1px solid ${CALIBER_V21_NEUTRAL_TOKENS.darkKeyline}`,
        color: CALIBER_V21_NEUTRAL_TOKENS.canvas,
        fontSize: 20,
        fontVariantNumeric: "tabular-nums slashed-zero",
        transition: "none",
      }}
    >
      <span style={{ color: CALIBER_V21_NEUTRAL_TOKENS.keyline }}>{label}</span>
      <span style={{ color: accent, fontWeight: 600 }}>{value}</span>
    </div>
  );
};

export interface CaliberV21TemplateProps {
  readonly title: string;
  readonly caption?: string | readonly CaptionWordInput[];
  readonly hudValue?: string;
  readonly dir?: "ltr" | "rtl";
  readonly reducedMotion?: boolean;
  readonly theme?: "light" | "dark";
  readonly youtubeHosted?: boolean;
  readonly children?: React.ReactNode;
}

const CaliberTemplateBody: React.FC<{
  readonly variant: "portrait9x16" | "landscape16x9";
  readonly props: CaliberV21TemplateProps;
}> = ({ variant, props }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const dir = props.dir ?? "rtl";
  const isDark = (props.theme ?? "dark") === "dark";
  const reveal = resolveMaskedDirectionalRevealFrame(frame, fps, {
    durationMs: 300,
    direction: dir,
    reducedMotion: props.reducedMotion,
  });
  const cues = props.caption
    ? chunkCaptionTwoLines(props.caption, {
        maxCharsPerLine: variant === "portrait9x16" ? 36 : 44,
        maxLines: 2,
      })
    : [];
  const hasTimedCues = cues.some((cue) => cue.start !== undefined && cue.end !== undefined);
  const activeCue = hasTimedCues ? findActiveCaptionCue(cues, frame / fps) ?? cues[0] : cues[0];
  const bg = isDark ? CALIBER_V21_NEUTRAL_TOKENS.obsidian : CALIBER_V21_NEUTRAL_TOKENS.canvas;
  const surface = isDark ? CALIBER_V21_NEUTRAL_TOKENS.raisedDark : CALIBER_V21_NEUTRAL_TOKENS.canvas;
  const ink = isDark ? CALIBER_V21_NEUTRAL_TOKENS.canvas : CALIBER_V21_NEUTRAL_TOKENS.obsidian;
  const border = isDark ? CALIBER_V21_NEUTRAL_TOKENS.darkKeyline : CALIBER_V21_NEUTRAL_TOKENS.keyline;

  return (
    <div
      dir={dir}
      data-design-system={CALIBER_V21_DESIGN_SYSTEM}
      data-brand={CALIBER_V21_DEFAULT_BRAND}
      style={{
        position: "relative",
        width: variant === "portrait9x16" ? CALIBER_SAFE_ZONES.portrait9x16.width : CALIBER_SAFE_ZONES.landscape16x9.width,
        height: variant === "portrait9x16" ? CALIBER_SAFE_ZONES.portrait9x16.height : CALIBER_SAFE_ZONES.landscape16x9.height,
        backgroundColor: bg,
        color: ink,
        overflow: "hidden",
      }}
    >
      {/* Header-chrome safe layout: never renders synthetic camera-notch dots or redundant corner badges over live TopAppBar. */}
      <CaliberSafeStage
        variant={variant}
        youtubeHosted={props.youtubeHosted ?? true}
        style={{
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
          gap: 16,
        }}
      >
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            gap: 12,
            clipPath: reveal.clipPath,
            paddingInline: 24,
            paddingBlock: 20,
            borderRadius: 12,
            backgroundColor: surface,
            border: `1px solid ${border}`,
          }}
        >
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
            <h1 style={{ margin: 0, fontSize: variant === "portrait9x16" ? 42 : 48, lineHeight: 1.15, textAlign: "start" }}>
              {normalizeDisplayAcronyms(props.title)}
            </h1>
            {props.hudValue !== undefined ? <CaliberHudTick label={CALIBER_V21_DEFAULT_BRAND} value={props.hudValue} /> : null}
          </div>
          {props.children}
        </div>

        {activeCue ? (
          <div
            data-caption-lines={activeCue.lines.length}
            style={{
              maxWidth: "100%",
              boxSizing: "border-box",
              paddingInline: 24,
              paddingBlock: 14,
              borderRadius: 10,
              backgroundColor: CALIBER_V21_NEUTRAL_TOKENS.obsidian,
              border: `1px solid ${CALIBER_V21_NEUTRAL_TOKENS.darkKeyline}`,
              color: CALIBER_V21_NEUTRAL_TOKENS.canvas,
              textAlign: "start",
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: 6,
            }}
          >
            {activeCue.lineTokens.map((line, lineIdx) => (
              <div
                key={`line-${lineIdx}`}
                style={{
                  maxWidth: "100%",
                  boxSizing: "border-box",
                  display: "flex",
                  flexWrap: "wrap",
                  justifyContent: "center",
                  alignItems: "baseline",
                  gap: 10,
                }}
              >
                {groupMixedBidiRuns(line).map((run, runIdx) =>
                  run.dir === "ltr" ? (
                    <bdi key={`run-${runIdx}`} dir="ltr" style={{ unicodeBidi: "isolate" }}>
                      {run.text}
                    </bdi>
                  ) : (
                    <span key={`run-${runIdx}`} dir="rtl">
                      {run.text}
                    </span>
                  ),
                )}
              </div>
            ))}
          </div>
        ) : null}
      </CaliberSafeStage>
    </div>
  );
};

export const CaliberV21ShortTemplate: React.FC<CaliberV21TemplateProps> = (props) => (
  <CaliberTemplateBody variant="portrait9x16" props={props} />
);

export const CaliberV21LandscapeTemplate: React.FC<CaliberV21TemplateProps> = (props) => (
  <CaliberTemplateBody variant="landscape16x9" props={props} />
);
