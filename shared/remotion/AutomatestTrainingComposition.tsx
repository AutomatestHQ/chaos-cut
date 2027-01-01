import React from "react";
import { AbsoluteFill, Audio, Img, OffthreadVideo, Sequence, useCurrentFrame, useVideoConfig } from "remotion";

export type TrainingBroadcastState =
  | "studio_keynote"
  | "guided_scope_stage"
  | "fullscreen_live_code_run"
  | "split_compare_clinic"
  | "cold_open"
  | "end_card";

export interface TrainingSubtitleToken {
  kind: "prose" | "concept" | "code";
  value: string;
}

export interface FocusSpotlightBox {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface KeyframedFocusBox extends FocusSpotlightBox {
  startSec: number;
  endSec: number;
}

export interface FastForwardSpec {
  enabled: boolean;
  startSec: number;
  endSec: number;
  label?: string;
}

export interface ScreenshotShowcaseSpec {
  enabled: boolean;
  startSec: number;
  endSec: number;
  cropBox: { x: number; y: number; width: number; height: number };
  title?: string;
}

export interface TrainingBroadcastSegment {
  segmentIndex: number;
  startFrame: number;
  endFrame: number;
  state: TrainingBroadcastState;
  activeScopeStep: 1 | 2 | 3 | 4 | 5;
  stageTitle?: string;
  stageBullets?: string[];
  plateSrc?: string | null;
  liveCaptureVideoSrc?: string;
  focusBox?: FocusSpotlightBox;
  focusBoxes?: KeyframedFocusBox[];
  fastForward?: FastForwardSpec | null;
  screenshotShowcase?: ScreenshotShowcaseSpec | null;
  bottomRightBusy?: boolean;
  captionBottomPx?: number;
  antiPatternLines?: string[];
  cleanPatternLines?: string[];
  subtitleDirection?: "rtl" | "ltr";
  subtitleTokens: TrainingSubtitleToken[];
}

export interface AutomatestTrainingProps {
  chapterNumber: number;
  topicTitle: string;
  presenterVideoSrc?: string | null;
  masterAudioSrc?: string | null;
  wordmarkPngSrc: string;
  lightWashHex?: string;
  segments: TrainingBroadcastSegment[];
}

const SCOPE_STEPS = ["1. Why", "2. Architecture", "3. Code", "4. Live Run", "5. Verify"] as const;
const DEFAULT_LIGHT_WASH_HEX = "#FFFFFF";
const HEX_COLOR_RE = /^#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})$/;

export const AutomatestTrainingComposition: React.FC<AutomatestTrainingProps> = ({
  chapterNumber,
  topicTitle,
  presenterVideoSrc,
  masterAudioSrc,
  wordmarkPngSrc,
  lightWashHex = DEFAULT_LIGHT_WASH_HEX,
  segments,
}) => {
  const safeLightWashHex = HEX_COLOR_RE.test(lightWashHex.trim())
    ? lightWashHex.trim()
    : DEFAULT_LIGHT_WASH_HEX;
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const currentSec = frame / Math.max(1, fps);
  const seg = segments.find((s) => frame >= s.startFrame && frame < s.endFrame) ?? segments[0];
  const segFrames = seg ? Math.max(1, seg.endFrame - seg.startFrame) : 1;
  const localFrame = seg ? Math.max(0, frame - seg.startFrame) : 0;
  const progress = seg ? Math.min(1, Math.max(0, localFrame / segFrames)) : 0;
  const isPlateOnly = seg?.state === "cold_open" || seg?.state === "end_card";

  const showPip = Boolean(
    presenterVideoSrc &&
      seg &&
      !isPlateOnly &&
      seg.state !== "studio_keynote" &&
      !(seg.state === "fullscreen_live_code_run" && seg.bottomRightBusy)
  );
  const compactPip = seg?.state === "fullscreen_live_code_run";
  const pipWidth = compactPip ? 320 : 396;
  const pipHeight = compactPip ? 200 : 248;

  const showFastForward = Boolean(
    seg?.fastForward?.enabled && currentSec >= seg.fastForward.startSec && currentSec < seg.fastForward.endSec
  );
  const showScreenshotShowcase = Boolean(
    seg?.screenshotShowcase?.enabled &&
      currentSec >= seg.screenshotShowcase.startSec &&
      currentSec <= seg.screenshotShowcase.endSec &&
      seg?.liveCaptureVideoSrc
  );
  const rawFocusBox = showScreenshotShowcase
    ? null
    : seg?.focusBoxes?.find((fb) => currentSec >= fb.startSec && currentSec < fb.endSec) ?? seg?.focusBox ?? null;
  const activeFocusBox = rawFocusBox
    ? { ...rawFocusBox, height: Math.max(24, Math.min(rawFocusBox.height, 880 - rawFocusBox.y)) }
    : null;
  const stageDriftScale =
    seg?.state === "fullscreen_live_code_run"
      ? 1
      : 1 + 0.014 * (1 - Math.cos((2 * Math.PI * (localFrame % 120)) / 120));

  return (
    <AbsoluteFill
      style={{
        width: 1920,
        height: 1080,
        background: `linear-gradient(180deg, #F1F5F9 0%, ${safeLightWashHex} 52%, #FFFFFF 100%)`,
        overflow: "hidden",
      }}
    >
      {masterAudioSrc ? <Audio src={masterAudioSrc} /> : null}

      {isPlateOnly && seg?.plateSrc ? (
        <AbsoluteFill>
          <Img
            src={seg.plateSrc}
            style={{
              width: 1920,
              height: 1080,
              objectFit: "cover",
              display: "block",
              transform: `scale(${(1 + progress * 0.032).toFixed(5)})`,
              transformOrigin: "center center",
            }}
          />
          <div
            style={{
              position: "absolute",
              left: 0,
              bottom: 0,
              height: 6,
              width: `${(progress * 100).toFixed(2)}%`,
              backgroundColor: "#CBD5E1",
            }}
          />
        </AbsoluteFill>
      ) : null}

      {!isPlateOnly && (
      <div
        style={{
          position: "absolute",
          top: 0,
          left: 0,
          width: 1920,
          height: 76,
          backgroundColor: "#0F172A",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          padding: "0 48px",
          boxSizing: "border-box",
          zIndex: 30,
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 20 }}>
          <div style={{ backgroundColor: "#FFFFFF", padding: "6px 14px", borderRadius: 8 }}>
            <Img src={wordmarkPngSrc} style={{ height: 28, width: "auto", display: "block" }} />
          </div>
          <span
            style={{
              color: "#CBD5E1",
              fontFamily: "'JetBrains Mono', monospace",
              fontWeight: 700,
              fontSize: 18,
              letterSpacing: 1.2,
            }}
          >
            {`CHAPTER ${String(chapterNumber).padStart(2, "0")}`}
          </span>
          <span
            style={{
              color: "#FFFFFF",
              fontFamily: "'Roboto Slab', 'Cairo', serif",
              fontWeight: 700,
              fontSize: 24,
            }}
          >
            {topicTitle}
          </span>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          {SCOPE_STEPS.map((label, i) => {
            const active = seg?.activeScopeStep === i + 1;
            return (
              <div
                key={label}
                style={{
                  padding: "6px 14px",
                  borderRadius: 999,
                  backgroundColor: active ? "#FFFFFF" : "rgba(255, 255, 255, 0.10)",
                  color: active ? "#0F172A" : "#CBD5E1",
                  fontFamily: "'Lato', sans-serif",
                  fontWeight: active ? 800 : 600,
                  fontSize: 16,
                }}
              >
                {label}
              </div>
            );
          })}
        </div>
      </div>
      )}

      {seg?.state === "studio_keynote" && (
        <div style={{ position: "absolute", top: 96, left: 64, right: 64, height: 830, display: "flex", gap: 40 }}>
          {presenterVideoSrc ? (
            <div
              style={{
                width: 720,
                height: 830,
                borderRadius: 24,
                overflow: "hidden",
                backgroundColor: "#0F172A",
                border: "3px solid #64748B",
              }}
            >
              <OffthreadVideo
                src={presenterVideoSrc}
                muted
                style={{ width: "100%", height: "100%", objectFit: "cover", objectPosition: "center top" }}
              />
            </div>
          ) : null}
          <div
            style={{
              flex: 1,
              backgroundColor: "#FFFFFF",
              borderRadius: 24,
              border: "2px solid #CBD5E1",
              padding: "44px 48px",
            }}
          >
            <h2 style={{ margin: 0, color: "#00335C", fontFamily: "'Roboto Slab', serif", fontSize: 42 }}>
              {seg.stageTitle ?? topicTitle}
            </h2>
            <ul style={{ marginTop: 28, color: "#0F172A", fontFamily: "'Lato', 'Cairo', sans-serif", fontSize: 28, lineHeight: 1.6 }}>
              {(seg.stageBullets ?? []).map((item, idx) => (
                <li key={idx}>{item}</li>
              ))}
            </ul>
          </div>
        </div>
      )}

      {seg?.state === "guided_scope_stage" && (
        <div
          style={{
            position: "absolute",
            left: 64,
            top: 96,
            width: 1792,
            height: 824,
            backgroundColor: "#FFFFFF",
            borderRadius: 24,
            border: "2px solid #CBD5E1",
            padding: "44px 56px",
            boxSizing: "border-box",
          }}
        >
          <h2 style={{ margin: 0, color: "#00335C", fontFamily: "'Roboto Slab', 'Cairo', serif", fontSize: 44 }}>
            {seg.stageTitle ?? topicTitle}
          </h2>
          <ul style={{ marginTop: 28, color: "#0F172A", fontFamily: "'Lato', 'Cairo', sans-serif", fontSize: 30, lineHeight: 1.65 }}>
            {(seg.stageBullets ?? []).map((b, idx) => (
              <li key={idx}>{b}</li>
            ))}
          </ul>
        </div>
      )}

      {seg?.state === "fullscreen_live_code_run" && (
        <div style={{ position: "absolute", top: 76, left: 0, width: 1920, height: 1004, backgroundColor: "#0F172A", overflow: "hidden" }}>
          <div
            style={{
              position: "absolute",
              inset: 0,
              transform: showScreenshotShowcase ? "none" : `scale(${stageDriftScale.toFixed(5)})`,
              transformOrigin: "center 40%",
            }}
          >
            {seg.liveCaptureVideoSrc && (
              <Sequence layout="none" from={seg.startFrame} durationInFrames={segFrames}>
                <OffthreadVideo
                  src={seg.liveCaptureVideoSrc}
                  muted
                  style={{ width: "100%", height: "100%", objectFit: "contain" }}
                />
              </Sequence>
            )}
            {activeFocusBox && (
              <div
                style={{
                  position: "absolute",
                  left: activeFocusBox.x,
                  top: activeFocusBox.y - 76,
                  width: activeFocusBox.width,
                  height: activeFocusBox.height,
                  border: "3px solid #FFFFFF",
                  borderRadius: 12,
                  boxShadow: "0 0 0 9999px rgba(15, 23, 42, 0.44)",
                  pointerEvents: "none",
                }}
              />
            )}
          </div>
          {showScreenshotShowcase && seg.liveCaptureVideoSrc && seg.screenshotShowcase && (
            <div
              style={{
                position: "absolute",
                inset: 0,
                backgroundColor: "rgba(15, 23, 42, 0.78)",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                gap: 32,
                zIndex: 22,
                pointerEvents: "none",
              }}
            >
              <div style={{ color: "#FFFFFF", fontFamily: "'JetBrains Mono', monospace", fontSize: 22, fontWeight: 700 }}>
                {seg.screenshotShowcase.title ?? "EVIDENCE SHOWCASE"}
              </div>
            </div>
          )}
          {showFastForward && (
            <div
              style={{
                position: "absolute",
                top: 18,
                right: 22,
                backgroundColor: "rgba(15, 23, 42, 0.92)",
                border: "2px solid #64748B",
                borderRadius: 999,
                padding: "6px 14px",
                color: "#FFFFFF",
                fontFamily: "'JetBrains Mono', monospace",
                fontWeight: 800,
                fontSize: 16,
                zIndex: 24,
              }}
            >
              {seg.fastForward?.label ?? "FAST-FORWARD"}
            </div>
          )}
        </div>
      )}

      {seg?.state === "split_compare_clinic" && (
        <div
          style={{
            position: "absolute",
            left: 64,
            top: 96,
            width: 1792,
            height: 824,
            display: "grid",
            gridTemplateColumns: "1fr 1fr",
            gap: 28,
          }}
        >
          <div
            dir="ltr"
            style={{
              backgroundColor: "#FFFFFF",
              border: "3px solid #C4162A",
              borderRadius: 20,
              padding: "28px 32px",
              fontFamily: "'JetBrains Mono', monospace",
              fontSize: 24,
              color: "#0F172A",
            }}
          >
            <div style={{ fontWeight: 800, color: "#C4162A", marginBottom: 16 }}>ANTI-PATTERN</div>
            {(seg.antiPatternLines ?? []).map((ln, idx) => (
              <div key={idx}>{ln}</div>
            ))}
          </div>
          <div
            dir="ltr"
            style={{
              backgroundColor: "#0F172A",
              border: "3px solid #64748B",
              borderRadius: 20,
              padding: "28px 32px",
              fontFamily: "'JetBrains Mono', monospace",
              fontSize: 24,
              color: "#FFFFFF",
            }}
          >
            <div style={{ fontWeight: 800, color: "#CBD5E1", marginBottom: 16 }}>CLEAN PATTERN</div>
            {(seg.cleanPatternLines ?? []).map((ln, idx) => (
              <div key={idx}>{ln}</div>
            ))}
          </div>
        </div>
      )}

      {seg && seg.subtitleTokens.length > 0 && (
        <div
          dir={seg.subtitleDirection ?? "rtl"}
          style={{
            position: "absolute",
            left: 64,
            width: 1368,
            bottom:
              typeof seg.captionBottomPx === "number" &&
              Number.isFinite(seg.captionBottomPx) &&
              seg.captionBottomPx >= 0
                ? seg.captionBottomPx
                : 48,
            backgroundColor: "rgba(15, 23, 42, 0.95)",
            borderRadius: 16,
            padding: "16px 26px 20px 26px",
            boxSizing: "border-box",
            overflow: "hidden",
            zIndex: 25,
          }}
        >
          <span
            style={{
              display: "inline-block",
              fontFamily: (seg.subtitleDirection ?? "rtl") === "rtl" ? "'Cairo', sans-serif" : "'Lato', sans-serif",
              fontWeight: 800,
              fontSize: 44,
              lineHeight: 1.36,
              color: "#FFFFFF",
            }}
          >
            {seg.subtitleTokens.map((tok, idx) => {
              if (tok.kind === "code") {
                return (
                  <bdi
                    key={idx}
                    dir="ltr"
                    style={{
                      direction: "ltr",
                      unicodeBidi: "isolate",
                      fontFamily: "'JetBrains Mono', monospace",
                      fontWeight: 700,
                      color: "#CBD5E1",
                    }}
                  >
                    {tok.value}
                  </bdi>
                );
              }
              if (tok.kind === "concept") {
                return (
                  <bdi
                    key={idx}
                    dir="ltr"
                    style={{
                      direction: "ltr",
                      unicodeBidi: "isolate",
                      color: "#FFFFFF",
                      textDecoration: "underline",
                      textDecorationColor: "#CBD5E1",
                    }}
                  >
                    {tok.value}
                  </bdi>
                );
              }
              return <React.Fragment key={idx}>{tok.value}</React.Fragment>;
            })}
          </span>
          <div
            style={{
              position: "absolute",
              left: 0,
              bottom: 0,
              height: 4,
              width: `${Math.round(progress * 100)}%`,
              backgroundColor: "#CBD5E1",
            }}
          />
        </div>
      )}

      {showPip && presenterVideoSrc && (
        <div
          style={{
            position: "absolute",
            right: 48,
            bottom: 48,
            width: pipWidth,
            height: pipHeight,
            borderRadius: 18,
            overflow: "hidden",
            backgroundColor: "#0F172A",
            border: "3px solid #64748B",
            boxShadow: "0 14px 36px rgba(15, 23, 42, 0.36)",
            zIndex: 25,
          }}
        >
          <OffthreadVideo
            src={presenterVideoSrc}
            muted
            style={{ width: "100%", height: "100%", objectFit: "cover", objectPosition: "center top" }}
          />
          <div
            style={{
              position: "absolute",
              top: 10,
              left: 10,
              backgroundColor: "rgba(15, 23, 42, 0.88)",
              color: "#FFFFFF",
              padding: "3px 10px",
              borderRadius: 999,
              fontFamily: "'Lato', sans-serif",
              fontWeight: 800,
              fontSize: 13,
            }}
          >
            {SCOPE_STEPS[(seg?.activeScopeStep ?? 1) - 1]}
          </div>
        </div>
      )}
    </AbsoluteFill>
  );
};
