#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean baked template subcaptions (e.g. 'NEW ROUND') from spoken brand stinger frames using ring-median background fill."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
import numpy as np
from PIL import Image


def erase_subcaption_rect(
    frame_rgb: np.ndarray,
    rect: tuple[int, int, int, int],
    *,
    ring_px: int = 12,
    max_residual_luma: float = 3.0,
) -> tuple[np.ndarray, dict]:
    """Replace rect (x0, y0, x1, y1) with per-channel median of its outer background ring and verify residual luma delta."""
    if frame_rgb.ndim != 3 or frame_rgb.shape[2] < 3:
        raise ValueError("frame_rgb must be an HxWx3 (or HxWx4) uint8 array")
    h, w = frame_rgb.shape[:2]
    x0, y0, x1, y1 = (int(v) for v in rect)
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(w, x1), min(h, y1)
    if x1 <= x0 or y1 <= y0:
        raise ValueError(f"Empty erase rect after clamping: {(x0, y0, x1, y1)}")

    rx0, ry0 = max(0, x0 - ring_px), max(0, y0 - ring_px)
    rx1, ry1 = min(w, x1 + ring_px), min(h, y1 + ring_px)
    ring_mask = np.ones((ry1 - ry0, rx1 - rx0), dtype=bool)
    ring_mask[(y0 - ry0) : (y1 - ry0), (x0 - rx0) : (x1 - rx0)] = False
    ring_pixels = frame_rgb[ry0:ry1, rx0:rx1, :3][ring_mask]
    if len(ring_pixels) == 0:
        raise ValueError("Outer background ring has zero pixels")

    bg_rgb = np.median(ring_pixels, axis=0).round().astype(np.uint8)
    out = frame_rgb.copy()
    out[y0:y1, x0:x1, :3] = bg_rgb

    patch_luma = (0.2126 * out[y0:y1, x0:x1, 0] + 0.7152 * out[y0:y1, x0:x1, 1] + 0.0722 * out[y0:y1, x0:x1, 2])
    bg_luma = float(0.2126 * bg_rgb[0] + 0.7152 * bg_rgb[1] + 0.0722 * bg_rgb[2])
    residual_max = float(np.max(np.abs(patch_luma - bg_luma)))
    report = {
        "ok": residual_max <= max_residual_luma,
        "rect": [x0, y0, x1, y1],
        "bg_rgb": [int(v) for v in bg_rgb],
        "residual_luma_max": round(residual_max, 3),
        "limit": max_residual_luma,
    }
    return out, report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input_image", type=Path)
    ap.add_argument("output_image", type=Path)
    ap.add_argument("--rect", required=True, help="x0,y0,x1,y1 subcaption bounding box")
    ap.add_argument("--max-residual-luma", type=float, default=3.0)
    args = ap.parse_args(argv)

    parts = [int(p.strip()) for p in args.rect.split(",")]
    if len(parts) != 4:
        print("ERROR: --rect must be x0,y0,x1,y1", file=sys.stderr)
        return 2
    arr = np.asarray(Image.open(args.input_image).convert("RGB"))
    cleaned, rep = erase_subcaption_rect(arr, (parts[0], parts[1], parts[2], parts[3]), max_residual_luma=args.max_residual_luma)
    args.output_image.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(cleaned, "RGB").save(args.output_image)
    print(json.dumps(rep))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
