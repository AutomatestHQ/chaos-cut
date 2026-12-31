// SPDX-License-Identifier: Apache-2.0
/**
 * Caliber v2.1 Neutral Remotion Motion Physics Primitives & Zero-CLS Component Kit.
 *
 * Exports named spring primitives (`ConfirmPulse`, `SharedElementMorph`, `OpticalIconSwap`)
 * and `CaliberZeroClsCaption` parameterized strictly by overlay brand tokens (neutral
 * `Example Studio` defaults, Obsidian-First `#0F172A` & Calm Canvas `#FFFFFF`, IBM Plex
 * typography, `reduced_motion_ms: 0`, logical CSS properties only, no zero-scale pops).
 */

import React from "react";
import { useCurrentFrame, useVideoConfig } from "remotion";
import {
  ARABIC_LETTER_RE,
  CALIBER_DESIGN_SYSTEM,
  CALIBER_GEOMETRY,
  CALIBER_OPTICAL_MIDLINE_TOLERANCE_PX,
  CALIBER_REDUCED_MOTION_MS,
  assertZeroClsDimensions,
  computeRtlCaptionBoundingBox,
  evaluateConfirmPulse,
  evaluateOpticalIconSwap,
  evaluateSharedElementMorph,
  resolveOverlayBrandTokens,
  segmentMixedScriptBdi,
  type CaliberOverlayBrandTokens,
  type CaliberThemeScheme,
  type CaliberVideoLayout,
  type SpringConfig,
} from "./CaliberV21MotionPrimitives";

export interface ConfirmPulseProps {
  readonly startFrame?: number;
  readonly durationMs?: number;
  readonly peakScale?: number;
  readonly reducedMotion?: boolean;
  readonly highFrequency?: boolean;
  readonly scheme?: CaliberThemeScheme;
  readonly brandTokens?: Partial<CaliberOverlayBrandTokens>;
  readonly width?: number;
  readonly height?: number;
  readonly children: React.ReactNode;
  readonly style?: React.CSSProperties;
}

/**
 * [11] ConfirmPulse: bounded tactile micro-pulse parameterized by overlay brand tokens.
 * Collapses to 0ms static fallback when reducedMotion or highFrequency is enabled.
 */
export const ConfirmPulse: React.FC<ConfirmPulseProps> = ({
  startFrame = 0,
  durationMs = 240,
  peakScale = 1.04,
  reducedMotion = false,
  highFrequency = false,
  scheme = "dark",
  brandTokens,
  width,
  height,
  children,
  style,
}) => {
  const frame = useCurrentFrame();
  const { fps: rawFps } = useVideoConfig();
  const fps = Number.isFinite(rawFps) && rawFps > 0 ? rawFps : 30;
  const tokens = resolveOverlayBrandTokens(scheme, brandTokens);
  const pulse = evaluateConfirmPulse(frame, fps, {
    startFrame,
    durationMs,
    peakScale,
    reducedMotion,
    highFrequency,
  });
  const validatedWidth =
    width !== undefined ? assertZeroClsDimensions(width, 1).width : undefined;
  const validatedHeight =
    height !== undefined ? assertZeroClsDimensions(1, height).height : undefined;

  return (
    <div
      data-caliber-primitive="ConfirmPulse"
      data-design-system={CALIBER_DESIGN_SYSTEM}
      data-geometry={CALIBER_GEOMETRY}
      data-brand={tokens.brandName}
      data-reduced-motion-ms={CALIBER_REDUCED_MOTION_MS}
      data-optical-midline-tolerance-px={CALIBER_OPTICAL_MIDLINE_TOLERANCE_PX}
      style={{
        display: "inline-flex",
        alignItems: "center",
        justifyContent: "center",
        boxSizing: "border-box",
        inlineSize: validatedWidth,
        blockSize: validatedHeight,
        backgroundColor: tokens.raised,
        color: tokens.ink,
        border: `1px solid ${tokens.border}`,
        fontFamily: tokens.fontLatin,
        opacity: pulse.opacity,
        transform: pulse.transform,
        ...style,
      }}
    >
      {children}
    </div>
  );
};

export interface MorphRect {
  readonly x: number;
  readonly y: number;
  readonly scaleX: number;
  readonly scaleY: number;
}

export interface SharedElementMorphProps {
  readonly from: MorphRect;
  readonly to: MorphRect;
  readonly width: number;
  readonly height: number;
  readonly direction?: "ltr" | "rtl";
  readonly startFrame?: number;
  readonly durationMs?: number;
  readonly reducedMotion?: boolean;
  readonly springConfig?: Partial<SpringConfig>;
  readonly scheme?: CaliberThemeScheme;
  readonly brandTokens?: Partial<CaliberOverlayBrandTokens>;
  readonly children: React.ReactNode;
  readonly style?: React.CSSProperties;
}

/**
 * [12] SharedElementMorph: transform/opacity-only spring morph with explicit Zero-CLS dimensions.
 * Handles both LTR and RTL coordinate directions cleanly without right-edge clipping, and
 * collapses to target state in 0ms when reducedMotion is enabled.
 */
export const SharedElementMorph: React.FC<SharedElementMorphProps> = ({
  from,
  to,
  width,
  height,
  direction = "ltr",
  startFrame = 0,
  durationMs = 320,
  reducedMotion = false,
  springConfig,
  scheme = "dark",
  brandTokens,
  children,
  style,
}) => {
  const frame = useCurrentFrame();
  const { fps: rawFps } = useVideoConfig();
  const fps = Number.isFinite(rawFps) && rawFps > 0 ? rawFps : 30;
  const dims = assertZeroClsDimensions(width, height);
  const tokens = resolveOverlayBrandTokens(scheme, brandTokens);
  const morph = evaluateSharedElementMorph(frame, fps, from, to, {
    startFrame,
    durationMs,
    reducedMotion,
    springConfig,
  });
  const isRtl = direction === "rtl";
  const tx = isRtl ? -morph.x : morph.x;
  const logicalTransform = `translate3d(${tx}px, ${morph.y}px, 0) scale(${morph.scaleX}, ${morph.scaleY})`;

  return (
    <div
      dir={direction}
      style={{
        position: "absolute",
        inset: 0,
        pointerEvents: "none",
      }}
    >
      <div
        dir={direction}
        data-caliber-primitive="SharedElementMorph"
        data-design-system={CALIBER_DESIGN_SYSTEM}
        data-geometry={CALIBER_GEOMETRY}
        data-brand={tokens.brandName}
        data-direction={direction}
        data-inline-polarity={isRtl ? -1 : 1}
        data-reduced-motion-ms={CALIBER_REDUCED_MOTION_MS}
        data-optical-midline-tolerance-px={CALIBER_OPTICAL_MIDLINE_TOLERANCE_PX}
        style={{
          position: "absolute",
          insetInlineStart: 0,
          insetBlockStart: 0,
          inlineSize: dims.width,
          blockSize: dims.height,
          boxSizing: "border-box",
          pointerEvents: "auto",
          backgroundColor: tokens.raised,
          color: tokens.ink,
          border: `1px solid ${tokens.border}`,
          fontFamily: isRtl ? tokens.fontArabic : tokens.fontLatin,
          opacity: morph.opacity,
          transform: logicalTransform,
          transformOrigin: isRtl ? "100% 0%" : "0% 0%",
          ...style,
        }}
      >
        {children}
      </div>
    </div>
  );
};

export interface OpticalAlignedRowProps {
  readonly direction?: "ltr" | "rtl";
  readonly height?: number;
  readonly gapPx?: number;
  readonly paddingInlinePx?: number;
  readonly paddingBlockPx?: number;
  readonly scheme?: CaliberThemeScheme;
  readonly brandTokens?: Partial<CaliberOverlayBrandTokens>;
  readonly children: React.ReactNode;
  readonly style?: React.CSSProperties;
}

function assertNonNegativeSpacing(value: number, label: string): number {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) {
    throw new RangeError(`${label} must be a finite number >= 0, got ${String(value)}`);
  }
  return value;
}

/**
 * Optical midline-aligned flex row parameterized by logical RTL/LTR direction and
 * Caliber v2.1 tolerance metadata (`data-optical-midline-tolerance-px="1.5"`).
 */
export const OpticalAlignedRow: React.FC<OpticalAlignedRowProps> = ({
  direction = "ltr",
  height,
  gapPx = 12,
  paddingInlinePx = 16,
  paddingBlockPx = 8,
  scheme = "dark",
  brandTokens,
  children,
  style,
}) => {
  const tokens = resolveOverlayBrandTokens(scheme, brandTokens);
  const validatedHeight =
    height !== undefined ? assertZeroClsDimensions(1, height).height : undefined;
  const safeGapPx = assertNonNegativeSpacing(gapPx, "gapPx");
  const safePaddingInlinePx = assertNonNegativeSpacing(paddingInlinePx, "paddingInlinePx");
  const safePaddingBlockPx = assertNonNegativeSpacing(paddingBlockPx, "paddingBlockPx");
  const isRtl = direction === "rtl";

  return (
    <div
      dir={direction}
      data-caliber-primitive="OpticalAlignedRow"
      data-design-system={CALIBER_DESIGN_SYSTEM}
      data-geometry={CALIBER_GEOMETRY}
      data-brand={tokens.brandName}
      data-direction={direction}
      data-inline-polarity={isRtl ? -1 : 1}
      data-reduced-motion-ms={CALIBER_REDUCED_MOTION_MS}
      data-optical-midline-tolerance-px={CALIBER_OPTICAL_MIDLINE_TOLERANCE_PX}
      style={{
        display: "flex",
        flexDirection: "row",
        alignItems: "center",
        justifyContent: "space-between",
        boxSizing: "border-box",
        blockSize: validatedHeight,
        gap: safeGapPx,
        paddingInline: safePaddingInlinePx,
        paddingBlock: safePaddingBlockPx,
        fontFamily: isRtl ? tokens.fontArabic : tokens.fontLatin,
        color: tokens.ink,
        ...style,
      }}
    >
      {children}
    </div>
  );
};

export interface OpticalIconSwapProps {
  readonly outgoing: React.ReactNode;
  readonly incoming: React.ReactNode;
  readonly sizePx?: number;
  readonly startFrame?: number;
  readonly durationMs?: number;
  readonly minScale?: number;
  readonly reducedMotion?: boolean;
  readonly scheme?: CaliberThemeScheme;
  readonly brandTokens?: Partial<CaliberOverlayBrandTokens>;
  readonly style?: React.CSSProperties;
}

/**
 * [13] OpticalIconSwap: Zero-CLS fixed-box cross-fade with non-zero micro-scale.
 * Collapses instantaneously (`reduced_motion_ms: 0`) to the incoming icon under reducedMotion.
 */
export const OpticalIconSwap: React.FC<OpticalIconSwapProps> = ({
  outgoing,
  incoming,
  sizePx = 44,
  startFrame = 0,
  durationMs = 180,
  minScale = 0.86,
  reducedMotion = false,
  scheme = "dark",
  brandTokens,
  style,
}) => {
  const frame = useCurrentFrame();
  const { fps: rawFps } = useVideoConfig();
  const fps = Number.isFinite(rawFps) && rawFps > 0 ? rawFps : 30;
  const dims = assertZeroClsDimensions(sizePx, sizePx);
  const tokens = resolveOverlayBrandTokens(scheme, brandTokens);
  const swap = evaluateOpticalIconSwap(frame, fps, {
    startFrame,
    durationMs,
    minScale,
    reducedMotion,
  });

  const layerStyle: React.CSSProperties = {
    gridArea: "1 / 1",
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    inlineSize: dims.width,
    blockSize: dims.height,
  };

  return (
    <span
      data-caliber-primitive="OpticalIconSwap"
      data-design-system={CALIBER_DESIGN_SYSTEM}
      data-geometry={CALIBER_GEOMETRY}
      data-brand={tokens.brandName}
      data-reduced-motion-ms={CALIBER_REDUCED_MOTION_MS}
      data-optical-midline-tolerance-px={CALIBER_OPTICAL_MIDLINE_TOLERANCE_PX}
      style={{
        display: "inline-grid",
        inlineSize: dims.width,
        blockSize: dims.height,
        boxSizing: "border-box",
        color: tokens.ink,
        ...style,
      }}
    >
      <span
        style={{
          ...layerStyle,
          opacity: swap.outgoingOpacity,
          transform: swap.outgoingTransform,
        }}
      >
        {outgoing}
      </span>
      <span
        style={{
          ...layerStyle,
          opacity: swap.incomingOpacity,
          transform: swap.incomingTransform,
        }}
      >
        {incoming}
      </span>
    </span>
  );
};

function renderNeutralMixedBidi(text: string): React.ReactNode {
  const segments = segmentMixedScriptBdi(text);
  return segments.map((seg, idx) => {
    if (!seg.isLtrToken) {
      return <React.Fragment key={`t-${idx}`}>{seg.text}</React.Fragment>;
    }
    const prev = idx > 0 ? segments[idx - 1] : undefined;
    const next = idx + 1 < segments.length ? segments[idx + 1] : undefined;
    const leadSpace = Boolean(prev && prev.text.length > 0 && ARABIC_LETTER_RE.test(prev.text[prev.text.length - 1]));
    const trailSpace = Boolean(next && next.text.length > 0 && ARABIC_LETTER_RE.test(next.text[0]));
    return (
      <React.Fragment key={`b-${idx}`}>
        {leadSpace ? " " : null}
        <bdi dir="ltr" style={{ unicodeBidi: "isolate" }}>
          {seg.text}
        </bdi>
        {trailSpace ? " " : null}
      </React.Fragment>
    );
  });
}

export interface CaliberZeroClsCaptionProps {
  readonly text: string;
  readonly layout: CaliberVideoLayout;
  readonly direction?: "rtl" | "ltr";
  readonly heightPx?: number;
  readonly maxWidthPx?: number;
  readonly youtubeHosted?: boolean;
  readonly scheme?: CaliberThemeScheme;
  readonly brandTokens?: Partial<CaliberOverlayBrandTokens>;
  readonly style?: React.CSSProperties;
}

/**
 * Zero-CLS Arabic/English mixed RTL/LTR caption container anchored strictly inside
 * 1080x1920 or 1920x1080 safe-zone margins with IBM Plex typography.
 */
export const CaliberZeroClsCaption: React.FC<CaliberZeroClsCaptionProps> = ({
  text,
  layout,
  direction = "rtl",
  heightPx,
  maxWidthPx,
  youtubeHosted = true,
  scheme = "dark",
  brandTokens,
  style,
}) => {
  const tokens = resolveOverlayBrandTokens(scheme, brandTokens);
  const box = computeRtlCaptionBoundingBox(layout, {
    heightPx,
    maxWidthPx,
    youtubeHosted,
  });

  return (
    <div
      dir={direction}
      data-caliber-primitive="CaliberZeroClsCaption"
      data-design-system={CALIBER_DESIGN_SYSTEM}
      data-geometry={CALIBER_GEOMETRY}
      data-brand={tokens.brandName}
      data-layout={box.layout}
      data-safe-x={box.x}
      data-safe-y={box.y}
      data-safe-w={box.width}
      data-safe-h={box.height}
      style={{
        position: "absolute",
        insetInlineStart: box.x,
        insetBlockStart: box.y,
        inlineSize: box.width,
        blockSize: box.height,
        boxSizing: "border-box",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        paddingBlock: 14,
        paddingInline: 24,
        borderRadius: 12,
        backgroundColor: tokens.canvas,
        color: tokens.ink,
        border: `1px solid ${tokens.border}`,
        fontFamily: direction === "rtl" ? tokens.fontArabic : tokens.fontLatin,
        fontSize: layout === "1080x1920" ? 48 : 40,
        fontWeight: 600,
        lineHeight: 1.2,
        textAlign: "start",
        overflow: "hidden",
        ...style,
      }}
    >
      <span style={{ maxInlineSize: "100%", overflowWrap: "anywhere" }}>
        {renderNeutralMixedBidi(text)}
      </span>
    </div>
  );
};
