#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Stream a matte and flag frame-edge solid-share dropouts against a +/-12 frame window."""
from __future__ import annotations

import argparse
import json
import sys
from collections import deque
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "shared" / "scripts"))
from frame_stream import iter_bgr_frames  # noqa: E402

WINDOW = 12
REGIONS = ("bottom_left", "bottom_right", "top_left", "top_right")


def _region_share(alpha: np.ndarray, name: str) -> float:
    h, w = alpha.shape
    hh, hw = max(1, h // 4), max(1, w // 4)
    if name == "bottom_left":
        sl = alpha[h - hh :, :hw]
    elif name == "bottom_right":
        sl = alpha[h - hh :, w - hw :]
    elif name == "top_left":
        sl = alpha[:hh, :hw]
    else:
        sl = alpha[:hh, w - hw :]
    return float((sl >= 0.5).mean())


def scan_alpha_frames(frames, *, drop: float = 0.35) -> dict:
    buf: deque[tuple[int, dict[str, float]]] = deque()
    flags: list[dict] = []
    history: list[dict[str, float]] = []
    for idx, frame in enumerate(frames):
        alpha = frame[..., 0].astype(np.float32) / 255.0 if frame.ndim == 3 else frame.astype(np.float32) / 255.0
        shares = {name: _region_share(alpha, name) for name in REGIONS}
        history.append(shares)
        buf.append((idx, shares))
        if len(buf) > 2 * WINDOW + 1:
            buf.popleft()
        if idx < WINDOW:
            continue
        center_i = idx - WINDOW
        center = history[center_i]
        neigh = history[max(0, center_i - WINDOW) : center_i] + history[center_i + 1 : center_i + 1 + WINDOW]
        if not neigh:
            continue
        for name in REGIONS:
            base = float(np.median([row[name] for row in neigh]))
            if base <= 0.02:
                continue
            if center[name] < base * (1.0 - drop):
                flags.append({
                    "frame": center_i,
                    "region": name,
                    "share": round(center[name], 4),
                    "neighbor_median": round(base, 4),
                })
    # Flush the tail with the same rule.
    n = len(history)
    for center_i in range(max(0, n - WINDOW), n):
        center = history[center_i]
        neigh = history[max(0, center_i - WINDOW) : center_i] + history[center_i + 1 : min(n, center_i + 1 + WINDOW)]
        if not neigh:
            continue
        for name in REGIONS:
            base = float(np.median([row[name] for row in neigh]))
            if base <= 0.02:
                continue
            if center[name] < base * (1.0 - drop) and not any(f["frame"] == center_i and f["region"] == name for f in flags):
                flags.append({
                    "frame": center_i,
                    "region": name,
                    "share": round(center[name], 4),
                    "neighbor_median": round(base, 4),
                })
    edge = [f for f in flags if f["region"] in REGIONS]
    return {"frames": n, "flags": flags, "edge_cluster": bool(edge), "window": WINDOW}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("alpha")
    ap.add_argument("--json", type=Path)
    ap.add_argument("--max-frames", type=int, default=None)
    args = ap.parse_args(argv)
    report = scan_alpha_frames(iter_bgr_frames(args.alpha, max_frames=args.max_frames))
    text = json.dumps(report, indent=2)
    if args.json:
        args.json.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 1 if report["edge_cluster"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
