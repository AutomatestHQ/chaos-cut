#!/usr/bin/env python3
"""alpha_shimmer.py ALPHA_VIDEO SOURCE_VIDEO [--max-frames 240]: static-edge alpha shimmer (8-bit units).

Mean |alpha_t - alpha_t-1| on edge-band pixels (0.02 < alpha < 0.98, dilated 3) where the source is static
(box-9 mean |dY| < 6): any alpha change there is shimmer, not motion. House max 3.0 (qa_thresholds.alpha_edge_shimmer_max).
Measured REVAMP 2026-12-11: BiRefNet 6.82, ViTMatte 4.20, ViTMatte + gated EMA 0.75 = 2.45. Prints one number."""
import argparse, math, os, sys
import cv2
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../matte-temporal-smoothing/scripts"))
from _vio import probe_wh, read_frames  # noqa: E402


def shimmer_step(a_prev, a_cur, y_prev, y_cur, thr=6.0, box=9):
    band = (a_cur > 0.02) & (a_cur < 0.98)
    band = cv2.dilate(band.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=3).astype(bool)
    static = cv2.blur(np.abs(y_cur - y_prev), (box, box)) < thr
    m = band & static
    return float(np.abs(a_cur - a_prev)[m].mean()) if m.any() else None


def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument("alpha"); ap.add_argument("source"); ap.add_argument("--max-frames", type=int, default=240)
    a = ap.parse_args(argv)
    w, h = probe_wh(a.alpha); vals = []; pa = py = None; n_frames = 0
    for i, (al, y) in enumerate(zip(read_frames(a.alpha, w, h), read_frames(a.source, w, h))):
        if i >= a.max_frames: break
        n_frames += 1
        al = al.astype(np.float32) / 255.0; y = y.astype(np.float32)
        if pa is not None:
            v = shimmer_step(pa, al, py, y)
            if v is not None: vals.append(v)
        pa, py = al, y
    if not vals:
        if n_frames == 0:
            reason = "no frames decoded from alpha/source"
        elif n_frames == 1:
            reason = "only 1 frame decoded (need at least 2 frames)"
        else:
            reason = f"zero static edge-band samples across {n_frames} frames"
        print(f"FAIL alpha_shimmer: {reason}", file=sys.stderr)
        return 1
    score = round(float(np.mean(vals)) * 255, 3)
    if not math.isfinite(score):
        print(f"FAIL alpha_shimmer: non-finite shimmer score across {len(vals)} sample(s)", file=sys.stderr)
        return 1
    print(score)
    return 0


if __name__ == "__main__":
    sys.exit(main())
