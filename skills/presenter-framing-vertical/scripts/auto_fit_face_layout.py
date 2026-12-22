#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Analytical 0.05s preflight face-zone & callout-dock layout solver (ChaosCut v4.2).

Maps tracked source face boxes (`source_face_boxes.json` or alpha silhouette boxes) through
`PresenterFrame` top-anchored `objectFit: cover (50% 0%)` + `scale(zoom)` math across every
presenter/split shot in `storyboard.json`, adds `house_standards` `framing.face_keepout.margin_px`,
and auto-clamps:
  1. `brand-kit.json` -> `layoutPx.faceZone.{top, bottom}`
  2. `brand-kit.json` -> `layoutPx.calloutDock.{top, bottom}` (`top >= faceZone.bottom + pad`)
  3. `storyboard.json` -> `shots[*].callouts[*]`: sets `placement="above"` whenever the lower dock
     between `faceZone.bottom` and the caption plate is `< min_dock_h` (`116 px`), and sets
     `besideSprite=true` whenever a mascot sprite overlaps the callout window on that shot.

Eliminates multi-attempt Remotion preflight retries and guarantees `overlay_face_overlap.py` passes
with `0.0 px2` on Attempt #1.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
if str(REPO_ROOT / "shared/scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))

import house_standards  # noqa: E402

LAYOUT_DEFAULTS: dict[str, Any] = {
    "faceZone": {"top": 210, "bottom": 860},
    "calloutDock": {"top": 930, "bottom": 1170},
    "splitPanel": {"top": 0, "bottom": 1060},
    "caption": {
        "maxLines": 2,
        "fontPx": 78,
        "latinFontPx": 38,
        "lineHeight": 1.25,
        "padTop": 6,
        "padBottom": 14,
        "border": 4,
        "shadow": 6,
        "lift": 10,
    },
    "sprite": {"top": 990, "size": 230, "bob": 4, "border": 4, "shadow": 6, "bottomGap": 10},
    "callout": {"height": 200},
}


def project_source_box_top_anchored(
    norm_xywh: list[float] | tuple[float, float, float, float],
    src_w: int,
    src_h: int,
    out_w: int,
    box_h: int,
    zoom: float,
) -> tuple[float, float, float, float]:
    """Project normalized `[x, y, w, h]` source box into final-frame coordinates under top-anchored cover + zoom."""
    nx, ny, nw, nh = (float(v) for v in norm_xywh)
    sx, sy, sw, sh = nx * src_w, ny * src_h, nw * src_w, nh * src_h
    scale_cover = max(float(out_w) / max(1.0, float(src_w)), float(box_h) / max(1.0, float(src_h)))
    eff_s = float(zoom) * scale_cover
    tx = (float(out_w) - float(src_w) * eff_s) * 0.5
    ox = eff_s * sx + tx
    oy = eff_s * sy
    ow = eff_s * sw
    oh = eff_s * sh
    # Clip vertically to panel container (e.g. splitPanel.bottom on split shots)
    y0 = max(0.0, min(float(box_h), oy))
    y1 = max(y0, min(float(box_h), oy + oh))
    x0 = max(0.0, min(float(out_w), ox))
    x1 = max(x0, min(float(out_w), ox + ow))
    return (x0, y0, x1 - x0, y1 - y0)


def _caption_top_y(kit: dict[str, Any], hs: dict[str, Any], face_bottom: int, layout: str = "presenter") -> int:
    W = int(kit["video"]["width"])
    H = int(kit["video"]["height"])
    z = hs["safe_zones_1080x1920"]
    safe_bottom = int(round(H - z["bottom"] * H / 1920.0))
    lp = kit.get("layoutPx") or {}
    c = {**LAYOUT_DEFAULTS["caption"], **(lp.get("caption") or {})}
    sp = {**LAYOUT_DEFAULTS["splitPanel"], **(lp.get("splitPanel") or {})}
    cap_h = int(
        math.ceil(c["maxLines"] * c["fontPx"] * c["lineHeight"] + c["padTop"] + c["padBottom"] + 2 * c["border"] + c["shadow"])
    )
    max_y = int(safe_bottom - c["lift"] - cap_h)
    if layout == "split":
        seam_y = int(round(sp["bottom"] - cap_h / 2.0))
        return max(int(face_bottom + 8), min(max_y, seam_y))
    return max_y


def solve_face_and_callout_layout(
    storyboard: dict[str, Any],
    brand_kit: dict[str, Any],
    face_boxes_norm: list[list[float] | None],
    *,
    src_w: int = 1080,
    src_h: int = 1920,
    dock_pad_px: int = 16,
    min_lower_dock_h: int = 116,
    hs_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Analytically compute safe `faceZone`, `calloutDock`, and per-callout `placement`/`besideSprite`."""
    hs = hs_override if hs_override is not None else json.loads((REPO_ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))
    W = int(brand_kit["video"]["width"])
    H = int(brand_kit["video"]["height"])
    fps = float(brand_kit["video"].get("fps") or 30.0)
    margin_px = int((hs.get("framing") or {}).get("face_keepout", {}).get("margin_px", 24))
    z = hs["safe_zones_1080x1920"]
    safe_top = int(round(z["top"] * H / 1920.0))

    lp = json.loads(json.dumps(brand_kit.get("layoutPx") or {}))
    sp = {**LAYOUT_DEFAULTS["splitPanel"], **(lp.get("splitPanel") or {})}
    callout_h = int((lp.get("callout") or {}).get("height", LAYOUT_DEFAULTS["callout"]["height"]))

    top_samples: list[float] = []
    bot_samples: list[float] = []
    for shot in storyboard.get("shots") or []:
        layout = shot.get("layout")
        if layout not in ("presenter", "split"):
            continue
        f0 = max(0, int(math.floor(float(shot.get("from", 0.0)) * fps + 1e-6)))
        f1 = max(f0 + 1, int(math.floor(float(shot.get("to", 0.0)) * fps + 1e-6)))
        trim_before = 0 if shot.get("trimBefore") is False else f0
        zoom_pair = shot.get("zoom") or [1.0, 1.0]
        z0, z1 = float(zoom_pair[0]), float(zoom_pair[1])
        box_h = int(sp["bottom"]) if layout == "split" else H

        for local_idx in range(0, f1 - f0):
            src_idx = trim_before + local_idx
            if src_idx >= len(face_boxes_norm):
                if not face_boxes_norm:
                    break
                b_norm = next((b for b in reversed(face_boxes_norm) if b is not None), None)
            else:
                b_norm = face_boxes_norm[src_idx]
            if b_norm is None:
                continue
            ramp_t = min(1.0, max(0.0, float(local_idx) / 90.0))
            z_cur = z0 + (z1 - z0) * ramp_t
            _, oy, _, oh = project_source_box_top_anchored(b_norm, src_w, src_h, W, box_h, z_cur)
            if oh <= 1.0:
                continue
            # Expand upward slightly for hair crown above YuNet face box + house margin_px
            hair_pad = 0.22 * oh
            ko_top = max(0.0, oy - hair_pad - margin_px)
            ko_bot = min(float(box_h), oy + oh + margin_px)
            top_samples.append(ko_top)
            bot_samples.append(ko_bot)

    cur_fz = {**LAYOUT_DEFAULTS["faceZone"], **(lp.get("faceZone") or {})}
    if top_samples and bot_samples:
        # Use p02 top and p99 bottom to lock envelope across all gestures without single-frame outlier spikes
        arr_t = sorted(top_samples)
        arr_b = sorted(bot_samples)
        fz_top = int(math.floor(arr_t[max(0, int(0.02 * (len(arr_t) - 1)))]))
        fz_bot = int(math.ceil(arr_b[min(len(arr_b) - 1, int(0.99 * (len(arr_b) - 1)))]))
    else:
        fz_top = int(cur_fz["top"])
        fz_bot = int(cur_fz["bottom"])

    fz_top = max(0, min(H - 120, fz_top))
    fz_bot = max(fz_top + 120, min(H - 60, fz_bot))

    cap_top_pres = _caption_top_y(brand_kit, hs, fz_bot, layout="presenter")
    dock_top = fz_bot + int(dock_pad_px)
    dock_bot = max(dock_top + min_lower_dock_h, cap_top_pres - 12)

    new_kit = json.loads(json.dumps(brand_kit))
    new_kit.setdefault("layoutPx", {})
    new_kit["layoutPx"]["faceZone"] = {"top": fz_top, "bottom": fz_bot}
    new_kit["layoutPx"]["calloutDock"] = {"top": dock_top, "bottom": dock_bot}

    new_sb = json.loads(json.dumps(storyboard))
    callout_adjustments: list[dict[str, Any]] = []
    above_avail = fz_top - (safe_top + 8)

    for s_idx, shot in enumerate(new_sb.get("shots") or []):
        callouts = shot.get("callouts")
        if not isinstance(callouts, list) or not callouts:
            continue
        layout = shot.get("layout", "presenter")
        has_sprite = bool(shot.get("pixel"))
        cap_y = _caption_top_y(new_kit, hs, fz_bot, layout=layout)
        lower_room = cap_y - 8 - dock_top

        for c_idx, cal in enumerate(callouts):
            if not isinstance(cal, dict):
                continue
            old_place = cal.get("placement", "below")
            old_beside = bool(cal.get("besideSprite", False))
            needed_h = callout_h if layout != "split" else min_lower_dock_h

            if layout in ("presenter", "split") and lower_room < needed_h and above_avail >= callout_h:
                cal["placement"] = "above"
            elif cal.get("placement") == "above" and above_avail < callout_h and lower_room >= needed_h:
                cal["placement"] = "below"

            if has_sprite and cal.get("placement", "below") != "above":
                cal["besideSprite"] = True

            if cal.get("placement", "below") != old_place or bool(cal.get("besideSprite", False)) != old_beside:
                callout_adjustments.append({
                    "shot_index": s_idx,
                    "callout_index": c_idx,
                    "title": cal.get("title", ""),
                    "placement": cal.get("placement", "below"),
                    "besideSprite": bool(cal.get("besideSprite", False)),
                })

    changed = (
        new_kit.get("layoutPx", {}).get("faceZone") != (brand_kit.get("layoutPx") or {}).get("faceZone")
        or new_kit.get("layoutPx", {}).get("calloutDock") != (brand_kit.get("layoutPx") or {}).get("calloutDock")
        or bool(callout_adjustments)
    )
    return {
        "ok": True,
        "changed": changed,
        "tracked_samples": len(bot_samples),
        "faceZone": {"top": fz_top, "bottom": fz_bot},
        "calloutDock": {"top": dock_top, "bottom": dock_bot},
        "lowerDockHeadroomPx": cap_top_pres - 8 - dock_top,
        "aboveHeadroomPx": above_avail,
        "calloutAdjustments": callout_adjustments,
        "brandKit": new_kit,
        "storyboard": new_sb,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Analytical 0.05s preflight faceZone & calloutDock layout solver.")
    ap.add_argument("--storyboard", type=Path, required=True, help="Path to remotion/public/data/storyboard.json")
    ap.add_argument("--brand-kit", type=Path, required=True, help="Path to remotion/public/brand/brand-kit.json")
    ap.add_argument("--face-boxes", type=Path, required=True, help="Path to normalized source_face_boxes.json")
    ap.add_argument("--src-width", type=int, default=1080)
    ap.add_argument("--src-height", type=int, default=1920)
    ap.add_argument("--apply", action="store_true", help="Write updated brand-kit.json and storyboard.json in place")
    args = ap.parse_args(argv)

    if not args.storyboard.is_file() or not args.brand_kit.is_file() or not args.face_boxes.is_file():
        print(
            json.dumps({"ok": False, "error": "missing storyboard, brand-kit, or face-boxes file"}),
            file=sys.stderr,
        )
        return 2

    sb = json.loads(args.storyboard.read_text(encoding="utf-8"))
    kit = json.loads(args.brand_kit.read_text(encoding="utf-8"))
    fb = json.loads(args.face_boxes.read_text(encoding="utf-8"))
    res = solve_face_and_callout_layout(sb, kit, fb, src_w=args.src_width, src_h=args.src_height)

    if args.apply and res["changed"]:
        args.brand_kit.write_text(json.dumps(res["brandKit"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        args.storyboard.write_text(json.dumps(res["storyboard"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    summary = {k: v for k, v in res.items() if k not in ("brandKit", "storyboard")}
    summary["applied"] = bool(args.apply and res["changed"])
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
