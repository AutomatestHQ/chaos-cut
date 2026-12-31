import React from "react";
import { AbsoluteFill, Audio, Img, OffthreadVideo, useCurrentFrame, useVideoConfig } from "remotion";

export interface CaptionSegmentToken {
  kind: "text" | "term";
  value: string;
}

export interface AutomatestShortBeat {
  beatIndex: number;
  startFrame: number;
  endFrame: number;
  framing: "full_speaker_100" | "half_and_half_50_50";
  tokens: CaptionSegmentToken[];
  codeLines?: string[];
  visualProofSrc?: string;
  showPixelCompanion?: boolean;
  /** @deprecated Use `showPixelCompanion` instead. Retained for backward compatibility. */
  showRoboMohab?: boolean;
  roboFrames?: string[];
}

export interface AutomatestShortProps {
  presenterVideoSrc: string;
  masterAudioSrc: string;
  wordmarkPngSrc: string;
  founderLabel?: string;
  beats: AutomatestShortBeat[];
}

export const AUTOMATEST_CALIBER_V2 = {
  deepNavy: "#00335C",
  garnet: "#C4162A",
  elevatedSurface: "#162033",
  obsidianCanvas: "#0F172A",
  calmCanvas: "#FFFFFF",
  mutedSlate: "#CBD5E1",
  hairlineSlate: "#334155",
  focusBorder: "#64748B",
} as const;

export const AutomatestShortComposition: React.FC<AutomatestShortProps> = ({
  presenterVideoSrc,
  masterAudioSrc,
  wordmarkPngSrc,
  founderLabel = "Example Creator · Studio Host",
  beats,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const activeBeat = beats.find((b) => frame >= b.startFrame && frame < b.endFrame) ?? beats[0];
  const isSplit = activeBeat?.framing === "half_and_half_50_50";

  // pixel companion 6 fps one-shot (8-12 frames) settling into 0.5 Hz (2px) servo-breathing + 3.2s LED blink
  const beatLocalFrame = Math.max(0, frame - (activeBeat?.startFrame ?? 0));
  const showCompanion = activeBeat?.showPixelCompanion ?? activeBeat?.showRoboMohab ?? false;
  const spriteCount = activeBeat?.roboFrames?.length ?? 0;
  const oneShotIdx = spriteCount > 0 ? Math.min(spriteCount - 1, Math.floor((beatLocalFrame / fps) * 6)) : 0;
  const breatheOffsetPx = Math.sin((frame / fps) * Math.PI * 2 * 0.5) * 2;
  const isLedBlink = frame % Math.round(3.2 * fps) < 4;

  return (
    <AbsoluteFill
      style={{
        width: 1080,
        height: 1920,
        background: `linear-gradient(180deg, ${AUTOMATEST_CALIBER_V2.elevatedSurface} 0%, ${AUTOMATEST_CALIBER_V2.obsidianCanvas} 100%)`,
        overflow: "hidden",
      }}
    >
      <Audio src={masterAudioSrc} />

      <div
        style={{
          position: "absolute",
          top: 0,
          left: 0,
          width: 1080,
          height: isSplit ? 956 : 1920,
          overflow: "hidden",
        }}
      >
        <OffthreadVideo
          src={presenterVideoSrc}
          muted
          style={{
            width: "100%",
            height: "100%",
            objectFit: "cover",
            objectPosition: "center top",
          }}
        />
      </div>

      {isSplit && (
        <>
          <div
            style={{
              position: "absolute",
              top: 956,
              left: 0,
              width: 1080,
              height: 8,
              background: `linear-gradient(90deg, ${AUTOMATEST_CALIBER_V2.deepNavy} 0%, ${AUTOMATEST_CALIBER_V2.calmCanvas} 100%)`,
            }}
          />
          <div
            style={{
              position: "absolute",
              top: 964,
              left: 0,
              width: 1080,
              height: 956,
              backgroundColor: AUTOMATEST_CALIBER_V2.obsidianCanvas,
              padding: "36px 56px",
              boxSizing: "border-box",
            }}
          >
            {activeBeat?.codeLines && activeBeat.codeLines.length > 0 ? (
              <div
                dir="ltr"
                style={{
                  backgroundColor: AUTOMATEST_CALIBER_V2.elevatedSurface,
                  borderRadius: 18,
                  border: `2px solid ${AUTOMATEST_CALIBER_V2.focusBorder}`,
                  padding: "26px 30px",
                  fontFamily: "'JetBrains Mono', monospace",
                  fontSize: 30,
                  lineHeight: 1.48,
                  color: "#FFFFFF",
                }}
              >
                {activeBeat.codeLines.slice(0, 7).map((ln, idx) => (
                  <div key={idx}>{ln}</div>
                ))}
              </div>
            ) : activeBeat?.visualProofSrc ? (
              <Img
                src={activeBeat.visualProofSrc}
                style={{ width: "100%", height: "100%", objectFit: "contain", backgroundColor: AUTOMATEST_CALIBER_V2.obsidianCanvas, borderRadius: 18 }}
              />
            ) : null}
          </div>
        </>
      )}

      <div
        style={{
          position: "absolute",
          top: 44,
          left: 56,
          backgroundColor: "#FFFFFF",
          padding: "10px 18px",
          borderRadius: 12,
          boxShadow: "0 6px 20px rgba(0, 0, 0, 0.22)",
        }}
      >
        <Img src={wordmarkPngSrc} style={{ height: 40, width: "auto", display: "block" }} />
      </div>

      {showCompanion && spriteCount > 0 && (
        <div
          style={{
            position: "absolute",
            left: 56,
            top: isSplit ? 716 : 972,
            width: 220,
            height: 220,
            borderRadius: 18,
            backgroundColor: "rgba(15, 23, 42, 0.92)",
            border: `3px solid ${isLedBlink ? AUTOMATEST_CALIBER_V2.calmCanvas : AUTOMATEST_CALIBER_V2.focusBorder}`,
            overflow: "hidden",
            transform: `translateY(${breatheOffsetPx}px)`,
          }}
        >
          <Img
            src={activeBeat.roboFrames![oneShotIdx]}
            style={{ width: "100%", height: "100%", imageRendering: "pixelated" }}
          />
        </div>
      )}

      {activeBeat && (
        <div
          dir="rtl"
          style={{
            position: "absolute",
            bottom: 430,
            left: 56,
            right: 162,
            backgroundColor: "rgba(15, 23, 42, 0.95)",
            borderRadius: 16,
            border: `2px solid ${AUTOMATEST_CALIBER_V2.focusBorder}`,
            padding: "18px 28px",
          }}
        >
          <span
            style={{
              display: "inline-block",
              fontFamily: "'Cairo', sans-serif",
              fontWeight: 800,
              fontSize: 62,
              lineHeight: 1.38,
              color: "#FFFFFF",
            }}
          >
            {activeBeat.tokens.map((tok, i) =>
              tok.kind === "term" ? (
                <bdi
                  key={i}
                  dir="ltr"
                  style={{
                    direction: "ltr",
                    unicodeBidi: "isolate",
                    color: AUTOMATEST_CALIBER_V2.mutedSlate,
                  }}
                >
                  {tok.value}
                </bdi>
              ) : (
                <React.Fragment key={i}>{tok.value}</React.Fragment>
              )
            )}
          </span>
        </div>
      )}

      {frame < fps * 4.5 && (
        <div
          dir="rtl"
          style={{
            position: "absolute",
            top: isSplit ? 830 : 1090,
            left: showCompanion && spriteCount > 0 ? 296 : 56,
            backgroundColor: AUTOMATEST_CALIBER_V2.deepNavy,
            color: "#FFFFFF",
            borderRadius: 999,
            padding: "10px 26px",
            fontFamily: "'Cairo', sans-serif",
            fontWeight: 800,
            fontSize: 34,
          }}
        >
          {founderLabel}
        </div>
      )}
    </AbsoluteFill>
  );
};
