// SPDX-License-Identifier: Apache-2.0
/**
 * Public entry point for Chaos Cut's neutral Caliber v2.1 Remotion motion physics
 * primitives and Zero-CLS component kit.
 */

export * from "./caliber/CaliberV21MotionPrimitives";
export {
  CaliberZeroClsCaption,
  ConfirmPulse,
  OpticalAlignedRow,
  OpticalIconSwap,
  SharedElementMorph,
  type CaliberZeroClsCaptionProps,
  type ConfirmPulseProps,
  type MorphRect,
  type OpticalAlignedRowProps,
  type OpticalIconSwapProps,
  type SharedElementMorphProps,
} from "./caliber/CaliberV21MotionKit";
export {
  BEFORE_AFTER_MIN_STATE_HOLD_SEC,
  BeforeAfterUiPolishCard,
  formatCatalogTipBadge,
  formatPolishRuleId,
  resolveBeforeAfterPhase,
  validateBeforeAfterHold,
  type BeforeAfterUiPolishCardProps,
  type BeforeAfterVariant,
  type CardColorScheme,
} from "./cards/BeforeAfterUiPolishCard";
