import React from "react";
import { Easing, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";

// REVAMP decision 2026-12-11: NOT a second CalloutDock. The canonical presenter-shot dock (face-zone guard, brand-kit theme) is
// skills/presenter-framing-vertical/templates/CalloutDock.tsx. This timed variant is only for the v3 native DAG cards that need the
// 2.5 s dwell floor and progress bar; it was renamed so the two never get confused. Pass accentColor from the brand kit.
// Enforces MIT motion rules: >= 2.5s (75 frames) dwell floor, 3-property entrance (fade + rise + scale), 4-frame child stagger
export const CalloutDockTimed: React.FC<{
  title: string;
  subtitle?: string;
  accentColor?: string;
  crossedOut?: boolean;
  progressRatio?: number; // Optional animated pixel bar meter (0..1)
  durationInFrames?: number; // Minimum enforced >= 75 frames (2.5s)
  topPx?: number;
}> = ({
  title,
  subtitle,
  accentColor = "#FFD54F",
  crossedOut = false,
  progressRatio,
  durationInFrames = 84,
  topPx = 945,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const safeDur = Math.max(75, durationInFrames);
  const safeTop = Math.min(1080, Math.max(915, topPx));

  // 3-property entrance (fade + 14px rise + 0.94->1.0 scale) + clean 6-frame exit
  const enter = spring({ frame, fps, config: { damping: 16, stiffness: 220 } });
  const exit = interpolate(frame, [safeDur - 7, safeDur], [1, 0], {
    easing: Easing.out(Easing.cubic),
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const subOpacity = interpolate(frame, [4, 11], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const strikeScale = spring({ frame: Math.max(0, frame - 10), fps, config: { damping: 14, stiffness: 260 } });

  return (
    <div
      style={{
        position: "absolute",
        left: 64,
        right: 140,
        top: safeTop,
        display: "flex",
        justifyContent: "center",
        opacity: Math.min(enter, exit),
        transform: `translateY(${(1 - enter) * 14}px) scale(${0.94 + enter * 0.06})`,
        zIndex: 25,
      }}
    >
      <div
        style={{
          position: "relative",
          padding: "16px 28px",
          backgroundColor: "rgba(17, 19, 24, 0.93)",
          border: `4px solid ${accentColor}`,
          boxShadow: "6px 6px 0px #111111",
          textAlign: "center",
          minWidth: 420,
        }}
      >
        <div style={{ fontFamily: "'Press Start 2P', monospace", fontSize: 25, color: accentColor, letterSpacing: 1 }}>
          {title}
        </div>
        {subtitle && (
          <div
            style={{
              fontFamily: "'Pixelify Sans', sans-serif",
              fontSize: 22,
              color: "#FFFFFF",
              marginTop: 8,
              opacity: subOpacity,
            }}
          >
            {subtitle}
          </div>
        )}
        {typeof progressRatio === "number" && (
          <div style={{ display: "flex", gap: 4, justifyContent: "center", marginTop: 10, opacity: subOpacity }}>
            {Array.from({ length: 10 }).map((_, idx) => {
              const filled = (idx + 1) / 10 <= progressRatio * Math.min(1, frame / 18);
              return (
                <div
                  key={idx}
                  style={{
                    width: 24,
                    height: 14,
                    backgroundColor: filled ? accentColor : "#2B2F30",
                    border: "2px solid #111111",
                  }}
                />
              );
            })}
          </div>
        )}
        {crossedOut && (
          <div
            style={{
              position: "absolute",
              left: -12,
              right: -12,
              top: "50%",
              height: 8,
              backgroundColor: "#E05252",
              transform: `rotate(-6deg) scaleX(${strikeScale})`,
              transformOrigin: "left center",
            }}
          />
        )}
      </div>
    </div>
  );
};
