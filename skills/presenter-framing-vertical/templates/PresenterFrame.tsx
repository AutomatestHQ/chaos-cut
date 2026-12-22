// Presenter video (raw or matte-composited) framed the way that never crops more than the camera did:
// anchored to the TOP of the source (objectPosition 50% 0%) and every zoom grows from the TOP edge (transformOrigin 50% 0%).
// Do not shrink the person to fake headroom (exposes a flat clipped-hair edge and hard side edges). Measure first: presenter-matting/scripts/matte_headroom.py.
// Split screens: the presenter half must be top-anchored too (a centred cover crop of 9:16 into a half-height box cuts the forehead).
// Wrap the whole presenter timeline in <Sequence from={COLD_FRAMES}> so word/beat data stay presenter-relative.
import React from "react";
import { AbsoluteFill, OffthreadVideo, interpolate, staticFile, useCurrentFrame } from "remotion";

export const PresenterFrame: React.FC<{
  src: string; trimBefore?: number; zoom?: [from: number, to: number]; startZoom?: number;       // zoom 1.0 -> 1.12 etc over the first 90 frames, then held at to (clamped, never extrapolated past it: Orchestrator round 9 P1-3), from the top edge
  style?: React.CSSProperties; muted?: boolean;
}> = ({ src, trimBefore = 0, zoom = [1, 1], startZoom, style, muted = true }) => {
  const frame = useCurrentFrame();
  const s = interpolate(frame, [0, 90], [startZoom ?? zoom[0], zoom[1]], { extrapolateRight: "clamp", extrapolateLeft: "clamp" });
  const common: React.CSSProperties = { width: "100%", height: "100%", objectFit: "cover", objectPosition: "50% 0%", transform: `scale(${s})`, transformOrigin: "50% 0%" };
  return (
    <AbsoluteFill style={{ overflow: "hidden", ...style }}>
      <OffthreadVideo src={staticFile(src)} trimBefore={trimBefore} muted={muted} style={common} />
    </AbsoluteFill>
  );
};
