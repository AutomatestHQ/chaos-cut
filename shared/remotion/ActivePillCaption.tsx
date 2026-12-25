import React from "react";
import { spring, useCurrentFrame, useVideoConfig } from "remotion";

export interface PillWord {
  word: string;
  start: number;
  end: number;
}

export interface ActivePillChunk {
  pillIndex: number;
  startSec: number;
  endSec: number;
  startFrame: number;
  endFrame: number;
  direction?: "ltr" | "rtl";
  highlightHex?: string;
  words: PillWord[];
}

const RTL_RE = /[\u0591-\u07FF\u08A0-\u08FF\uFB1D-\uFDFD\uFE70-\uFEFC]/;

export const ActivePillCaption: React.FC<{
  pills: ActivePillChunk[];
  highlightHex?: string;
  pillBackground?: string;
  direction?: "ltr" | "rtl";
  bottomOffsetPx?: number;
  fontSizePx?: number;
}> = ({
  pills,
  highlightHex = "#FFD54F",
  pillBackground = "rgba(15, 23, 42, 0.86)",
  direction,
  bottomOffsetPx = 425,
  fontSizePx = 64,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const sec = frame / fps;
  const pill = pills.find((p) => frame >= p.startFrame && frame < p.endFrame);
  if (!pill) return null;

  const dir =
    pill.direction ??
    direction ??
    (RTL_RE.test(pill.words.map((w) => w.word).join(" ")) ? "rtl" : "ltr");
  const pop = spring({
    frame: frame - pill.startFrame,
    fps,
    config: { damping: 16, stiffness: 220, mass: 0.7 },
  });
  let activeIdx = pill.words.findIndex((w) => sec >= w.start && sec < w.end);
  if (activeIdx === -1) {
    for (let i = pill.words.length - 1; i >= 0; i--) {
      if (sec >= pill.words[i].start) {
        activeIdx = i;
        break;
      }
    }
  }
  const activeColor = pill.highlightHex ?? highlightHex;

  return (
    <div
      style={{
        position: "absolute",
        left: 80,
        right: 140,
        bottom: bottomOffsetPx,
        display: "flex",
        justifyContent: "center",
        pointerEvents: "none",
      }}
    >
      <div
        dir={dir}
        style={{
          display: "inline-flex",
          flexWrap: "wrap",
          gap: 14,
          alignItems: "baseline", // one shared baseline for every word (house text_alignment.*)
          justifyContent: "center",
          padding: "16px 30px",
          borderRadius: 20,
          backgroundColor: pillBackground,
          backdropFilter: "blur(12px)",
          border: "3px solid #334155",
          unicodeBidi: "plaintext",
          transform: `translateY(${(1 - pop) * 10}px) scale(${0.96 + 0.04 * pop})`,
        }}
      >
        {pill.words.map((w, i) => {
          const on = i === activeIdx;
          return (
            <span
              key={`${pill.pillIndex}-${i}`}
              style={{
                fontFamily: dir === "rtl" ? "'Handjet', sans-serif" : "'Press Start 2P', monospace",
                fontSize: fontSizePx,
                fontWeight: 800,
                padding: "2px 12px", // the same slot for every word: the highlight must not change layout or word spacing
                lineHeight: 1.2,
                borderRadius: 10,
                color: on ? "#111111" : "#FFFFFF",
                backgroundColor: on ? activeColor : "transparent",
                textShadow: on ? "none" : "4px 4px 0px #111111",
              }}
            >
              {w.word}
            </span>
          );
        })}
      </div>
    </div>
  );
};
