#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""CPU stroke-by-stroke procedural plates. Zero GPU VRAM."""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw


def render_stages(width: int, height: int, strokes: list[tuple[int, int, int, int]], out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    canvas = Image.new("RGB", (width, height), (18, 20, 28))
    draw = ImageDraw.Draw(canvas)
    written = []
    for i, (x0, y0, x1, y1) in enumerate(strokes, start=1):
        draw.line((x0, y0, x1, y1), fill=(230, 220, 190), width=2)
        path = out_dir / f"stage_{i:02d}.png"
        canvas.save(path)
        written.append(path)
    if not strokes:
        path = out_dir / "stage_00.png"
        canvas.save(path)
        written.append(path)
    return written


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--width", type=int, default=320)
    ap.add_argument("--height", type=int, default=180)
    ap.add_argument("--stages", action="store_true")
    args = ap.parse_args(argv)
    strokes = [(20, 20, 80, 40), (80, 40, 140, 30), (40, 90, 200, 120)]
    paths = render_stages(args.width, args.height, strokes if args.stages else strokes[-1:], args.out_dir)
    for path in paths:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
