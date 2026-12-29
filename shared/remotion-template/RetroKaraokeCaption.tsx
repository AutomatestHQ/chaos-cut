import React from "react";
import { useCurrentFrame, useVideoConfig } from "remotion";
import {
  CALIBER_SAFE_ZONES,
  CALIBER_V21_NEUTRAL_TOKENS,
  chunkCaptionTwoLines,
  findActiveCaptionCue,
  groupMixedBidiRuns,
  resolveFrequencyZeroGateFrame,
  type CaptionWordInput,
} from "./CaliberV21Template";

export interface WordToken {
  word: string;
  start: number;
  end: number;
  lang: "ar" | "en";
  color?: string;
}

export const RetroKaraokeCaption: React.FC<{
  words: WordToken[];
  defaultHighlight?: string;
  extraAcronyms?: Readonly<Record<string, string>>;
  maxCharsPerLine?: number;
  orientation?: "portrait9x16" | "landscape16x9";
  youtubeHosted?: boolean;
}> = ({
  words,
  defaultHighlight = CALIBER_V21_NEUTRAL_TOKENS.voxelEmerald,
  extraAcronyms,
  maxCharsPerLine,
  orientation = "portrait9x16",
  youtubeHosted = true,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const currentTime = frame / fps;
  const tickGate = resolveFrequencyZeroGateFrame({ highFrequency: true });

  const cpl = maxCharsPerLine ?? (orientation === "portrait9x16" ? 34 : 44);
  const cues = chunkCaptionTwoLines(words, { maxCharsPerLine: cpl, maxLines: 2, extraAcronyms });
  const activeCue = findActiveCaptionCue(cues, currentTime);
  if (!activeCue) return null;

  const isPortrait = orientation === "portrait9x16";
  const maxLineChars = Math.max(1, ...activeCue.lines.map((line) => line.length));
  const arFontSize = isPortrait
    ? Math.min(66, Math.max(36, Math.floor(1500 / Math.max(22, maxLineChars))))
    : 66;
  const enFontSize = isPortrait
    ? Math.min(38, Math.max(24, Math.floor(880 / Math.max(22, maxLineChars))))
    : 38;
  const sideStart = isPortrait
    ? CALIBER_SAFE_ZONES.portrait9x16.stageXBounds[0]
    : CALIBER_SAFE_ZONES.landscape16x9.left;
  const sideEnd = isPortrait
    ? CALIBER_SAFE_ZONES.portrait9x16.width - CALIBER_SAFE_ZONES.portrait9x16.stageXBounds[1]
    : CALIBER_SAFE_ZONES.landscape16x9.right;
  const bottomOffset = isPortrait
    ? CALIBER_SAFE_ZONES.portrait9x16.height - CALIBER_SAFE_ZONES.portrait9x16.bodyYBounds[1] + 120
    : youtubeHosted
      ? Math.max(CALIBER_SAFE_ZONES.landscape16x9.bottom, CALIBER_SAFE_ZONES.landscape16x9.youtubeHostedBottomMin)
      : CALIBER_SAFE_ZONES.landscape16x9.bottom;

  const renderToken = (token: CaptionWordInput, key: string) => {
    const isActive =
      token.start !== undefined &&
      token.end !== undefined &&
      currentTime >= token.start &&
      currentTime <= token.end;
    const isSpoken = token.end !== undefined && currentTime > token.end;
    return (
      <span
        key={key}
        style={{
          display: "inline-block",
          fontFamily:
            token.lang === "en"
              ? "'Press Start 2P', monospace"
              : "'Handjet', sans-serif",
          fontSize: token.lang === "en" ? enFontSize : arFontSize,
          fontWeight: 800,
          color: isActive ? token.color || defaultHighlight : CALIBER_V21_NEUTRAL_TOKENS.canvas,
          opacity: isActive || isSpoken ? 1 : 0.78,
          textShadow: `4px 4px 0px ${CALIBER_V21_NEUTRAL_TOKENS.obsidian}`,
          lineHeight: 1.2,
          transition: "none",
        }}
      >
        {token.word}
      </span>
    );
  };

  return (
    <div
      dir="rtl"
      data-caption-lines={activeCue.lines.length}
      data-duration-frames={tickGate.durationFrames}
      style={{
        position: "absolute",
        insetInlineStart: sideStart,
        insetInlineEnd: sideEnd,
        bottom: bottomOffset,
        maxWidth: "100%",
        boxSizing: "border-box",
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        gap: 8,
        paddingInline: 24,
        paddingBlock: 14,
        backgroundColor: "rgba(15, 23, 42, 0.88)",
        border: `3px solid ${CALIBER_V21_NEUTRAL_TOKENS.darkKeyline}`,
        boxShadow: `5px 5px 0px ${CALIBER_V21_NEUTRAL_TOKENS.obsidian}`,
        unicodeBidi: "plaintext",
        zIndex: 30,
      }}
    >
      {activeCue.lineTokens.map((line, lineIdx) => (
        <div
          key={`line-${lineIdx}`}
          style={{
            maxWidth: "100%",
            display: "flex",
            flexWrap: "wrap",
            justifyContent: "center",
            alignItems: "baseline", // one shared baseline across Arabic and Latin words (house text_alignment.*)
            gap: "14px",
          }}
        >
          {groupMixedBidiRuns(line).map((run, runIdx) =>
            run.dir === "ltr" ? (
              <bdi
                key={`run-${lineIdx}-${runIdx}`}
                dir="ltr"
                style={{
                  display: "inline-flex",
                  alignItems: "baseline",
                  gap: "10px",
                  unicodeBidi: "isolate",
                }}
              >
                {run.words.map((tok, wi) => renderToken(tok, `${tok.start}-${lineIdx}-${runIdx}-${wi}`))}
              </bdi>
            ) : (
              run.words.map((tok, wi) => renderToken(tok, `${tok.start}-${lineIdx}-${runIdx}-${wi}`))
            ),
          )}
        </div>
      ))}
    </div>
  );
};
