#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rapid-Catalog (N-in-40s) 9:16 Short archetype layout & HB1..HB6 validator.

Reads all geometry, timing, contrast, companion policy, and hard-ban limits from
`shared/house-standards.json` (`shorts_formula.rapid_catalog`). Enforces symmetric
2-column progressive beat index, explicit odd-N last-row centering, pre-cue
"Notice the ___" pill (WCAG AAA contrast), demo stage clearing the companion alcove,
hover-in / hover-exit pointer path, 4-corner closing-brackets reticle, and HB1..HB6 bans.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Sequence

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import house_standards  # noqa: E402

SCHEMA_VERSION = "rapid-catalog/v1"
HEX_RE = re.compile(r"^#?([0-9A-Fa-f]{6})$")
EPISODE_NUM_RE = re.compile(
    r"(?:^|\s)#\d{1,3}(?:\b|$)|\b(?:ep(?:isode)?|part|s\d+e)\s*#?\d{1,3}\b|\bE\d{2,}\b",
    re.IGNORECASE,
)


def _spec() -> dict[str, Any]:
    return dict(house_standards.get("shorts_formula.rapid_catalog"))


def _srgb_channel_to_lin(c_8bit: int) -> float:
    s = c_8bit / 255.0
    return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4


def relative_luminance(hex_color: str) -> float:
    m = HEX_RE.fullmatch(str(hex_color).strip())
    if not m:
        raise ValueError(f"Invalid hex color: {hex_color!r}")
    val = m.group(1)
    r, g, b = int(val[0:2], 16), int(val[2:4], 16), int(val[4:6], 16)
    return 0.2126 * _srgb_channel_to_lin(r) + 0.7152 * _srgb_channel_to_lin(g) + 0.0722 * _srgb_channel_to_lin(b)


def wcag_contrast_ratio_raw(fg_hex: str, bg_hex: str) -> float:
    l1 = relative_luminance(fg_hex)
    l2 = relative_luminance(bg_hex)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def wcag_contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    return round(wcag_contrast_ratio_raw(fg_hex, bg_hex), 3)


def boxes_overlap_strict(a: Sequence[float], b: Sequence[float]) -> bool:
    return not (a[2] <= b[0] or a[0] >= b[2] or a[3] <= b[1] or a[1] >= b[3])


def _hover_cursor_path(box: list[int], start_frame: int, end_frame: int, settle_frames: int, offsets: list[int]) -> list[dict[str, float | int]]:
    x0, y0, x1, y1 = box
    tx, ty = round((x0 + x1) * 0.5, 2), round((y0 + y1) * 0.5, 2)
    settle_f = min(end_frame, start_frame + settle_frames)
    exit_f = max(settle_f, end_frame)
    return [
        {"frame": start_frame, "x": float(x0 + offsets[0]), "y": float(y1 + offsets[1]), "state": "hover_in"},
        {"frame": settle_f, "x": tx, "y": ty, "state": "lock_reticle"},
        {"frame": exit_f, "x": float(x1 + offsets[2]), "y": float(y0 + offsets[3]), "state": "hover_exit"},
    ]


def build_rapid_catalog_layout(
    items: Sequence[str],
    *,
    total_duration_s: float | None = None,
    fps: int | None = None,
    index_top_y: int | None = None,
    row_height_px: int | None = None,
    row_gap_px: int | None = None,
    notice_text: str = "Notice the timing lock",
    notice_fg_hex: str | None = None,
    notice_bg_hex: str | None = None,
    companion_package: str | None = None,
    demo_stage_box: Sequence[float] | None = None,
    red_stopwatch_chrome: bool = False,
    letterboxed_16x9: bool = False,
    episode_badge: str = "",
    caption_text: str = "",
    caption_words: int = 0,
    caption_width_px: int = 0,
    stinger_residue_luma: int = 0,
) -> dict[str, Any]:
    """Build and validate a symmetric 2-column rapid-catalog layout spec."""
    cfg = _spec()
    pill_cfg = cfg["notice_pill"]
    allowed_comp = tuple(str(c).strip().lower() for c in cfg["allowed_companions"])
    tombstoned_comp = {str(c).strip().lower() for c in cfg["tombstoned_companions"]}

    eff_fps = int(fps if fps is not None else cfg["fps"])
    eff_dur = float(total_duration_s if total_duration_s is not None else cfg["default_duration_s"])
    eff_top_y = int(index_top_y if index_top_y is not None else cfg["index_top_y_px"])
    eff_row_h = int(row_height_px if row_height_px is not None else cfg["row_height_px"])
    eff_row_gap = int(row_gap_px if row_gap_px is not None else cfg["row_gap_px"])
    comp_norm = str(companion_package if companion_package is not None else allowed_comp[0]).strip().lower()

    n = len(items)
    n_min, n_max = int(cfg["item_count_min"]), int(cfg["item_count_max"])
    if n < n_min or n > n_max:
        raise ValueError(f"rapid-catalog requires {n_min}..{n_max} items, got {n}")
    if not math.isfinite(eff_dur) or eff_dur <= 0 or eff_fps <= 0:
        raise ValueError("total_duration_s and fps must be finite and > 0")
    total_frames = math.floor(eff_dur * eff_fps + 1e-9)
    if total_frames < n:
        raise ValueError(f"total_frames={total_frames} must be >= item count {n}")

    cw, ch = float(cfg["canvas_w_px"]), float(cfg["canvas_h_px"])
    cx_target = float(cfg["canvas_center_px"][0])
    x0, x1 = int(cfg["index_x_range_px"][0]), int(cfg["index_x_range_px"][1])
    gutter = int(cfg["center_gutter_px"])
    col_w = ((x1 - x0) - gutter) / 2.0
    if col_w <= 0:
        raise ValueError("Invalid index_x_range_px / center_gutter_px")

    per_item_frames = total_frames // n
    lead_frames = max(1, round(int(pill_cfg["lead_ms"]) * eff_fps / 1000.0))
    entrance_frames = int(cfg["companion_entrance_frames"])
    settle_frames = int(cfg["cursor_settle_frames"])
    offsets = [int(v) for v in cfg["cursor_offsets_px"]]
    fg = str(notice_fg_hex if notice_fg_hex is not None else pill_cfg["fg_hex"])
    bg = str(notice_bg_hex if notice_bg_hex is not None else pill_cfg["bg_hex"])
    contrast_raw = wcag_contrast_ratio_raw(fg, bg)
    contrast_disp = round(contrast_raw, 3)

    entries: list[dict[str, Any]] = []
    for idx, raw_label in enumerate(items):
        label = str(raw_label).strip()
        row = idx // 2
        is_odd_last = (n % 2 == 1) and (idx == n - 1)
        if is_odd_last:
            bx0 = round(cx_target - col_w * 0.5)
            bx1 = round(cx_target + col_w * 0.5)
        elif idx % 2 == 0:
            bx0 = round(x0)
            bx1 = round(x0 + col_w)
        else:
            bx0 = round(x0 + col_w + gutter)
            bx1 = round(x1)
        by0 = eff_top_y + row * (eff_row_h + eff_row_gap)
        by1 = by0 + eff_row_h
        box = [int(bx0), int(by0), int(bx1), int(by1)]

        start_f = idx * per_item_frames
        end_f = total_frames if idx == n - 1 else (idx + 1) * per_item_frames
        cue_f = max(0, start_f - lead_frames)
        entries.append({
            "index": idx + 1,
            "label": label,
            "row": row,
            "col": "center" if is_odd_last else (idx % 2),
            "centeredOddLast": is_odd_last,
            "box": box,
            "startFrame": start_f,
            "endFrame": end_f,
            "noticeCueFrame": cue_f,
            "activeColorHex": cfg["active_color_hex"],
            "inactiveAlpha": cfg["inactive_alpha"],
            "completionEffect": "self-drawing-check",
            "reticle": {"style": "closing-brackets", "corners": 4, "box": box},
            "cursorPath": _hover_cursor_path(box, start_f, end_f, settle_frames, offsets),
            "companion": {
                "package": comp_norm,
                "action": "stop_guard" if idx == n - 1 else "point",
                "entranceFrames": entrance_frames,
                "triggerFrame": cue_f,
            },
        })

    ds_x0, ds_x1 = int(cfg["demo_stage_x_range_px"][0]), int(cfg["demo_stage_x_range_px"][1])
    ds_y0, ds_y1 = int(cfg["demo_stage_y_range_px"][0]), int(cfg["demo_stage_y_range_px"][1])
    stage_box = [float(v) for v in (demo_stage_box if demo_stage_box is not None else [ds_x0, ds_y0, ds_x1, ds_y1])]
    alcove_box = [int(v) for v in cfg["companion_alcove_box_px"]]

    stage_geom_ok = (
        len(stage_box) == 4
        and all(math.isfinite(v) for v in stage_box)
        and 0.0 <= stage_box[0] < stage_box[2] <= cw
        and 0.0 <= stage_box[1] < stage_box[3] <= ch
        and stage_box[2] <= float(cfg["demo_stage_right_edge_max_px"])
        and not boxes_overlap_strict(stage_box, alcove_box)
    )

    eff_notice = str(notice_text).strip()
    notice_words = len(eff_notice.split())
    all_text = " ".join([eff_notice, episode_badge, caption_text, *(str(i) for i in items)])
    bans: list[str] = []
    if red_stopwatch_chrome:
        bans.append("HB1_NO_RED_STOPWATCH_CHROME")
    if letterboxed_16x9:
        bans.append("HB2_NO_LETTERBOXED_16X9")
    if caption_words > int(cfg["caption_max_words"]) or caption_width_px > int(cfg["caption_max_width_px"]):
        bans.append("HB3_COPLANAR_STATIONARY_CAPTIONS")
    if EPISODE_NUM_RE.search(episode_badge) or comp_norm in tombstoned_comp or comp_norm not in allowed_comp:
        bans.append("HB4_NO_EPISODE_NUMBERING_OR_LEGACY_V0")
    if "\u2014" in all_text:
        bans.append("HB5_NO_U2014_EM_DASH")
    if stinger_residue_luma > int(cfg["stinger_residue_max_luma"]):
        bans.append("HB6_NO_NEW_ROUND_STINGER_RESIDUE")

    ok = (
        len(bans) == 0
        and bool(eff_notice)
        and notice_words <= int(pill_cfg["max_words"])
        and contrast_raw >= float(pill_cfg["min_contrast_ratio"])
        and stage_geom_ok
    )
    return {
        "schema": SCHEMA_VERSION,
        "ok": ok,
        "fps": eff_fps,
        "totalFrames": total_frames,
        "oddNRule": cfg["odd_n_rule"],
        "indexBoundsX": [x0, x1],
        "indexCentroidX": round((x0 + x1) * 0.5, 2),
        "centerGutterPx": gutter,
        "demoStageBox": [int(v) if v.is_integer() else v for v in stage_box],
        "companionAlcoveBox": alcove_box,
        "companionPackage": comp_norm,
        "redStopwatchChrome": bool(red_stopwatch_chrome),
        "letterboxed16x9": bool(letterboxed_16x9),
        "noticePill": {
            "text": eff_notice,
            "wordCount": notice_words,
            "leadMs": int(pill_cfg["lead_ms"]),
            "leadFrames": lead_frames,
            "fgHex": fg,
            "bgHex": bg,
            "contrastRatio": contrast_disp,
        },
        "hardBanViolations": bans,
        "items": entries,
    }


def main(argv: Sequence[str] | None = None) -> int:
    cfg = _spec()
    ap = argparse.ArgumentParser(description="Build symmetric rapid-catalog 9:16 layout spec JSON.")
    ap.add_argument("--items", nargs="+", required=True, help="Catalog beat titles")
    ap.add_argument("--duration-s", type=float, default=float(cfg["default_duration_s"]))
    ap.add_argument("--notice-text", default="Notice the timing lock")
    ap.add_argument("--companion", default=cfg["allowed_companions"][0], choices=cfg["allowed_companions"])
    args = ap.parse_args(argv)
    try:
        spec = build_rapid_catalog_layout(
            args.items,
            total_duration_s=args.duration_s,
            notice_text=args.notice_text,
            companion_package=args.companion,
        )
    except ValueError as exc:
        print(json.dumps({"schema": SCHEMA_VERSION, "ok": False, "error": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(spec, indent=2, ensure_ascii=False))
    return 0 if spec["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
