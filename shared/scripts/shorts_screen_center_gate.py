#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Symmetric (540, 960) 9:16 Shorts screen-center, mindmap clamp, companion alcove, and narration pick gates.

Distilled from Automatest ChaosEngine Viral Shorts Episodes 1-3 (2026-12-21):
1. Every 1080x1920 vertical Short phase (Cold Open, Full-Frame Body, 50/50 Split B-Roll, Spoken Outro)
   must center symmetrically on (cx = 540.0 px, cy = 960.0 px), never offset left by right-rail [36..920] boxes.
2. Radial/pentagon mindmap nodes must use mirror-symmetric (+dx, dy) / (-dx, dy) coordinates with wide
   bottom-pair separation and horizontal clamping inside [stage_x0 + inner_margin .. stage_x1 - inner_margin]
   so spring overshoot never collides with card walls.
3. Transparent 16-bit pixel companion / pixel companion alcoves must keep 0 px overlap with lower-row cards and captions.
4. Multi-seed narration_render picks.json selection must index strictly by exact chunk ID (F00, F01, ...)
   from asr/round*.json when unflagging or selecting lowest-WER seed takes.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402

_STAGE_X_BOUNDS = house_standards.get("framing.screen_center_1080x1920.stage_x_bounds_px")
_DEFAULT_STAGE_X0 = int(_STAGE_X_BOUNDS[0])
_DEFAULT_STAGE_X1 = int(_STAGE_X_BOUNDS[1])


def verify_symmetric_screen_center(
    bbox: tuple[int, int, int, int] | list[int],
    *,
    screen_w: int = 1080,
    screen_h: int = 1920,
    tol_cx: float = 1.0,
    tol_cy: float = 1.5,
) -> dict[str, Any]:
    """Verify that a phase bounding box (x0, y0, x1, y1) sits dead-center on (screen_w/2, screen_h/2)."""
    x0, y0, x1, y1 = (int(v) for v in bbox)
    target_cx = screen_w * 0.5
    target_cy = screen_h * 0.5
    cx = (x0 + x1) * 0.5
    cy = (y0 + y1) * 0.5
    dx = round(cx - target_cx, 3)
    dy = round(cy - target_cy, 3)
    left_m = x0
    right_m = screen_w - x1
    top_m = y0
    bot_m = screen_h - y1
    ok = (
        x1 > x0
        and y1 > y0
        and x0 >= 0
        and y0 >= 0
        and x1 <= screen_w
        and y1 <= screen_h
        and abs(dx) <= tol_cx
        and abs(dy) <= tol_cy
    )
    return {
        "ok": ok,
        "bbox": [x0, y0, x1, y1],
        "left_margin_px": left_m,
        "right_margin_px": right_m,
        "top_margin_px": top_m,
        "bottom_margin_px": bot_m,
        "center_x_px": round(cx, 2),
        "center_y_px": round(cy, 2),
        "delta_cx_px": dx,
        "delta_cy_px": dy,
    }


def clamp_symmetric_mindmap_nodes(
    nodes: list[dict[str, Any]],
    *,
    center_x: float = 540.0,
    center_y: float = 841.0,
    stage_x0: int = _DEFAULT_STAGE_X0,
    stage_x1: int = _DEFAULT_STAGE_X1,
    inner_margin_px: int = 36,
    min_same_row_sep_px: float = 380.0,
) -> dict[str, Any]:
    """Clamp radial/pentagon mindmap node pills inside stage inner margins and check same-row separation.

    Each node dict expects: {"label": str, "dx": float, "dy": float, "half_w": float, "progress": float (optional, default 1.0)}.
    """
    placed: list[dict[str, Any]] = []
    clamped_count = 0
    for nd in nodes:
        p = float(nd.get("progress", 1.0))
        half_w = float(nd["half_w"])
        raw_nx = center_x + float(nd["dx"]) * p
        lo = stage_x0 + inner_margin_px + half_w
        hi = stage_x1 - inner_margin_px - half_w
        nx = max(lo, min(hi, raw_nx))
        if abs(nx - raw_nx) > 1e-3:
            clamped_count += 1
        ny = center_y + float(nd["dy"]) * p
        placed.append(
            {
                "label": str(nd.get("label", "")),
                "nx": round(nx, 2),
                "ny": round(ny, 2),
                "pill_x0": round(nx - half_w, 2),
                "pill_x1": round(nx + half_w, 2),
                "dy": float(nd["dy"]),
                "progress": p,
            }
        )

    violations: list[str] = []
    for i in range(len(placed)):
        if placed[i]["pill_x0"] < stage_x0 + inner_margin_px - 0.5:
            violations.append(f"left_margin:{placed[i]['label']}")
        if placed[i]["pill_x1"] > stage_x1 - inner_margin_px + 0.5:
            violations.append(f"right_margin:{placed[i]['label']}")
        for j in range(i + 1, len(placed)):
            if placed[i]["progress"] >= 0.95 and placed[j]["progress"] >= 0.95:
                if abs(placed[i]["ny"] - placed[j]["ny"]) <= 24.0:
                    sep = abs(placed[i]["nx"] - placed[j]["nx"])
                    if sep < min_same_row_sep_px:
                        violations.append(
                            f"narrow_pair_sep:{placed[i]['label']}<->{placed[j]['label']}={sep:.1f}px<{min_same_row_sep_px:.1f}px"
                        )
    return {
        "ok": len(violations) == 0,
        "placed": placed,
        "clamped_count": clamped_count,
        "violations": violations,
    }


def boxes_overlap(a: tuple[int, int, int, int] | list[int], b: tuple[int, int, int, int] | list[int]) -> bool:
    return not (a[2] <= b[0] or a[0] >= b[2] or a[3] <= b[1] or a[1] >= b[3])


def verify_companion_alcove_clearance(
    content_boxes: list[tuple[int, int, int, int] | list[int]],
    *,
    alcove_box: tuple[int, int, int, int] = (792, 1159, 984, 1351),
    caption_top_y: int = 1397,
    min_gap_px: int = 16,
) -> dict[str, Any]:
    """Ensure transparent pixel companion alcove never collides with lower-row stage cards or captions."""
    ax0, ay0, ax1, ay1 = alcove_box
    expanded = (ax0 - min_gap_px, ay0 - min_gap_px, ax1 + min_gap_px, ay1 + min_gap_px)
    collisions: list[int] = []
    for idx, cb in enumerate(content_boxes):
        if boxes_overlap(cb, expanded):
            collisions.append(idx)
    caption_clear = ay1 + min_gap_px <= caption_top_y
    return {
        "ok": len(collisions) == 0 and caption_clear,
        "alcove_box": list(alcove_box),
        "colliding_box_indices": collisions,
        "caption_clear": caption_clear,
    }


def select_best_narration_picks(
    picks_dict: dict[str, Any],
    asr_round_dicts: list[dict[str, Any]],
) -> dict[str, Any]:
    """Select lowest-WER multi-seed take per exact chunk ID (F00, F01, ...) and clear stale flags."""
    best_by_chunk: dict[str, tuple[float, str]] = {}
    for rd in asr_round_dicts:
        if not isinstance(rd, dict):
            continue
        for take_file, row in rd.items():
            if not isinstance(row, dict):
                continue
            cid = str(row.get("chunk", "")).strip()
            if not cid:
                continue
            wer = float(row.get("wer", 1.0))
            if cid not in best_by_chunk or wer < best_by_chunk[cid][0]:
                best_by_chunk[cid] = (wer, str(take_file))

    updated = json.loads(json.dumps(picks_dict))
    if isinstance(updated, dict):
        for cid, entry in updated.items():
            if not isinstance(entry, dict):
                continue
            if cid in best_by_chunk:
                best_wer, best_file = best_by_chunk[cid]
                entry["flagged"] = False
                entry["best_wer"] = round(best_wer, 4)
                for fk in ("file", "take"):
                    if fk in entry:
                        entry[fk] = best_file
                if "file" not in entry and "take" not in entry:
                    entry["file"] = best_file
    return updated


def draw_crosshair_preview_overlay(im_rgb: Any, bbox: tuple[int, int, int, int] | list[int]) -> Any:
    """Draw (W/2, H/2) screen-center crosshairs and phase bounding box on a Pillow RGB preview image."""
    from PIL import ImageDraw

    out = im_rgb.copy()
    w, h = out.size
    cx, cy = w // 2, h // 2
    dr = ImageDraw.Draw(out)
    dr.line([(cx, 0), (cx, h)], fill=(255, 184, 0), width=4)
    dr.line([(0, cy), (w, cy)], fill=(255, 184, 0), width=4)
    dr.rectangle([int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3])], outline=(97, 212, 255), width=3)
    return out


def _is_finite_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def verify_rapid_catalog_bounds(spec: dict[str, Any]) -> dict[str, Any]:
    """Fail-closed validation for rapid-catalog center, odd-N symmetry, pill contrast, alcove & HB1..HB6 bans."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import house_standards  # noqa: E402
    import rapid_catalog_layout as rcl  # noqa: E402

    if not isinstance(spec, dict):
        return {"ok": False, "violations": ["invalid_spec_object"]}

    cfg = house_standards.get("shorts_formula.rapid_catalog")
    cw, ch = float(cfg["canvas_w_px"]), float(cfg["canvas_h_px"])
    cx_target = float(cfg["canvas_center_px"][0])
    tol = float(cfg["center_tol_px"])
    max_right = float(cfg["demo_stage_right_edge_max_px"])
    pill_cfg = cfg["notice_pill"]
    expected_alcove = [float(v) for v in cfg["companion_alcove_box_px"]]
    allowed_comp = {str(c).strip().lower() for c in cfg["allowed_companions"]}
    tombstoned_comp = {str(c).strip().lower() for c in cfg["tombstoned_companions"]}
    violations: list[str] = []

    raw_bans = spec.get("hardBanViolations")
    if not isinstance(raw_bans, list) or not all(isinstance(b, str) for b in raw_bans):
        violations.append("invalid_hard_ban_violations_type")
    else:
        violations.extend(raw_bans)

    for field, code in (("redStopwatchChrome", "HB1_NO_RED_STOPWATCH_CHROME"), ("letterboxed16x9", "HB2_NO_LETTERBOXED_16X9")):
        val = spec.get(field)
        if not isinstance(val, bool):
            violations.append(f"missing_or_non_bool:{field}")
        elif val:
            violations.append(code)

    comp = str(spec.get("companionPackage") or "").strip().lower()
    if comp in tombstoned_comp or comp not in allowed_comp:
        violations.append(f"invalid_companion_package:{comp or 'missing'}")

    alcove = spec.get("companionAlcoveBox")
    if not isinstance(alcove, list) or len(alcove) != 4 or not all(_is_finite_num(v) for v in alcove):
        violations.append("invalid_companion_alcove_box")
    elif [float(v) for v in alcove] != expected_alcove:
        violations.append("tampered_companion_alcove_box")

    idx_bounds = spec.get("indexBoundsX")
    idx_cx = None
    if not isinstance(idx_bounds, list) or len(idx_bounds) != 2 or not all(_is_finite_num(v) for v in idx_bounds):
        violations.append("invalid_index_bounds_x")
    else:
        ix0, ix1 = float(idx_bounds[0]), float(idx_bounds[1])
        if not (0.0 <= ix0 < ix1 <= cw):
            violations.append("inverted_or_out_of_bounds_index_x")
        idx_cx = (ix0 + ix1) * 0.5
        if abs(idx_cx - cx_target) > tol:
            violations.append(f"index_centroid_x:{idx_cx:.2f}!={cx_target:.2f}+-{tol}")

    items = spec.get("items")
    if not isinstance(items, list) or not (int(cfg["item_count_min"]) <= len(items) <= int(cfg["item_count_max"])):
        violations.append(f"item_count_out_of_range:{len(items) if isinstance(items, list) else 'invalid'}")
        items = []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            violations.append(f"invalid_item:{i}")
            continue
        if "\u2014" in str(item.get("label") or ""):
            violations.append("HB5_NO_U2014_EM_DASH")
        ic = (item.get("companion") or {}).get("package") if isinstance(item.get("companion"), dict) else None
        if ic is not None:
            icn = str(ic).strip().lower()
            if icn in tombstoned_comp or icn not in allowed_comp:
                violations.append(f"invalid_item_companion:{i}")
    if len(items) % 2 == 1 and items:
        last_box = items[-1].get("box") if isinstance(items[-1], dict) else None
        if not isinstance(last_box, list) or len(last_box) != 4 or not all(_is_finite_num(v) for v in last_box):
            violations.append("missing_or_invalid_odd_n_last_box")
        else:
            lx0, ly0, lx1, ly1 = (float(v) for v in last_box)
            if not (0.0 <= lx0 < lx1 <= cw and 0.0 <= ly0 < ly1 <= ch):
                violations.append("inverted_odd_n_last_box")
            last_cx = (lx0 + lx1) * 0.5
            if abs(last_cx - cx_target) > tol:
                violations.append(f"odd_n_last_row_centroid_x:{last_cx:.2f}!={cx_target:.2f}+-{tol}")

    pill = spec.get("noticePill")
    contrast_disp = None
    if not isinstance(pill, dict):
        violations.append("missing_notice_pill")
    else:
        ptext = str(pill.get("text") or "").strip()
        if not ptext:
            violations.append("empty_notice_pill_text")
        if "\u2014" in ptext:
            violations.append("HB5_NO_U2014_EM_DASH")
        words = len(ptext.split())
        if words > int(pill_cfg["max_words"]):
            violations.append(f"notice_pill_words:{words}>{pill_cfg['max_words']}")
        eff_fps = float(spec.get("fps")) if _is_finite_num(spec.get("fps")) and float(spec.get("fps")) > 0 else float(cfg["fps"])
        min_lead_ms = int(pill_cfg["lead_ms"])
        min_lead_frames = max(1, round(min_lead_ms * eff_fps / 1000.0))
        if not _is_finite_num(pill.get("leadMs")) or float(pill["leadMs"]) < min_lead_ms:
            violations.append(f"notice_pill_lead_ms<{min_lead_ms}")
        if not _is_finite_num(pill.get("leadFrames")) or float(pill["leadFrames"]) < min_lead_frames:
            violations.append(f"notice_pill_lead_frames<{min_lead_frames}")
        fg = pill.get("fgHex")
        bg = pill.get("bgHex")
        if not isinstance(fg, str) or not isinstance(bg, str):
            violations.append("missing_notice_pill_hex")
        else:
            try:
                contrast_raw = rcl.wcag_contrast_ratio_raw(fg, bg)
                contrast_disp = round(contrast_raw, 3)
                if contrast_raw < float(pill_cfg["min_contrast_ratio"]):
                    violations.append(f"notice_pill_contrast:{contrast_disp}<{pill_cfg['min_contrast_ratio']}")
            except ValueError:
                violations.append("invalid_notice_pill_hex")

    stage_box = spec.get("demoStageBox")
    overlap_px = 0.0
    stage_right = None
    if not isinstance(stage_box, list) or len(stage_box) != 4 or not all(_is_finite_num(v) for v in stage_box):
        violations.append("missing_or_invalid_demo_stage_box")
    else:
        sx0, sy0, sx1, sy1 = (float(v) for v in stage_box)
        stage_right = sx1
        if not (0.0 <= sx0 < sx1 <= cw and 0.0 <= sy0 < sy1 <= ch):
            violations.append("inverted_or_out_of_bounds_demo_stage_box")
        if sx1 > max_right:
            violations.append(f"demo_stage_right_edge:{sx1}>{max_right}")
        if rcl.boxes_overlap_strict([sx0, sy0, sx1, sy1], expected_alcove):
            ox = min(sx1, expected_alcove[2]) - max(sx0, expected_alcove[0])
            oy = min(sy1, expected_alcove[3]) - max(sy0, expected_alcove[1])
            overlap_px = round(max(0.0, ox) * max(0.0, oy), 2)
            if overlap_px > 0:
                violations.append(f"companion_alcove_overlap_px:{overlap_px}")

    unique_violations = sorted(set(violations))
    return {
        "ok": len(unique_violations) == 0,
        "index_centroid_x": round(idx_cx, 2) if idx_cx is not None else None,
        "notice_pill_contrast": contrast_disp,
        "demo_stage_right_edge": stage_right,
        "alcove_overlap_px": overlap_px,
        "violations": unique_violations,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify 1080x1920 symmetric (540, 960) screen-center phase bounding boxes.")
    ap.add_argument("--qa-json", type=Path, help="Path to episode QA JSON containing screen_center_alignment.phases")
    ap.add_argument("--check-rapid-catalog", type=Path, help="Path to rapid-catalog layout JSON spec to validate")
    args = ap.parse_args(argv)
    try:
        if args.check_rapid_catalog:
            spec = json.loads(args.check_rapid_catalog.read_text(encoding="utf-8"))
            res = verify_rapid_catalog_bounds(spec)
            print(json.dumps(res, indent=2))
            return 0 if res["ok"] else 1
        if not args.qa_json:
            print(json.dumps({"ok": False, "error": "pass --qa-json or --check-rapid-catalog"}))
            return 2
        data = json.loads(args.qa_json.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}), file=sys.stderr)
        return 2
    phases = ((data.get("screen_center_alignment") or {}).get("phases")) or {}
    if not phases:
        print(json.dumps({"ok": False, "error": "no screen_center_alignment.phases found"}))
        return 2
    results = {}
    all_ok = True
    for name, row in phases.items():
        res = verify_symmetric_screen_center(row["bbox"])
        results[name] = res
        if not res["ok"]:
            all_ok = False
    print(json.dumps({"ok": all_ok, "phases": results}, indent=2))
    return 0 if all_ok else 1


def entrypoint() -> int:
    return main()


if __name__ == "__main__":
    raise SystemExit(entrypoint())
