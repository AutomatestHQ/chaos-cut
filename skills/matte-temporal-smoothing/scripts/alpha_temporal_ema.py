#!/usr/bin/env python3
"""alpha_temporal_ema.py ALPHA.mkv SOURCE.mp4 OUT_ALPHA.mkv [--k 0.75] [--thr 6] [--box 9] [--feather 0.6]

Motion-gated temporal EMA for a per-frame matte (BiRefNet -> ViTMatte), then a sub-pixel edge feather.
Where the source luma barely moves (box-averaged |Y_t - Y_t-1| < thr), keep k of the previous alpha; where it moves, take the new alpha.
House values: shared/house-standards.json `matte` (k 0.75, thr 6, box 9, feather 0.6 px).
Measured (REVAMP 2026-12-11): static edge shimmer ViTMatte 4.20 -> 2.45 (BiRefNet alone 6.82); EMA 0.6 gave 2.71, 3-frame median was worse.
Streams one frame at a time; output is lossless FFV1 gray. Do not use on alpha that already has temporal smoothing (double lag on motion)."""
import argparse, os, sys
import cv2
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _vio import probe_wh, read_frames, writer  # noqa: E402


def gated_ema_step(prev_out, alpha, motion, k=0.75, thr=6.0, alpha_delta_gain=0.15, alpha_jump_thr=0.25, edge_band_px=2):
    """Dual-gate temporal EMA (Issue #108 W3 / #106 §2): keeps static luma smoothing inside the 2 px foreground edge band
    while gating outside that band on max(luma_motion, alpha_delta_gain * |dalpha|) < thr and forcing w=0 on jumps >= 0.25."""
    prev_f = np.asarray(prev_out, dtype=np.float32)
    alpha_f = np.asarray(alpha, dtype=np.float32)
    scale = 255.0 if max(float(prev_f.max(initial=0.0)), float(alpha_f.max(initial=0.0))) > 1.5 else 1.0
    adiff_norm = np.abs(alpha_f - prev_f) / scale
    fg = (alpha_f / scale) >= 0.5
    if edge_band_px > 0:
        ker = np.ones((2 * edge_band_px + 1, 2 * edge_band_px + 1), dtype=np.uint8)
        dil = cv2.dilate(fg.astype(np.uint8), ker) > 0
        ero = cv2.erode(fg.astype(np.uint8), ker) > 0
        edge_band = dil & ~ero
    else:
        edge_band = np.zeros_like(fg, dtype=bool)
    eff_motion = np.where(edge_band, motion, np.maximum(motion, float(alpha_delta_gain) * (adiff_norm * 255.0)))
    w = np.where(eff_motion < thr, k, 0.0).astype(np.float32)
    if alpha_jump_thr > 0:
        w = np.where((adiff_norm >= float(alpha_jump_thr)) & ~edge_band, 0.0, w).astype(np.float32)
    return w * prev_f + (1.0 - w) * alpha_f


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("alpha"); ap.add_argument("source"); ap.add_argument("out")
    ap.add_argument("--k", type=float, default=0.75); ap.add_argument("--thr", type=float, default=6.0)
    ap.add_argument("--box", type=int, default=9); ap.add_argument("--feather", type=float, default=0.6)
    ap.add_argument("--fps", default="30")
    a = ap.parse_args(argv)
    w, h = probe_wh(a.alpha)
    wr = writer(a.out, w, h, "gray", a.fps)
    prev_y = prev_out = None; n = 0
    for al, y in zip(read_frames(a.alpha, w, h), read_frames(a.source, w, h)):
        al = al.astype(np.float32); y = y.astype(np.float32)
        if prev_out is None:
            out = al
        else:
            motion = cv2.blur(np.abs(y - prev_y), (a.box, a.box))
            out = gated_ema_step(prev_out, al, motion, a.k, a.thr)
        prev_out, prev_y = out, y
        f = cv2.GaussianBlur(out, (0, 0), a.feather) if a.feather > 0 else out
        wr.stdin.write(np.clip(f + 0.5, 0, 255).astype(np.uint8).tobytes()); n += 1
    wr.stdin.close(); rc = wr.wait()
    print(f"alpha_temporal_ema: {n} frames -> {a.out} (k={a.k}, thr={a.thr}, feather={a.feather}px)")
    return rc


if __name__ == "__main__":
    sys.exit(main())
