import React from "react";
import { AbsoluteFill, Img, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import registry from "../brand-logos/registry.json";
import houseStandards from "../house-standards.json";

export type MentionedToolId = keyof typeof registry.mentioned_tools;
export type FirstPartyBrandId = "automatest" | "chaosengine" | "shaft-engine";

type MentionedToolEntry = {
  display_name: string;
  aliases?: string[];
  brand_hex: string;
  plate_bg: string;
  svg?: string;
  no_official_mark_exists?: boolean;
  official_mark_unavailable?: boolean;
  typography_badge_allowed?: boolean;
  source_note?: string;
};

export interface MentionedToolCue {
  toolId: MentionedToolId;
  /** Entrance frame derived from word timings in the episode plan (or supply entranceSec). */
  entranceFrame?: number;
  /** Entrance timestamp in seconds from word timings (floored to frames via house motion.time_quantise). */
  entranceSec?: number;
}

const MENTIONED_TOOLS: Record<string, MentionedToolEntry> = registry.mentioned_tools;
const AUTOMATEST_PLATE_BG =
  registry.first_party_brands.automatest.plate_background || registry.policy.automatest_plate_bg;
const AUTOMATEST_STANDARD_LOGO_HEIGHT_PX = registry.first_party_brands.automatest.logo_height_px;
const DEFAULT_BOARD_BG = registry.policy.board_bg;
const DEFAULT_BADGE_LABEL_COLOR = registry.policy.badge_label_color;

// House rule: plate bug margins must be >= 48 px in every mode (read from shared/house-standards.json).
const MIN_PLATE_MARGIN_PX = houseStandards.safe_zones_1920x1080.top;
const PLATE_BUG_MARGINS = {
  compact: {
    top: Math.max(MIN_PLATE_MARGIN_PX, houseStandards.safe_zones_1080x1920.top),
    left: Math.max(MIN_PLATE_MARGIN_PX, houseStandards.safe_zones_1080x1920.left),
  },
  standard: {
    top: Math.max(MIN_PLATE_MARGIN_PX, houseStandards.safe_zones_1920x1080.top),
    left: Math.max(MIN_PLATE_MARGIN_PX, houseStandards.safe_zones_1920x1080.left),
  },
} as const;

export const OfficialAutomatestWhitePlateBug: React.FC<{
  compact?: boolean;
  plateBg?: string;
}> = ({ compact = false, plateBg = AUTOMATEST_PLATE_BG }) => {
  const logoHeight = compact ? 28 : AUTOMATEST_STANDARD_LOGO_HEIGHT_PX;
  const margins = compact ? PLATE_BUG_MARGINS.compact : PLATE_BUG_MARGINS.standard;
  return (
    <div
      style={{
        position: "absolute",
        top: margins.top,
        left: margins.left,
        backgroundColor: plateBg,
        padding: `${logoHeight}px`,
        borderRadius: 14,
        display: "inline-flex",
        alignItems: "center",
        boxShadow: "0 8px 24px rgba(0, 0, 0, 0.30)",
        zIndex: 50,
      }}
    >
      <Img
        src={staticFile("brand/automatest/wordmark-clean.png")}
        style={{ height: logoHeight, width: "auto", display: "block" }}
      />
    </div>
  );
};

export const OfficialFirstPartyLogo: React.FC<{
  brand: FirstPartyBrandId;
  variant?: "symbol" | "lockup";
  allowShaftMentionedOnly?: boolean;
  heightPx?: number;
  compact?: boolean;
  plateBg?: string;
}> = ({
  brand,
  variant = "lockup",
  allowShaftMentionedOnly = false,
  heightPx = 112,
  compact = false,
  plateBg = AUTOMATEST_PLATE_BG,
}) => {
  if (brand === "shaft-engine" && !allowShaftMentionedOnly) {
    throw new Error(
      "Mentioned-Only Firewall: SHAFT Engine mark blocked in beats/cuts where SHAFT is not spoken aloud."
    );
  }
  if (brand === "automatest") {
    return <OfficialAutomatestWhitePlateBug compact={compact} plateBg={plateBg} />;
  }
  const file =
    brand === "chaosengine"
      ? variant === "lockup"
        ? "brand/chaosengine/official-chaosengine-lockup-dark.svg"
        : "brand/chaosengine/official-chaosengine-symbol-dark.svg"
      : variant === "lockup"
      ? "brand/shaft/official-shaft-lockup-dark.svg"
      : "brand/shaft/official-shaft-symbol-dark.svg";

  return <Img src={staticFile(file)} style={{ height: heightPx, width: "auto", display: "block" }} />;
};

export const OfficialMentionedToolBadge: React.FC<{
  toolId: MentionedToolId;
  entranceFrame: number;
  labelColor?: string;
}> = ({ toolId, entranceFrame, labelColor = DEFAULT_BADGE_LABEL_COLOR }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const entry = MENTIONED_TOOLS[toolId];
  if (!entry) {
    throw new Error(
      `Brand Authenticity Gate: Unregistered mentioned tool '${String(toolId)}'.`
    );
  }
  const markUnavailable =
    entry.no_official_mark_exists === true || entry.official_mark_unavailable === true;
  if (markUnavailable) {
    if (entry.typography_badge_allowed !== true) {
      throw new Error(
        `Brand Authenticity Gate: Official mark unavailable for '${String(toolId)}' and registry does not allow a typography badge.`
      );
    }
  } else if (!entry.svg) {
    throw new Error(
      `Brand Authenticity Gate: Missing official verified SVG for mentioned tool '${String(toolId)}'. Stand-ins are forbidden.`
    );
  }
  const pop = spring({
    frame: Math.max(0, frame - entranceFrame),
    fps,
    config: { damping: 16, stiffness: 200 },
  });
  const dataUri =
    !markUnavailable && entry.svg
      ? `data:image/svg+xml;utf8,${encodeURIComponent(entry.svg)}`
      : null;

  return (
    <div
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: 18,
        padding: "18px 28px",
        borderRadius: 18,
        backgroundColor: entry.plate_bg,
        border: `2px solid ${entry.brand_hex}`,
        transform: `scale(${0.9 + 0.1 * pop})`,
        opacity: pop,
      }}
    >
      {dataUri ? <Img src={dataUri} style={{ width: 44, height: 44, objectFit: "contain" }} /> : null}
      <span
        style={{
          fontFamily: "'IBM Plex Sans', sans-serif",
          fontSize: 28,
          fontWeight: 700,
          color: labelColor,
        }}
      >
        {entry.display_name}
      </span>
    </div>
  );
};

export const MentionedCodingAgentsBoard: React.FC<{
  cut: "short_9x16" | "full_16x9";
  /** Spoken tools in this beat and their word-timed entrance cues from plan data. */
  mentionedTools: MentionedToolCue[];
  backgroundColor?: string;
  plateBg?: string;
  labelColor?: string;
}> = ({
  cut,
  mentionedTools,
  backgroundColor = DEFAULT_BOARD_BG,
  plateBg = AUTOMATEST_PLATE_BG,
  labelColor = DEFAULT_BADGE_LABEL_COLOR,
}) => {
  const { fps } = useVideoConfig();

  return (
    <AbsoluteFill
      style={{
        backgroundColor,
        justifyContent: "center",
        alignItems: "center",
        padding: 64,
        gap: 36,
      }}
    >
      <OfficialAutomatestWhitePlateBug compact={cut === "short_9x16"} plateBg={plateBg} />
      <OfficialFirstPartyLogo
        brand="chaosengine"
        variant="lockup"
        heightPx={cut === "short_9x16" ? 88 : 112}
      />
      <div
        style={{
          display: "flex",
          flexWrap: "wrap",
          justifyContent: "center",
          gap: 24,
          maxWidth: cut === "short_9x16" ? 960 : 1640,
        }}
      >
        {mentionedTools.map((cue) => {
          const cueFrame =
            typeof cue.entranceFrame === "number"
              ? cue.entranceFrame
              : typeof cue.entranceSec === "number"
              ? Math.floor(cue.entranceSec * fps)
              : null;
          if (cueFrame === null) {
            throw new Error(
              `MentionedCodingAgentsBoard: tool '${String(cue.toolId)}' requires entranceFrame or entranceSec from word timings.`
            );
          }
          return (
            <OfficialMentionedToolBadge
              key={`${String(cue.toolId)}-${cueFrame}`}
              toolId={cue.toolId}
              entranceFrame={cueFrame}
              labelColor={labelColor}
            />
          );
        })}
      </div>
    </AbsoluteFill>
  );
};
