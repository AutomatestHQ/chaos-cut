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
    stage_x0: int = 72,
    stage_x1: int = 1008,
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify 1080x1920 symmetric (540, 960) screen-center phase bounding boxes.")
    ap.add_argument("--qa-json", type=Path, required=True, help="Path to episode QA JSON containing screen_center_alignment.phases")
    args = ap.parse_args(argv)
    data = json.loads(args.qa_json.read_text(encoding="utf-8"))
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
    if "--detach" in sys.argv:
        REPORT_OUT.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_OUT, "w", encoding="utf-8") as lf:
            proc = subprocess.Popen(
                ["/usr/bin/python3", str(Path(__file__).resolve())],
                stdout=lf,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
        print(f"DETACHED_PR_V4_OK pid={proc.pid} log={LOG_OUT}")
        return 0
    try:
        return main()
    except Exception as exc:
        err_rep = {"status": "ERROR", "error": repr(exc), "failed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        if REPORT_OUT.exists():
            try:
                prev = json.loads(REPORT_OUT.read_text(encoding="utf-8"))
                prev.update(err_rep)
                err_rep = prev
            except Exception:
                pass
        REPORT_OUT.write_text(json.dumps(err_rep, indent=2), encoding="utf-8")
        subprocess.run(["rclone", "copyto", str(REPORT_OUT), "gdrive:chaos-control/results/chaoscut_center_pr_report_v4.json"], check=False, timeout=60)
        raise


if __name__ == "__main__":
    raise SystemExit(entrypoint())
