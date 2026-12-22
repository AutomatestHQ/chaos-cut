import React from "react";
import { AbsoluteFill, Img, OffthreadVideo, staticFile } from "remotion";

export type PresenterLayoutMode = "full" | "crt_window" | "split_60_40" | "split_52_48";

export interface PresenterBBoxLandmarks {
  headTopY: number;
  eyeLineY: number;
  sternumAnchorY: number;
  shoulderCuAnchorY: number;
  torsoBottomSolidY: number;
  touchesLeftEdge?: boolean;
  touchesRightEdge?: boolean;
}

const DEFAULT_LANDMARKS: PresenterBBoxLandmarks = {
  headTopY: 165,
  eyeLineY: 470,
  sternumAnchorY: 1320,
  shoulderCuAnchorY: 1020,
  torsoBottomSolidY: 1780,
};

// Measured exact transparent inner screen rectangle of shared/overlays/crt_presenter_window_base_1080x1920.png
const CRT_INNER = { left: 48, top: 248, width: 985, height: 1243 };

/**
 * Formula v3.0.0 Zero-Glow, Bottom-Anchored MattedPresenter:
 * 1. ZERO CSS `drop-shadow` (`filter: "none"`) - eliminates the artificial neon cutout glow around hair/shoulders.
 * 2. Closed-form Bottom-Anchor Solver (`transformOrigin: "50% 100%"`, `bottom: 0`, `+2px` subpixel bleed) across ALL 4 modes:
 *    - `full`: Docks solid `torsoBottomSolidY` flush to `y = 1922px` when `scale <= 1.05`; if raw clip terminates higher up the
 *      waist/chest, mounts an opaque 1080px-wide Brutalist Studio Console Desk Ledge (`y: 1580..1920`, inside Shorts bottom UI
 *      dead-band) and tucks `torsoBottomSolidY` 26px behind the desk rim so the presenter NEVER floats mid-air!
 *    - `crt_window`: Clips strictly inside `{left: 48, top: 248, width: 985, height: 1243}` with lower torso docked +2px flush
 *      onto the lower cyan CRT bezel (`y = 1490px`).
 *    - `split_60_40` (`y: 0..1146`) & `split_52_48` (`y: 0..1040`): Docks anatomical `sternumAnchorY` (bottom of sternum / MCU,
 *      never collarbone or mid-pectoral!) +2px flush into the 10px structural divider bar with zero gap underneath!
 * 3. Grounded dark `multiply` torso contact shadow + `toneMapped={false}` (preserving exact calibrated BT.709 skin tones).
 */
export const MattedPresenter: React.FC<{
  mattedVideoSrc: string;
  studioElement?: React.ReactNode;
  studioBgSrc?: string;
  crtOverlaySrc?: string;
  mode: PresenterLayoutMode;
  accentColor?: string;
  landmarks?: PresenterBBoxLandmarks;
}> = ({
  mattedVideoSrc,
  studioElement,
  studioBgSrc = "assets/backgrounds/studio.png",
  crtOverlaySrc = "shared/overlays/crt_presenter_window_base_1080x1920.png",
  mode,
  accentColor = "#E11D48",
  landmarks = DEFAULT_LANDMARKS,
}) => {
  const bgNode = studioElement ?? (
    <Img src={staticFile(studioBgSrc)} style={{ width: "100%", height: "100%", objectFit: "cover" }} />
  );

  const renderAnchoredVideo = (
    paneLeft: number,
    paneTop: number,
    paneWidth: number,
    paneHeight: number,
    anchorY: number,
    headroomPx: number,
    allowDeskLedge: boolean,
  ) => {
    const bleedPx = 2;
    const span = Math.max(220, anchorY - landmarks.headTopY);
    let scale = (paneHeight - headroomPx) / span;
    let useDeskLedge = false;
    const deskTopY = 1580;

    if (allowDeskLedge && scale > 1.05) {
      useDeskLedge = true;
      const targetVisBottom = deskTopY + 26;
      scale = (targetVisBottom - headroomPx) / span;
    }

    const shiftSourceY = useDeskLedge
      ? 1920 - anchorY - (paneHeight - (deskTopY + 26)) / scale
      : 1920 - anchorY + bleedPx / scale;

    const lateralMask =
      landmarks.touchesLeftEdge || landmarks.touchesRightEdge
        ? "linear-gradient(90deg, transparent 0px, black 36px, black calc(100% - 36px), transparent 100%)"
        : undefined;

    return (
      <>
        <div
          style={{
            position: "absolute",
            left: Math.round(paneLeft),
            top: Math.round(paneTop),
            width: Math.round(paneWidth),
            height: Math.round(paneHeight),
            overflow: "hidden",
          }}
        >
          {/* Subtle non-glowing dark downward contact occlusion behind lower torso ONLY (never around hair!) */}
          <div
            style={{
              position: "absolute",
              left: "18%",
              right: "18%",
              bottom: 0,
              height: Math.round(paneHeight * 0.36),
              background: "radial-gradient(ellipse at 50% 100%, rgba(5, 7, 11, 0.44) 0%, rgba(5, 7, 11, 0) 72%)",
              mixBlendMode: "multiply",
              pointerEvents: "none",
            }}
          />
          <div
            style={{
              position: "absolute",
              left: "50%",
              bottom: 0,
              width: 1080,
              height: 1920,
              transformOrigin: "50% 100%",
              transform: `translateX(-50%) scale(${scale.toFixed(5)}) translateY(${shiftSourceY.toFixed(2)}px)`,
              WebkitMaskImage: lateralMask,
              maskImage: lateralMask,
            }}
          >
            <OffthreadVideo
              src={staticFile(mattedVideoSrc)}
              muted
              transparent
              toneMapped={false}
              style={{
                width: 1080,
                height: 1920,
                display: "block",
                filter: "none",
              }}
            />
          </div>
          {/* Upward 28px contact shadow seating chest/waist cleanly into the bottom frame edge */}
          <div
            style={{
              position: "absolute",
              left: 0,
              right: 0,
              bottom: 0,
              height: 28,
              background: "linear-gradient(to top, rgba(6, 8, 12, 0.42) 0px, rgba(6, 8, 12, 0) 28px)",
              pointerEvents: "none",
            }}
          />
        </div>

        {/* Architectural Foreground Studio Console Desk Ledge (only when full-screen source clip ends mid-torso) */}
        {useDeskLedge && (
          <div
            style={{
              position: "absolute",
              left: 0,
              right: 0,
              top: deskTopY,
              height: 1920 - deskTopY,
              background: "linear-gradient(180deg, #1A1F29 0%, #10141C 18%, #0B0E14 100%)",
              borderTop: `6px solid ${accentColor}`,
              boxShadow: "0px -10px 24px rgba(0, 0, 0, 0.55)",
              zIndex: 14,
            }}
          >
            <div
              style={{
                position: "absolute",
                left: 48,
                right: 48,
                top: 18,
                height: 4,
                backgroundColor: "#2D3545",
              }}
            />
          </div>
        )}
      </>
    );
  };

  if (mode === "split_60_40" || mode === "split_52_48") {
    const splitY = mode === "split_60_40" ? 1146 : 1040;
    return (
      <div
        style={{
          position: "absolute",
          top: 0,
          left: 0,
          width: 1080,
          height: splitY,
          overflow: "hidden",
          borderBottom: `10px solid ${accentColor}`,
        }}
      >
        {bgNode}
        {renderAnchoredVideo(0, 0, 1080, splitY - 10, landmarks.sternumAnchorY, mode === "split_60_40" ? 102 : 96, false)}
      </div>
    );
  }

  if (mode === "crt_window") {
    return (
      <AbsoluteFill>
        {bgNode}
        {renderAnchoredVideo(
          CRT_INNER.left,
          CRT_INNER.top,
          CRT_INNER.width,
          CRT_INNER.height,
          landmarks.torsoBottomSolidY,
          96,
          false,
        )}
        <Img
          src={staticFile(crtOverlaySrc)}
          style={{ position: "absolute", inset: 0, width: "100%", height: "100%", pointerEvents: "none", zIndex: 15 }}
        />
      </AbsoluteFill>
    );
  }

  return (
    <AbsoluteFill>
      {bgNode}
      {renderAnchoredVideo(0, 0, 1080, 1920, landmarks.torsoBottomSolidY, 130, true)}
    </AbsoluteFill>
  );
};
