// Animated title opener (own code) in the brand title font (brand-kit fonts.title; Handjet for retro). Words enter with a blur-in, rise and settle, then breathe slowly; the exit is
// shorter than the entrance. Arabic is animated per WORD, never per glyph: splitting a cursive word into spans breaks the
// joins (reproduced in cinetic's BlurSweep, which splits per letter and is Latin-only). Per-letter reveal is available for
// Latin words only. Inline Latin terms in an Arabic line keep one LTR run (bidiRuns). Everything is a pure function of the frame
// (no CSS animation, no Math.random, no Date): seek-safe, so a re-render is byte-stable and nothing flickers on scrub.
// Idea credit: the blur-sweep entrance of Leonxlnx/cinetic (MIT); no code was copied.
import React from "react";
import { AbsoluteFill, useCurrentFrame, useVideoConfig } from "remotion";
import { bidiRuns } from "./bidiRuns";
import { TITLE_FONT, ensureTitleFont } from "./brandFont";
import { OpenerLine, OpenerWord, clamp01, easeInCubic, easeOutExpo, safeBox, settleFrame, wordStartFrames } from "./openerMath";
import house from "../public/brand/house-standards.json"; // copied from shared/house-standards.json: the one safe-zone and stagger source

export interface TitleOpenerProps {
  lines: OpenerLine[];
  /** Total frames the opener stays up (entrance + hold + exit). */
  durationInFrames: number;
  fontSize?: number;
  color?: string;
  accent?: string;
  shadow?: string;
  enterFrames?: number;
  /** Latin words only: reveal letter by letter inside the word. Ignored for Arabic. */
  letterReveal?: boolean;
  sidePad?: number;
}

const WordSpan: React.FC<{ w: OpenerWord; start: number; enter: number; exit: number; end: number; color: string; accent: string; letterReveal: boolean; size: number }> =
  ({ w, start, enter, exit, end, color, accent, letterReveal, size }) => {
    const frame = useCurrentFrame();
    const pIn = easeOutExpo((frame - start) / enter);
    const pOut = easeInCubic((frame - (end - exit)) / exit);
    const p = pIn * (1 - pOut);
    const rise = (1 - pIn) * 0.32 * size - pOut * 0.12 * size;
    const blur = (1 - pIn) * 14 + pOut * 8;
    const breathe = frame > start + enter ? Math.sin((frame - start) / 10) * 0.035 * size : 0; // slow idle (period about 2 s): the first version moved 0.045 px a frame and rendered identical frames, caught by opener_frames_check
    const style: React.CSSProperties = {
      display: "inline-block", whiteSpace: "pre", opacity: clamp01(p * 1.4),
      color: w.emphasis ? accent : color,
      transform: `translateY(${rise + breathe}px) scale(${1 + (1 - pIn) * 0.06})`,
      filter: blur > 0.2 ? `blur(${blur}px)` : "none",
    };
    // RTL-SAFE: per-glyph spans only when lang === "en"; Arabic stays one span so the joins survive.
    if (letterReveal && w.lang === "en") {
      return (
        <span style={{ ...style, opacity: 1, filter: "none", transform: `translateY(${breathe}px)` }}>
          {Array.from(w.word).map((ch, i) => {
            const q = easeOutExpo((frame - start - i) / enter);
            const o = clamp01(q * 1.4) * (1 - pOut);
            return <span key={i} style={{ display: "inline-block", opacity: o, transform: `translateY(${(1 - q) * 0.3 * size}px)`, filter: q < 0.98 ? `blur(${(1 - q) * 10}px)` : "none" }}>{ch}</span>;
          })}
        </span>
      );
    }
    return <span style={style}>{w.word}</span>;
  };

export const HandjetTitleOpener: React.FC<TitleOpenerProps> = ({
  lines, durationInFrames, fontSize = 150, color = "#F4F1DE", accent = "#FFD23F", shadow = "#1B1B3A", enterFrames = 14, letterReveal = false, sidePad = 64,
}) => {
  ensureTitleFont();
  const { fps, width, height } = useVideoConfig();
  const zones = (house as any).safe_zones_1080x1920 as { top: number; bottom: number; right: number; left: number };
  const range = (house as any).motion.word_stagger_ms as number[];
  const stagger = (range[0] + range[1]) / 2; // middle of the house range: the low end floors to one frame at 30 fps
  const box = safeBox(zones, width, height);
  const starts = wordStartFrames(lines, fps, stagger, 0);
  const exit = Math.max(1, Math.round(enterFrames * 0.55)); // exit to entrance ratio, house motion.exit_to_entrance_ratio
  void settleFrame; // exported for the QA window; the layout itself does not need it
  return (
    <AbsoluteFill>
      <div style={{ position: "absolute", left: box.left + sidePad, width: box.right - box.left - 2 * sidePad, top: box.top, height: box.bottom - box.top,
        display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: fontSize * 0.12,
        fontFamily: TITLE_FONT, fontWeight: 700, fontSize, lineHeight: 1.05, textAlign: "center", textShadow: `6px 6px 0 ${shadow}` }}>
        {lines.map((line, li) => {
          const hasAr = line.words.some((w) => w.lang === "ar");
          return (
            <div key={li} dir={hasAr ? "rtl" : "ltr"} style={{ display: "flex", flexWrap: "wrap", justifyContent: "center", columnGap: fontSize * 0.28, maxWidth: "100%" }}>
              {bidiRuns(line.words).map((run) => (
                <span key={run.first} dir={run.dir} style={{ unicodeBidi: "isolate", display: "inline-flex", columnGap: fontSize * 0.28 }}>
                  {run.words.map((w, wi) => {
                    const idx = line.words.indexOf(w);
                    return <WordSpan key={wi} w={w} start={starts[li][idx]} enter={enterFrames} exit={exit} end={durationInFrames} color={color} accent={accent} letterReveal={letterReveal} size={fontSize} />;
                  })}
                </span>
              ))}
            </div>
          );
        })}
      </div>
    </AbsoluteFill>
  );
};
