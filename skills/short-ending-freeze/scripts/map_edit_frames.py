#!/usr/bin/env python3
"""Map edited A-roll frames back to SOURCE frames (MAE in a small search window).
fps conform in build_edit.py can add or drop a frame (e.g. 680 vs 679): name a freeze in source frames, then confirm the edit index before cutting the edited file.
Usage: map_edit_frames.py EDIT.mp4 SOURCE.mp4 [--frames 0,100,679] [--search 4]
Prints: edit_frame -> source_frame (delta, mae). A consistent delta (e.g. +1 everywhere) is a conform offset; a jump is a cut or a mismatch — inspect those frames."""
import argparse, sys
import cv2, numpy as np
ap = argparse.ArgumentParser(); ap.add_argument("edit"); ap.add_argument("source")
ap.add_argument("--frames", default="", help="comma-separated edit frame indices (default: 0, mid, last)")
ap.add_argument("--search", type=int, default=4, help="source frames to search on each side of the edit index + running delta")
a = ap.parse_args()
ed, src = cv2.VideoCapture(a.edit), cv2.VideoCapture(a.source)
ne, ns = int(ed.get(cv2.CAP_PROP_FRAME_COUNT)), int(src.get(cv2.CAP_PROP_FRAME_COUNT))
def grab(cap, i, size=None):
    cap.set(cv2.CAP_PROP_POS_FRAMES, i); ok, im = cap.read()
    if not ok: return None
    g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    return cv2.resize(g, size) if size else g
if a.frames:
    idxs = [int(x) for x in a.frames.split(",") if x.strip()]
else:
    idxs = sorted({0, max(0, ne // 2), max(0, ne - 1)})
delta = 0
for i in idxs:
    e = grab(ed, i); 
    if e is None: sys.exit(f"cannot read edit frame {i}")
    h, w = e.shape; size = (w // 4 * 2 or w, h // 4 * 2 or h); e = cv2.resize(e, size)
    lo, hi = max(0, i + delta - a.search), min(ns - 1, i + delta + a.search)
    best = None
    for j in range(lo, hi + 1):
        s = grab(src, j, size)
        if s is None: continue
        mae = float(np.mean(np.abs(e.astype(np.int16) - s.astype(np.int16))))
        if best is None or mae < best[0]: best = (mae, j)
    if best is None: print(f"edit {i}: no source frame in window"); continue
    d = best[1] - i; delta = d
    print(f"edit {i} -> source {best[1]}  (delta {d:+d}, mae {best[0]:.1f})")
