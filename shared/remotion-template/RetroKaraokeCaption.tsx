import React from "react";
import { useCurrentFrame, useVideoConfig } from "remotion";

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
}> = ({ words, defaultHighlight = "#FFD54F" }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const currentTime = frame / fps;

  const activeIdx = words.findIndex((w) => currentTime >= w.start && currentTime <= w.end);
  if (activeIdx < 0) return null;
  const windowStart = Math.floor(activeIdx / 3) * 3;
  const visibleWords = words.slice(windowStart, windowStart + 3);

  return (
    <div
      dir="rtl"
      style={{
        position: "absolute",
        left: 160,
        right: 160,
        top: 1265,
        display: "flex",
        flexWrap: "wrap",
        justifyContent: "center",
        alignItems: "baseline", // one shared baseline across Arabic and Latin words (house text_alignment.*)
        gap: "14px",
        padding: "14px 24px",
        backgroundColor: "rgba(20, 24, 28, 0.86)",
        border: "3px solid #3A3F40",
        boxShadow: "5px 5px 0px #111111",
        unicodeBidi: "plaintext",
        zIndex: 30,
      }}
    >
      {visibleWords.map((token, i) => {
        const isActive = currentTime >= token.start && currentTime <= token.end;
        const isSpoken = currentTime > token.end;
        return (
          <span
            key={`${token.start}-${i}`}
            dir={token.lang === "en" ? "ltr" : "rtl"}
            style={{
              display: "inline-block",
              fontFamily:
                token.lang === "en"
                  ? "'Press Start 2P', monospace"
                  : "'Handjet', sans-serif",
              fontSize: token.lang === "en" ? 38 : 66,
              fontWeight: 800,
              color: isActive ? token.color || defaultHighlight : "#FFFFFF",
              opacity: isActive || isSpoken ? 1 : 0.78,
              textShadow: "4px 4px 0px #111111",
              lineHeight: 1.2,
            }}
          >
            {token.word}
          </span>
        );
      })}
    </div>
  );
};
