// Phrase-chunk karaoke caption: one short phrase at a time, active word takes its emphasis colour (no size change), inline LTR terms isolated.
// Times come from words.json on the EDITED timeline (word-captions-arabic-english). Never put a caption over the end card.
import React from "react";
import { useCurrentFrame, useVideoConfig } from "remotion";
import { AR_FONT, LATIN_FONT } from "./fonts";
import house from "../public/brand/house-standards.json";
import { COLOR, EMPH, G, KIT, SHADOW } from "./theme";
import { buildChunks as buildChunksPure, captionBox, captionDimOpacity, captionLayoutForChunk, captionPlateRgb, CAPTION_DIM_OPACITY, type Shot } from "./layout.ts";
import { bidiRuns } from "./bidiRuns";

export interface WordToken { word: string; start: number; end: number; lang: "ar" | "en"; emph?: string /* key of EMPH, e.g. "hot" */ }
export interface Chunk { from: number; to: number; words: WordToken[] }

// groups = [first, last] word indexes per phrase (3-4 Arabic words, <= ~2 lines). A chunk stays up until the next starts, max caption.tailS of tail.
export const buildChunks = (words: WordToken[], groups: [number, number][], total: number): Chunk[] => buildChunksPure(words, groups, total, G.L.caption.tailS);

// Script of a word from its letters (not only the ASR lang tag): any Arabic letter makes it an Arabic run.
export const isLatinWord = (t: { word: string; lang: string }) => !/[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]/.test(t.word) && /[A-Za-z0-9]/.test(t.word);
// Matched pair sizing (house typography.pair): Latin px = Arabic px * latin_size_ratio of the kit's style pack, so x-heights match.
const PAIR = (house as any).typography.pair;
export const latinSizeRatio = (): number => KIT.fonts.latin_size_ratio ?? PAIR.latin_size_ratio[KIT.style_pack] ?? 1;

export const BORDER_WIDTH = 1.5;

let _measureCtx: CanvasRenderingContext2D | null | undefined;
function getMeasureCtx(): CanvasRenderingContext2D | null {
  if (_measureCtx !== undefined) return _measureCtx;
  if (typeof document === "undefined") {
    _measureCtx = null;
    return null;
  }
  const canvas = document.createElement("canvas");
  _measureCtx = canvas.getContext("2d");
  return _measureCtx;
}

export function normalizeWordSidebearings(text: string, fontFamily: string, fontPx: number, fontWeight: string | number, targetGapPx = 15): { marginLeft: number; marginRight: number } {
  const ctx = getMeasureCtx();
  if (!ctx) return { marginLeft: targetGapPx, marginRight: targetGapPx };
  ctx.font = `${fontWeight} ${fontPx}px ${fontFamily}`;
  const m = ctx.measureText(text);
  const adv = m.width;
  if (!(adv > 0) || typeof m.actualBoundingBoxLeft !== "number" || typeof m.actualBoundingBoxRight !== "number") {
    return { marginLeft: targetGapPx, marginRight: targetGapPx };
  }
  const inkW = m.actualBoundingBoxRight + m.actualBoundingBoxLeft;
  const rsb = Math.max(0, adv - inkW);
  const lsb = Math.max(0, m.actualBoundingBoxLeft);
  return {
    marginLeft: Math.max(4, Math.round(targetGapPx - Math.min(8, lsb * 0.5))),
    marginRight: Math.max(4, Math.round(targetGapPx - Math.min(8, rsb * 0.5))),
  };
}

const Word: React.FC<{ t: WordToken; time: number; fps: number }> = ({ t, time, fps }) => {
  const active = time >= t.start && time < t.end, spoken = time >= t.end, en = isLatinWord(t);
  const col = t.emph ? EMPH[t.emph] : undefined;
  const fill = active ? col || COLOR.gold : spoken && col ? col : COLOR.text;
  const fontFamily = en ? LATIN_FONT : AR_FONT;
  const fontPx = en ? Math.round(G.L.caption.fontPx * latinSizeRatio()) : G.L.caption.fontPx;
  const fontWeight = en ? PAIR.weight.latin : PAIR.weight.arabic;
  const margins = normalizeWordSidebearings(t.word, fontFamily, fontPx, fontWeight, 15);
  const dimOpacity = captionDimOpacity(KIT) ?? CAPTION_DIM_OPACITY;
  // bdi + unicode-bidi:isolate keeps inline Latin terms (a game/product name) LTR and un-reordered inside an RTL line.
  // Equalised glyph ink gap around every word (target 15 px via Canvas ink-sidebearing compensation) and one shared baseline.
  return <bdi dir={en ? "ltr" : "rtl"} data-script={en ? "latin" : "ar"} style={{ display: "inline-block", unicodeBidi: "isolate", fontFamily,
    fontSize: fontPx, fontWeight, color: fill, opacity: active || spoken ? 1 : dimOpacity,
    textShadow: SHADOW(5), marginLeft: margins.marginLeft, marginRight: margins.marginRight, verticalAlign: "baseline" }}>{t.word}</bdi>;
};

// The plate is drawn inside layout.ts captionBox (height capped at caption.maxLines, overflow clipped), the box export_overlays.ts exports.
export const PhraseCaption: React.FC<{ chunks: Chunk[]; shots?: Shot[] }> = ({ chunks, shots = [] }) => {
  const frame = useCurrentFrame(), { fps } = useVideoConfig(), time = frame / fps;
  const c = chunks.find((k) => time >= k.from && time < k.to);
  if (!c) return null;
  const layout = captionLayoutForChunk(shots, c);
  const enter = Math.min(1, ((time - c.from) * fps) / 3), box = captionBox(G, layout), cap = G.L.caption;
  const renderRuns = (words: WordToken[]) => bidiRuns(words).map((r, i) => r.dir === "ltr"
    ? <bdi key={i} dir="ltr" style={{ unicodeBidi: "isolate", display: "inline-block" }}>{r.words.map((w, j) => <Word key={j} t={w} time={time} fps={fps} />)}</bdi>
    : r.words.map((w, j) => <Word key={`${i}-${j}`} t={w} time={time} fps={fps} />));
  const plateRgb = captionPlateRgb(KIT);
  const plateBg = `rgba(${plateRgb[0]},${plateRgb[1]},${plateRgb[2]},0.86)`;
  const extraRow = c.words.length >= 6 ? c.words.slice(Math.ceil(c.words.length / 2)) : null;
  const firstRow = extraRow ? c.words.slice(0, Math.ceil(c.words.length / 2)) : c.words;
  return (
    <div style={{ position: "absolute", left: box.x, width: box.w, top: box.y, height: box.h, display: "flex", alignItems: "flex-end", justifyContent: "center", boxSizing: "border-box" }}>
      <div dir="rtl" lang="ar" style={{ width: box.w - BORDER_WIDTH * 2, textAlign: "center", backgroundColor: plateBg, border: `${BORDER_WIDTH}px solid ${COLOR.line}`,
        boxShadow: `${cap.shadow}px ${cap.shadow}px 0 ${COLOR.shadow}`, padding: `${cap.padTop}px 14px ${cap.padBottom}px`, lineHeight: cap.lineHeight,
        maxWidth: box.w - cap.shadow - BORDER_WIDTH * 2, maxHeight: box.h - cap.shadow - 3, overflow: "hidden", boxSizing: "border-box",
        display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center",
        transform: `translateY(${-BORDER_WIDTH}px) scale(${0.94 + 0.06 * enter})`, transformOrigin: "50% 100%", opacity: 0.4 + 0.6 * enter,
        textWrap: "balance" /* equal-length lines: a 4 + 2 word wrap fails text_alignment line_balance and line_pitch */ } as React.CSSProperties}>
        {/* consecutive Latin words share ONE ltr run, otherwise the RTL line reverses a multi-word term (bidiRuns.ts) */}
        {extraRow ? (
          <>
            <div style={{ width: "100%", textAlign: "center", textWrap: "balance" } as React.CSSProperties}>{renderRuns(firstRow)}</div>
            <div style={{ width: "100%", textAlign: "center", textWrap: "balance" } as React.CSSProperties}>{renderRuns(extraRow)}</div>
          </>
        ) : (
          <div style={{ width: "100%", textAlign: "center", whiteSpace: c.words.length <= 4 ? "nowrap" : undefined, textWrap: "balance" } as React.CSSProperties}>
            {bidiRuns(c.words).map((r, i) => r.dir === "ltr"
              ? <bdi key={i} dir="ltr" style={{ unicodeBidi: "isolate", display: "inline-block" }}>{r.words.map((w, j) => <Word key={j} t={w} time={time} fps={fps} />)}</bdi>
              : r.words.map((w, j) => <Word key={`${i}-${j}`} t={w} time={time} fps={fps} />))}
          </div>
        )}
      </div>
    </div>
  );
};
