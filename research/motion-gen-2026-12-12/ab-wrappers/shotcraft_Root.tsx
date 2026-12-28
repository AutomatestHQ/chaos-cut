// Scratch wrapper used for the A/B (not a skill file). Sits next to a copy of video-shotcraft/demos (Apache-2.0) on the GPU workstation.
// Wrapper (ours): Video ShotCraft's MarkerUnderlineTitle is a 1920x1080 composition; it is shown inside a 1080x1920 frame at 0.5625 scale (full width, letterboxed) so it can sit next to our vertical opener.
import React from "react";
import { AbsoluteFill, Composition } from "remotion";
import { MarkerUnderlineTitle, MARKER_UNDERLINE_TITLE_DURATION } from "./demos/typography/marker-underline-title/MarkerUnderlineTitle";
const S = 1080 / 1920;
const Vertical: React.FC = () => (
  <AbsoluteFill style={{ background: "#000" }}>
    <div style={{ position: "absolute", left: 0, top: (1920 - 1080 * S) / 2, width: 1920, height: 1080, transform: "scale(" + S + ")", transformOrigin: "top left" }}>
      <MarkerUnderlineTitle />
    </div>
  </AbsoluteFill>
);
export const Root: React.FC = () => (
  <>
    <Composition id="ShotcraftMarkerVertical" component={Vertical} width={1080} height={1920} fps={30} durationInFrames={MARKER_UNDERLINE_TITLE_DURATION} />
    <Composition id="ShotcraftMarkerNative" component={MarkerUnderlineTitle} width={1920} height={1080} fps={30} durationInFrames={MARKER_UNDERLINE_TITLE_DURATION} />
  </>
);
