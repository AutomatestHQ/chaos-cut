// SPDX-License-Identifier: Apache-2.0
/**
 * BeforeAfterUiPolishCard: Word-timed split/flip rapid-catalog card for Caliber v2.1.
 *
 * Implements [01]..[20] badge counters, [T01]..[T20] typography baseline alignment,
 * live monospace CSS snippet pill, >= 1.35s readability-hold gate per state,
 * <bdi dir="ltr"> mixed Arabic-English contiguous LTR run protection, concentric radii,
 * logical CSS properties only, and Studio-only preview speed scaling.
 */

import React from "react";
import { useCurrentFrame, useVideoConfig } from "remotion";
import {
  CALIBER_DESIGN_SYSTEM,
  CALIBER_GEOMETRY,
  CALIBER_V21_SURFACES,
  applyFrequencyZeroGate,
  concentricOuterRadius,
  evaluateConfirmPulse,
  evaluateMaskedDirectionalReveal,
  guardFittsHitTarget,
  guardHicksPrimaryCta,
  resolveStudioPreviewFrame,
  segmentMixedScriptBdi,
  type StudioPreviewSpeed,
} from "../caliber/CaliberV21MotionPrimitives";

export const BEFORE_AFTER_MIN_STATE_HOLD_SEC = 1.35 as const;

export type BeforeAfterVariant = "split" | "flip";
export type CardColorScheme = "light" | "dark";

export interface BeforeAfterUiPolishCardProps {
  tipIndex: number;
  title: string;
  cssSnippet: string;
  beforeLabel?: string;
  afterLabel?: string;
  beforeDetail: string;
  afterDetail: string;
  metricLabel?: string;
  metricValue?: string;
  primaryCtaLabel?: string;
  direction?: "ltr" | "rtl";
  scheme?: CardColorScheme;
  variant?: BeforeAfterVariant;
  startFrame?: number;
  beforeHoldSec?: number;
  afterHoldSec?: number;
  transitionMs?: number;
  reducedMotion?: boolean;
  isStudio?: boolean;
  previewSpeed?: StudioPreviewSpeed;
}

export function formatCatalogTipBadge(tipIndex: number): string {
  if (!Number.isInteger(tipIndex) || tipIndex < 1 || tipIndex > 20) {
    throw new RangeError(`tipIndex must be an integer in 1..20, got ${String(tipIndex)}`);
  }
  return `[${String(tipIndex).padStart(2, "0")}]`;
}

export function formatPolishRuleId(tipIndex: number): string {
  if (!Number.isInteger(tipIndex) || tipIndex < 1 || tipIndex > 20) {
    throw new RangeError(`tipIndex must be an integer in 1..20, got ${String(tipIndex)}`);
  }
  return `[T${String(tipIndex).padStart(2, "0")}]`;
}

export function validateBeforeAfterHold(
  beforeHoldSec: number,
  afterHoldSec: number,
): { ok: boolean; minRequiredSec: number; beforeHoldSec: number; afterHoldSec: number } {
  const beforeOk = Number.isFinite(beforeHoldSec) && beforeHoldSec >= BEFORE_AFTER_MIN_STATE_HOLD_SEC;
  const afterOk = Number.isFinite(afterHoldSec) && afterHoldSec >= BEFORE_AFTER_MIN_STATE_HOLD_SEC;
  return {
    ok: beforeOk && afterOk,
    minRequiredSec: BEFORE_AFTER_MIN_STATE_HOLD_SEC,
    beforeHoldSec,
    afterHoldSec,
  };
}

export function resolveBeforeAfterPhase(
  frame: number,
  fps: number,
  timing: {
    startFrame: number;
    beforeHoldSec: number;
    afterHoldSec: number;
    transitionMs?: number;
    direction?: "ltr" | "rtl";
    reducedMotion?: boolean;
  },
): {
  phase: "before" | "transition" | "after";
  flipProgress: number;
  flipStartFrame: number;
  afterEndFrame: number;
  beforeOpacity: number;
  afterOpacity: number;
  clipPath: string;
  holdValid: boolean;
} {
  if (!Number.isFinite(fps) || fps <= 0) {
    throw new RangeError("fps must be a finite number > 0");
  }
  const safeFrame = Number.isFinite(frame) ? frame : 0;
  const safeStart = Number.isFinite(timing.startFrame) ? timing.startFrame : 0;
  const safeBeforeHold = Number.isFinite(timing.beforeHoldSec) ? Math.max(0, timing.beforeHoldSec) : 0;
  const safeAfterHold = Number.isFinite(timing.afterHoldSec) ? Math.max(0, timing.afterHoldSec) : 0;
  const holdCheck = validateBeforeAfterHold(timing.beforeHoldSec, timing.afterHoldSec);

  const flipStartFrame = safeStart + Math.round(safeBeforeHold * fps);
  const gate = applyFrequencyZeroGate(
    false,
    Boolean(timing.reducedMotion),
    timing.transitionMs ?? 280,
    0,
    timing.transitionMs ?? 280,
  );
  const transitionFrames = gate.durationMs === 0 ? 0 : (gate.durationMs / 1000.0) * fps;
  const afterEndFrame = flipStartFrame + Math.ceil(transitionFrames) + Math.round(safeAfterHold * fps);
  const elapsed = safeFrame - flipStartFrame;

  if (elapsed < 0) {
    return {
      phase: "before",
      flipProgress: 0,
      flipStartFrame,
      afterEndFrame,
      beforeOpacity: 1,
      afterOpacity: 0,
      clipPath: timing.direction === "rtl" ? "inset(0 0% 0 100%)" : "inset(0 100% 0 0%)",
      holdValid: holdCheck.ok,
    };
  }
  if (transitionFrames <= 0 || elapsed >= transitionFrames) {
    return {
      phase: "after",
      flipProgress: 1,
      flipStartFrame,
      afterEndFrame,
      beforeOpacity: 0,
      afterOpacity: 1,
      clipPath: "inset(0 0% 0 0%)",
      holdValid: holdCheck.ok,
    };
  }
  const reveal = evaluateMaskedDirectionalReveal(safeFrame, fps, {
    startFrame: flipStartFrame,
    durationMs: gate.durationMs,
    direction: timing.direction ?? "ltr",
    reducedMotion: Boolean(timing.reducedMotion),
  });
  return {
    phase: "transition",
    flipProgress: reveal.progress,
    flipStartFrame,
    afterEndFrame,
    beforeOpacity: Number((1 - reveal.progress).toFixed(4)),
    afterOpacity: Number(reveal.progress.toFixed(4)),
    clipPath: reveal.clipPath,
    holdValid: holdCheck.ok,
  };
}

const ARABIC_LETTER_RE = /[\u0621-\u064A\u066E-\u06D5\u06EE-\u06EF\u06FA-\u06FC\uFB50-\uFDFF\uFE70-\uFEFC]/;

function renderMixedScriptText(text: string): React.ReactNode {
  const segments = segmentMixedScriptBdi(text);
  return segments.map((seg, idx) => {
    if (!seg.isLtrToken) {
      return <React.Fragment key={`txt-${idx}`}>{seg.text}</React.Fragment>;
    }
    const prev = idx > 0 ? segments[idx - 1] : undefined;
    const next = idx + 1 < segments.length ? segments[idx + 1] : undefined;
    const needLeadSpace = Boolean(prev && prev.text.length > 0 && ARABIC_LETTER_RE.test(prev.text[prev.text.length - 1]));
    const needTrailSpace = Boolean(next && next.text.length > 0 && ARABIC_LETTER_RE.test(next.text[0]));
    return (
      <React.Fragment key={`bdi-${idx}`}>
        {needLeadSpace ? " " : null}
        <bdi dir="ltr">{seg.text}</bdi>
        {needTrailSpace ? " " : null}
      </React.Fragment>
    );
  });
}

export const BeforeAfterUiPolishCard: React.FC<BeforeAfterUiPolishCardProps> = ({
  tipIndex,
  title,
  cssSnippet,
  beforeLabel = "Before",
  afterLabel = "After",
  beforeDetail,
  afterDetail,
  metricLabel,
  metricValue,
  primaryCtaLabel,
  direction = "ltr",
  scheme = "light",
  variant = "split",
  startFrame = 0,
  beforeHoldSec = BEFORE_AFTER_MIN_STATE_HOLD_SEC,
  afterHoldSec = BEFORE_AFTER_MIN_STATE_HOLD_SEC,
  transitionMs = 280,
  reducedMotion = false,
  isStudio = false,
  previewSpeed = 1,
}) => {
  const rawFrame = useCurrentFrame();
  const { fps: videoFps } = useVideoConfig();
  const fps = Number.isFinite(videoFps) && videoFps > 0 ? videoFps : 30;
  const effectiveFrame = resolveStudioPreviewFrame(rawFrame, previewSpeed, isStudio);

  const palette = CALIBER_V21_SURFACES[scheme];
  const tipBadge = formatCatalogTipBadge(tipIndex);
  const ruleBadge = formatPolishRuleId(tipIndex);
  const phaseState = resolveBeforeAfterPhase(effectiveFrame, fps, {
    startFrame,
    beforeHoldSec,
    afterHoldSec,
    transitionMs,
    direction,
    reducedMotion,
  });

  const pulse = evaluateConfirmPulse(effectiveFrame, fps, {
    startFrame: phaseState.flipStartFrame,
    durationMs: 220,
    peakScale: 1.03,
    reducedMotion,
    highFrequency: false,
  });

  const ctaGuard = guardHicksPrimaryCta(primaryCtaLabel ? 1 : 0);
  const hitGuard = guardFittsHitTarget("web_px", 44);

  const innerRadiusPx = 12;
  const outerPaddingPx = 20;
  const outerRadiusPx = concentricOuterRadius(innerRadiusPx, outerPaddingPx);

  const bodyFont =
    direction === "rtl"
      ? "'IBM Plex Sans Arabic', 'IBM Plex Sans', sans-serif"
      : "'IBM Plex Sans', 'IBM Plex Sans Arabic', sans-serif";
  const monoFont = "'IBM Plex Mono', monospace";

  const panelBaseStyle: React.CSSProperties = {
    borderRadius: innerRadiusPx,
    paddingBlock: 16,
    paddingInline: 18,
    border: `1px solid ${palette.border}`,
    backgroundColor: palette.raised,
    display: "flex",
    flexDirection: "column",
    gap: 10,
    minBlockSize: 132,
    boxSizing: "border-box",
    overflowWrap: "anywhere",
  };

  return (
    <section
      dir={direction}
      data-geometry={CALIBER_GEOMETRY}
      data-design-system={CALIBER_DESIGN_SYSTEM}
      data-hold-valid={phaseState.holdValid ? "true" : "false"}
      data-phase={phaseState.phase}
      style={{
        inlineSize: "100%",
        maxBlockSize: "100svh",
        overflowY: "auto",
        borderRadius: outerRadiusPx,
        paddingBlock: outerPaddingPx,
        paddingInline: outerPaddingPx,
        backgroundColor: palette.canvas,
        color: palette.ink,
        border: `1px solid ${palette.border}`,
        boxShadow: palette.shadowMd,
        display: "flex",
        flexDirection: "column",
        gap: 16,
        fontFamily: bodyFont,
        fontWeight: 400,
        textAlign: "start",
        boxSizing: "border-box",
      }}
    >
      <header
        style={{
          display: "flex",
          flexWrap: "wrap",
          alignItems: "baseline",
          justifyContent: "space-between",
          gap: 12,
        }}
      >
        <div style={{ display: "flex", alignItems: "baseline", gap: 10 }}>
          <span
            style={{
              fontFamily: monoFont,
              fontSize: 16,
              fontWeight: 600,
              fontVariantNumeric: "tabular-nums slashed-zero",
              paddingBlock: 4,
              paddingInline: 10,
              borderRadius: 8,
              backgroundColor: palette.accentSoft,
              color: palette.ink,
              border: `1px solid ${palette.border}`,
              transform: pulse.transform,
            }}
          >
            {tipBadge}
          </span>
          <span
            style={{
              fontFamily: monoFont,
              fontSize: 14,
              fontWeight: 500,
              fontVariantNumeric: "tabular-nums slashed-zero",
              color: palette.mutedInk,
            }}
          >
            {ruleBadge}
          </span>
        </div>
        {metricLabel && metricValue ? (
          <div
            style={{
              display: "flex",
              alignItems: "baseline",
              gap: 8,
              textAlign: "end",
              marginInlineStart: "auto",
            }}
          >
            <span style={{ fontSize: 13, fontWeight: 400, color: palette.mutedInk }}>
              {renderMixedScriptText(metricLabel)}
            </span>
            <span
              style={{
                fontFamily: monoFont,
                fontSize: 16,
                fontWeight: 600,
                fontVariantNumeric: "tabular-nums slashed-zero",
                color: palette.ink,
                direction: "ltr",
                unicodeBidi: "isolate",
              }}
            >
              {metricValue}
            </span>
          </div>
        ) : null}
      </header>

      <h2
        style={{
          marginBlock: 0,
          marginInline: 0,
          fontSize: 30,
          fontWeight: 600,
          lineHeight: 1.15,
          letterSpacing: "-0.015em",
          color: palette.ink,
          textAlign: "start",
          overflowWrap: "anywhere",
        }}
      >
        {renderMixedScriptText(title)}
      </h2>

      <div
        style={{
          display: "inline-flex",
          alignItems: "center",
          alignSelf: "flex-start",
          maxInlineSize: "100%",
          overflowX: "auto",
          overflowWrap: "anywhere",
          paddingBlock: 6,
          paddingInline: 12,
          borderRadius: 8,
          backgroundColor: palette.accentSoft,
          border: `1px solid ${palette.border}`,
          fontFamily: monoFont,
          fontSize: 14,
          fontWeight: 500,
          fontVariantNumeric: "tabular-nums slashed-zero",
          color: palette.ink,
          direction: "ltr",
          boxSizing: "border-box",
        }}
      >
        <code>{cssSnippet}</code>
      </div>

      {variant === "split" ? (
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 240px), 1fr))",
            gap: 12,
          }}
        >
          <div
            style={{
              ...panelBaseStyle,
              boxShadow: phaseState.phase === "before" ? palette.shadowSm : "none",
            }}
          >
            <span
              style={{
                fontSize: 13,
                fontWeight: 600,
                color: palette.mutedInk,
                letterSpacing: "0.01em",
              }}
            >
              {renderMixedScriptText(beforeLabel)}
            </span>
            <p
              style={{
                marginBlock: 0,
                marginInline: 0,
                fontSize: 16,
                fontWeight: 400,
                lineHeight: 1.45,
                color: palette.ink,
                textAlign: "start",
              }}
            >
              {renderMixedScriptText(beforeDetail)}
            </p>
          </div>
          <div
            style={{
              ...panelBaseStyle,
              position: "relative",
              borderInlineStart: `3px solid ${palette.emeraldRing}`,
              boxShadow: phaseState.phase === "before" ? "none" : palette.shadowSm,
            }}
          >
            <div
              aria-hidden="true"
              style={{
                blockSize: 3,
                inlineSize: "100%",
                borderRadius: 2,
                backgroundColor: palette.emeraldRing,
                transformOrigin: direction === "rtl" ? "100% 50%" : "0% 50%",
                transform: `scaleX(${Math.max(0.08, phaseState.flipProgress).toFixed(4)})`,
              }}
            />
            <span
              style={{
                fontSize: 13,
                fontWeight: 600,
                color: palette.emeraldText,
                letterSpacing: "0.01em",
              }}
            >
              {renderMixedScriptText(afterLabel)}
            </span>
            <p
              style={{
                marginBlock: 0,
                marginInline: 0,
                fontSize: 16,
                fontWeight: 400,
                lineHeight: 1.45,
                color: palette.ink,
                textAlign: "start",
              }}
            >
              {renderMixedScriptText(afterDetail)}
            </p>
          </div>
        </div>
      ) : (
        <div style={{ display: "grid", minBlockSize: 140 }}>
          <div
            style={{
              ...panelBaseStyle,
              gridArea: "1 / 1",
              opacity: phaseState.beforeOpacity,
              transform: `translate3d(0, ${(phaseState.flipProgress * -6).toFixed(2)}px, 0)`,
            }}
          >
            <span style={{ fontSize: 13, fontWeight: 600, color: palette.mutedInk }}>
              {renderMixedScriptText(beforeLabel)}
            </span>
            <p
              style={{
                marginBlock: 0,
                marginInline: 0,
                fontSize: 16,
                fontWeight: 400,
                lineHeight: 1.45,
                color: palette.ink,
                textAlign: "start",
              }}
            >
              {renderMixedScriptText(beforeDetail)}
            </p>
          </div>
          <div
            style={{
              ...panelBaseStyle,
              gridArea: "1 / 1",
              borderInlineStart: `3px solid ${palette.emeraldRing}`,
              boxShadow: palette.shadowSm,
              opacity: phaseState.afterOpacity,
              clipPath: phaseState.clipPath,
              transform: `translate3d(0, ${((1 - phaseState.flipProgress) * 6).toFixed(2)}px, 0)`,
            }}
          >
            <span
              style={{
                fontSize: 13,
                fontWeight: 600,
                color: palette.emeraldText,
              }}
            >
              {renderMixedScriptText(afterLabel)}
            </span>
            <p
              style={{
                marginBlock: 0,
                marginInline: 0,
                fontSize: 16,
                fontWeight: 400,
                lineHeight: 1.45,
                color: palette.ink,
                textAlign: "start",
              }}
            >
              {renderMixedScriptText(afterDetail)}
            </p>
          </div>
        </div>
      )}

      {primaryCtaLabel && ctaGuard.ok ? (
        <div style={{ display: "flex", justifyContent: "flex-end", marginBlockStart: 4 }}>
          <button
            type="button"
            style={{
              minBlockSize: hitGuard.effectiveSize,
              minInlineSize: hitGuard.minRequired,
              paddingBlock: 10,
              paddingInline: 18,
              borderRadius: innerRadiusPx,
              border: `1px solid ${palette.accent}`,
              backgroundColor: palette.accent,
              color: scheme === "dark" ? "#0F172A" : "#FFFFFF",
              fontFamily: bodyFont,
              fontSize: 15,
              fontWeight: 600,
              outline: `2px solid ${palette.accent}`,
              outlineOffset: 2,
              cursor: "pointer",
            }}
          >
            {renderMixedScriptText(primaryCtaLabel)}
          </button>
        </div>
      ) : null}
    </section>
  );
};
