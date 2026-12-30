// SPDX-License-Identifier: Apache-2.0
/**
 * Neutral Remotion Root showcasing Caliber v2.1 motion physics primitives
 * (`ConfirmPulse`, `SharedElementMorph`, `OpticalIconSwap`, `CaliberZeroClsCaption`)
 * across 1080x1920 (9:16) and 1920x1080 (16:9) layouts.
 */

import React from "react";
import { AbsoluteFill, Composition } from "remotion";
import {
  CaliberZeroClsCaption,
  ConfirmPulse,
  OpticalIconSwap,
  SharedElementMorph,
} from "./caliber/CaliberV21MotionKit";
import {
  CALIBER_NEUTRAL_BRAND_NAME,
  resolveOverlayBrandTokens,
  type CaliberThemeScheme,
  type CaliberVideoLayout,
} from "./caliber/CaliberV21MotionPrimitives";

export interface CaliberKitPreviewProps {
  readonly layout?: CaliberVideoLayout;
  readonly scheme?: CaliberThemeScheme;
  readonly direction?: "ltr" | "rtl";
  readonly reducedMotion?: boolean;
  readonly caption?: string;
}

export const CaliberKitPreviewComposition: React.FC<CaliberKitPreviewProps> = ({
  layout = "1080x1920",
  scheme = "dark",
  direction = "ltr",
  reducedMotion = false,
  caption = "اختبار Caliber v2.1 مع 60fps بدون اهتزاز",
}) => {
  const tokens = resolveOverlayBrandTokens(scheme);
  const isPortrait = layout === "1080x1920";

  return (
    <AbsoluteFill
      dir={direction}
      data-brand={tokens.brandName}
      data-layout={layout}
      style={{
        backgroundColor: tokens.canvas,
        color: tokens.ink,
        fontFamily: direction === "rtl" ? tokens.fontArabic : tokens.fontLatin,
      }}
    >
      <SharedElementMorph
        direction={direction}
        from={{ x: isPortrait ? 144 : 96, y: isPortrait ? 340 : 120, scaleX: 0.94, scaleY: 0.94 }}
        to={{ x: isPortrait ? 144 : 128, y: isPortrait ? 380 : 144, scaleX: 1, scaleY: 1 }}
        width={isPortrait ? 792 : 640}
        height={180}
        reducedMotion={reducedMotion}
        scheme={scheme}
        style={{
          borderRadius: 16,
          paddingBlock: 20,
          paddingInline: 24,
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 16,
        }}
      >
        <ConfirmPulse
          width={240}
          height={64}
          reducedMotion={reducedMotion}
          scheme={scheme}
          style={{ borderRadius: 12, fontWeight: 600, fontSize: 22 }}
        >
          {CALIBER_NEUTRAL_BRAND_NAME}
        </ConfirmPulse>
        <OpticalIconSwap
          sizePx={48}
          reducedMotion={reducedMotion}
          scheme={scheme}
          outgoing={<span>01</span>}
          incoming={<span>02</span>}
        />
      </SharedElementMorph>

      <CaliberZeroClsCaption
        text={caption}
        layout={layout}
        direction="rtl"
        scheme={scheme}
      />
    </AbsoluteFill>
  );
};

export const CaliberV21KitRoot: React.FC = () => (
  <>
    <Composition
      id="CaliberV21KitPortrait"
      component={CaliberKitPreviewComposition}
      durationInFrames={90}
      fps={30}
      width={1080}
      height={1920}
      defaultProps={{ layout: "1080x1920", scheme: "dark", reducedMotion: false }}
    />
    <Composition
      id="CaliberV21KitLandscape"
      component={CaliberKitPreviewComposition}
      durationInFrames={90}
      fps={30}
      width={1920}
      height={1080}
      defaultProps={{ layout: "1920x1080", scheme: "light", reducedMotion: true }}
    />
  </>
);
