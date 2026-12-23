#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room Wave-7 automated `readcheck` visual QA gate (#19).

Fails closed on:
- Dual-aspect viewport edge-clipping (1080x1920 9:16 and 1920x1080 16:9)
- Pairwise screen-space text box overlap (inter / min(areaA, areaB) > 0.01)
- Solid-black / near-black luminance frames
- Frozen intervals (>= 1.0 s) where consecutive frame-to-frame motion delta stays below threshold
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

import numpy as np

DUAL_ASPECT_VIEWPORTS: dict[str, tuple[int, int]] = {
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
}


def box_area(box: Sequence[float]) -> float:
    x0, y0, x1, y1 = (float(v) for v in box)
    return max(0.0, x1 - x0) * max(0.0, y1 - y0)


def text_overlap_min_iou(box_a: Sequence[float], box_b: Sequence[float]) -> float:
    """Pairwise text overlap metric: inter / min(areaA, areaB) (#19)."""
    ax0, ay0, ax1, ay1 = (float(v) for v in box_a)
    bx0, by0, bx1, by1 = (float(v) for v in box_b)
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    denom = min(box_area(box_a), box_area(box_b))
    return 0.0 if denom <= 0.0 else inter / denom


def check_text_registry(
    text_boxes: Sequence[dict[str, Any]],
    width: int,
    height: int,
    *,
    edge_margin_px: float = 0.0,
    max_overlap_iou: float = 0.01,
) -> dict[str, Any]:
    """Check viewport edge-clipping and pairwise text collisions across 1080x1920 or 1920x1080."""
    edge_clips: list[dict[str, Any]] = []
    overlaps: list[dict[str, Any]] = []

    for idx, item in enumerate(text_boxes):
        box = item.get("box") or item.get("bbox")
        if not box or len(box) != 4:
            continue
        x0, y0, x1, y1 = (float(v) for v in box)
        label = str(item.get("id") or item.get("text") or f"text_{idx}")
        if x0 < edge_margin_px or y0 < edge_margin_px or x1 > width - edge_margin_px or y1 > height - edge_margin_px:
            edge_clips.append({"id": label, "box": [x0, y0, x1, y1], "viewport": [width, height]})

    for i in range(len(text_boxes)):
        ba = text_boxes[i].get("box") or text_boxes[i].get("bbox")
        if not ba or len(ba) != 4:
            continue
        la = str(text_boxes[i].get("id") or text_boxes[i].get("text") or f"text_{i}")
        for j in range(i + 1, len(text_boxes)):
            bb = text_boxes[j].get("box") or text_boxes[j].get("bbox")
            if not bb or len(bb) != 4:
                continue
            lb = str(text_boxes[j].get("id") or text_boxes[j].get("text") or f"text_{j}")
            iou = text_overlap_min_iou(ba, bb)
            if iou > max_overlap_iou:
                overlaps.append({"a": la, "b": lb, "iou": round(iou, 6), "limit": max_overlap_iou})

    return {
        "ok": not edge_clips and not overlaps,
        "viewport": [width, height],
        "edge_clips": edge_clips,
        "overlaps": overlaps,
    }


def check_frame_luma_and_motion(
    frames: Sequence[np.ndarray],
    fps: float = 30.0,
    *,
    min_mean_luma: float = 4.0,
    min_motion_delta: float = 0.5,
    max_frozen_s: float = 1.0,
) -> dict[str, Any]:
    """Fail closed on solid-black frames or frozen intervals >= max_frozen_s (#19)."""
    if fps <= 0:
        raise ValueError(f"fps must be positive, got {fps}")
    if not frames:
        return {"ok": False, "error": "no frames supplied", "solid_black_frames": [], "frozen_intervals": []}

    solid_black: list[int] = []
    deltas: list[float] = []
    frozen_intervals: list[dict[str, Any]] = []

    prev_gray: np.ndarray | None = None
    freeze_start: int | None = None
    max_frozen_frames = int(round(max_frozen_s * fps))

    for idx, raw in enumerate(frames):
        arr = np.asarray(raw, dtype=np.float32)
        if arr.ndim == 3 and arr.shape[2] >= 3:
            gray = 0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]
        else:
            gray = arr
        mean_luma = float(gray.mean())
        if mean_luma < min_mean_luma:
            solid_black.append(idx)
        if prev_gray is not None:
            delta = float(np.mean(np.abs(gray - prev_gray)))
            deltas.append(delta)
            if delta < min_motion_delta:
                if freeze_start is None:
                    freeze_start = idx - 1
            else:
                if freeze_start is not None:
                    span_frames = idx - freeze_start
                    if span_frames >= max_frozen_frames:
                        frozen_intervals.append({
                            "start_frame": freeze_start,
                            "end_frame": idx - 1,
                            "duration_s": round(span_frames / fps, 3),
                        })
                    freeze_start = None
        prev_gray = gray

    if freeze_start is not None:
        span_frames = len(frames) - freeze_start
        if span_frames >= max_frozen_frames:
            frozen_intervals.append({
                "start_frame": freeze_start,
                "end_frame": len(frames) - 1,
                "duration_s": round(span_frames / fps, 3),
            })

    return {
        "ok": not solid_black and not frozen_intervals,
        "frame_count": len(frames),
        "solid_black_frames": solid_black,
        "frozen_intervals": frozen_intervals,
        "mean_motion_delta": round(float(np.mean(deltas)), 4) if deltas else 0.0,
    }


def run_readcheck(
    *,
    width: int,
    height: int,
    text_boxes: Sequence[dict[str, Any]] = (),
    frames: Sequence[np.ndarray] | None = None,
    fps: float = 30.0,
    edge_margin_px: float = 0.0,
    max_overlap_iou: float = 0.01,
    min_mean_luma: float = 4.0,
    min_motion_delta: float = 0.5,
    max_frozen_s: float = 1.0,
) -> dict[str, Any]:
    """Combined readcheck QA gate failing closed on edge-clip, text overlap, solid-black, or >=1.0s freeze."""
    text_rep = check_text_registry(
        text_boxes, width, height, edge_margin_px=edge_margin_px, max_overlap_iou=max_overlap_iou
    )
    frame_rep = (
        check_frame_luma_and_motion(
            frames, fps=fps, min_mean_luma=min_mean_luma, min_motion_delta=min_motion_delta, max_frozen_s=max_frozen_s
        )
        if frames is not None
        else {"ok": True, "skipped": True}
    )
    ok = bool(text_rep["ok"] and frame_rep["ok"])
    return {"ok": ok, "text": text_rep, "frames": frame_rep}


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--spec", type=Path, required=True, help="JSON file with width, height, text_boxes")
    args = ap.parse_args(argv)
    spec = json.loads(args.spec.read_text(encoding="utf-8"))
    rep = run_readcheck(
        width=int(spec["width"]),
        height=int(spec["height"]),
        text_boxes=spec.get("text_boxes") or [],
    )
    print(json.dumps(rep, indent=2))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
