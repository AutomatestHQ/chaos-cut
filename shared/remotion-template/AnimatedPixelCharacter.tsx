import React from "react";
import { Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";

/**
 * retro Formula v6 — Minimalistic, Smooth, Cool/Dry-Humor pixel companion Choreography:
 * - NO frantic 2-frame ping-pong loops!
 * - Plays a multi-frame micro-acting sequence ONCE smoothly (`playOnceFrames` at 6 fps),
 *   then settles into a calm, cool final pose with subtle 0.5 Hz 2px breathing,
 *   natural eye-blink frame every 3.2s, and a diagonal pixel glasses-glint sweep!
 */
export const AnimatedPixelCharacter: React.FC<{
  sequenceFrames: string[]; // Plays through sequenceFrames[0..N-1] once smoothly, then holds sequenceFrames[N-1]
  blinkFrame?: string;      // Optional closed-eye blink frame shown for 4 frames every 96 frames (3.2s)
  sequenceFps?: number;
  visible: boolean;
  borderColor?: string;
}> = ({ sequenceFrames, blinkFrame, sequenceFps = 6, visible, borderColor = "#FFFFFF" }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  if (!visible || sequenceFrames.length === 0) return null;

  const enter = spring({ frame, fps, config: { damping: 16, stiffness: 200 } });
  const seqIdx = Math.min(sequenceFrames.length - 1, Math.floor((frame / fps) * sequenceFps));
  const isBlinkWindow = blinkFrame && seqIdx === sequenceFrames.length - 1 && frame % 96 >= 88 && frame % 96 < 92;
  const activeSrc = isBlinkWindow ? blinkFrame! : sequenceFrames[seqIdx];

  // Minimalist 2px slow 0.5 Hz breathing settle (never rough bouncing!)
  const breatheY = Math.round(Math.sin((frame / fps) * Math.PI * 1.1) * 2);

  // Subtle 8-bit diagonal white lens-glint sweep once on settle
  const glintProgress = interpolate(frame, [10, 24], [-40, 260], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <div
      style={{
        position: "absolute",
        left: 64,
        top: 988,
        width: 220,
        height: 220,
        backgroundColor: "rgba(20, 24, 30, 0.92)",
        border: `4px solid ${borderColor}`,
        boxShadow: "6px 6px 0px #111111",
        display: "flex",
        alignItems: "flex-end",
        justifyContent: "center",
        overflow: "hidden",
        opacity: enter,
        transform: `translateY(${(1 - enter) * 12}px) scale(${0.92 + enter * 0.08})`,
        zIndex: 26,
      }}
    >
      <Img
        src={staticFile(activeSrc)}
        style={{
          width: 212,
          height: 212,
          transform: `translateY(${breatheY}px)`,
          imageRendering: "pixelated",
          objectFit: "contain",
        }}
      />
      {/* Cool anime/arcade pixel glasses-glint sweep */}
      {frame >= 10 && frame <= 24 && (
        <div
          style={{
            position: "absolute",
            top: 0,
            left: glintProgress,
            width: 18,
            height: 260,
            backgroundColor: "rgba(255, 255, 255, 0.22)",
            transform: "rotate(22deg)",
            pointerEvents: "none",
          }}
        />
      )}
    </div>
  );
};
