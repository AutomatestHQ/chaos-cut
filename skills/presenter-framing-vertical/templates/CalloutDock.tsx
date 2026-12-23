// Callout / badge dock for PRESENTER shots. Default: the band below the face-exclusion zone and above the captions (theme DOCK).
// When the mouth/chin reach the caption band (a close take inside a window/CRT), that lower dock does not exist:
//   placement="above" puts the callout in the headroom above the hair (still never over eyes/mouth). Clip falling debris/particles to that dock.
// If a mascot sprite sits in the dock band, pass besideSprite: the dock starts at sprite right edge + pad instead of centring under it.
// Callouts on full-screen B-roll (no person behind) may go elsewhere. FACE_ZONE is per take/layout — set it in brand-kit.layoutPx after measuring.
import React from "react";
import { Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { AR_FONT, LATIN_FONT } from "./fonts";
import { COLOR, FACE_ZONE, G } from "./theme";
import { calloutBox, type Shot } from "./layout.ts";   // the same box export_overlays.ts exports for the face keep-out gate

const isLatinToken = (tok: string) => /[A-Za-z0-9]/.test(tok) && !/[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]/.test(tok);

const hasArabic = (s: string) => /[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]/.test(s);
const MixedBidiText: React.FC<{ text: string }> = ({ text }) => (
  !hasArabic(text) ? (
    <bdi dir="ltr" style={{ unicodeBidi: "isolate", fontFamily: LATIN_FONT }}>{text}</bdi>
  ) : (
    <>
      {text.split(/(\s+)/).map((tok, i) =>
        /^\s+$/.test(tok) ? tok : isLatinToken(tok) ? (
          <bdi key={i} dir="ltr" style={{ unicodeBidi: "isolate", fontFamily: LATIN_FONT }}>{tok}</bdi>
        ) : (
          <bdi key={i} dir="rtl" style={{ unicodeBidi: "isolate", fontFamily: AR_FONT }}>{tok}</bdi>
        )
      )}
    </>
  )
);

export const CalloutDock: React.FC<{
  title: string; sub?: string; svg?: string; iconBg?: string; color?: string; besideSprite?: boolean; placement?: "below" | "above";
  layout?: Shot["layout"]; t0?: number; t1?: number;
}> = ({ title, sub, svg, iconBg, color = COLOR.gold, besideSprite = false, placement = "below", layout = "presenter" }) => {
  const frame = useCurrentFrame(), { fps } = useVideoConfig();
  const { x: left, y, w, h: height } = calloutBox(G, { title, placement, besideSprite, t0: 0, t1: 0 }, layout);
  const overlaps = y < FACE_ZONE.bottom && y + height > FACE_ZONE.top;
  if (overlaps) throw new Error(`CalloutDock y=${y} h=${height} overlaps the face zone ${FACE_ZONE.top}-${FACE_ZONE.bottom}; measure the band and use placement="above" or a top outside it`);
  const s = spring({ frame, fps, config: { damping: 14, stiffness: 240 } });
  const compact = height <= 140;
  const glintX = interpolate(frame, [2, 22], [-160, 560], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  return (
    <div style={{ position: "absolute", left, width: w, top: y, height, overflow: "hidden", display: "flex", alignItems: "flex-start", justifyContent: "center", opacity: s, transform: `scale(${0.85 + 0.15 * s})` }}>
      <div dir="rtl" lang="ar" style={{ position: "relative", overflow: "hidden", display: "flex", alignItems: "center", gap: compact ? 14 : 18, padding: compact ? "8px 20px" : "14px 26px", backgroundColor: "rgba(17,17,17,0.92)", border: `3px solid ${color}`, boxShadow: `6px 6px 0 ${COLOR.shadow}`, textAlign: "center" }}>
        <div style={{ position: "absolute", left: glintX, top: 0, width: 120, height: 3, background: `linear-gradient(90deg, transparent, #38BDF8, ${color}, transparent)` }} />
        {svg ? (
          <div style={{ backgroundColor: iconBg ?? "transparent", padding: compact ? "6px 10px" : "8px 12px", borderRadius: 4, display: "flex", alignItems: "center", justifyContent: "center" }}>
            <Img src={staticFile(svg)} style={{ height: compact ? 48 : 64, maxWidth: compact ? 132 : 160, objectFit: "contain" }} />
          </div>
        ) : null}
        <div style={{ textAlign: "center" }}>
          <div style={{ color, fontSize: compact ? 26 : 32, fontFamily: AR_FONT, fontWeight: 700 }}><MixedBidiText text={title} /></div>
          {sub ? <div style={{ color: COLOR.text, fontSize: compact ? 20 : 24, fontFamily: AR_FONT, marginTop: compact ? 4 : 8 }}><MixedBidiText text={sub} /></div> : null}
        </div>
      </div>
    </div>
  );
};
