#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Streaming temporal-median matte repair. Keeps a bounded window, never the whole clip."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "shared" / "scripts"))
from frame_stream import windowed_frames  # noqa: E402


def repair_stream(src: Path, dst: Path, *, window: int = 7, max_frames: int | None = None) -> int:
    import cv2

    if window < 3 or window % 2 == 0:
        raise ValueError("window must be an odd integer >= 3")
    radius = window // 2
    cap = cv2.VideoCapture(str(src))
    if not cap.isOpened():
        raise FileNotFoundError(src)
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    cap.release()
    dst.parent.mkdir(parents=True, exist_ok=True)
    writer = cv2.VideoWriter(str(dst), cv2.VideoWriter_fourcc(*"FFV1"), fps, (w, h), False)
    n = 0
    try:
        for _idx, frames in windowed_frames(src, radius, max_frames=max_frames):
            stack = []
            for fr in frames:
                gray = fr[..., 0] if fr.ndim == 3 else fr
                stack.append(gray)
            med = np.median(np.stack(stack, axis=0), axis=0).astype(np.uint8)
            writer.write(med)
            n += 1
    finally:
        writer.release()
    return n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src", type=Path)
    ap.add_argument("dst", type=Path)
    ap.add_argument("--window", type=int, default=7)
    ap.add_argument("--mem", type=int, default=8000, help="Declared memory budget in MiB")
    args = ap.parse_args(argv)
    if args.mem < 256:
        raise SystemExit("matte_window_repair: --mem must declare at least 256 MiB")
    n = repair_stream(args.src, args.dst, window=args.window)
    print(f"repaired_frames={n} window={args.window} mem_mib={args.mem}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
