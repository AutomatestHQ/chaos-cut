// Example composition: 1080x1920, 30 fps, 100 frames. Solid plate on purpose so opener_frames_check.py can find the ink.
import React from "react";
import { AbsoluteFill, Composition } from "remotion";
import { HandjetTitleOpener } from "./HandjetTitleOpener";

const LINES = [
  { words: [{ word: "ONE", lang: "en" as const }, { word: "MORE", lang: "en" as const }, { word: "GAME", lang: "en" as const, emphasis: true }] },
  { words: [{ word: "لعبة", lang: "ar" as const }, { word: "واحدة", lang: "ar" as const }, { word: "كمان", lang: "ar" as const, emphasis: true }] },
  { words: [{ word: "أحدث", lang: "ar" as const }, { word: "SHAFT", lang: "en" as const }, { word: "Engine", lang: "en" as const }] },
];

const Example: React.FC = () => (
  <AbsoluteFill style={{ background: "#0B0B1A" }}>
    <HandjetTitleOpener lines={LINES} durationInFrames={100} fontSize={120} letterReveal />
  </AbsoluteFill>
);

export const Root: React.FC = () => (
  <Composition id="HandjetTitleOpenerExample" component={Example} width={1080} height={1920} fps={30} durationInFrames={100} />
);
