#!/usr/bin/env python3
"""Does the SOURCE already clip the presenter's head? Sample the alpha matte (gray video, from any matting engine) and count person pixels on row 0 and the top-most person row.
If row 0 holds person pixels in the samples, >=12 % headroom is impossible without inventing hair: anchor the video at the top (objectPosition 50% 0%),
zoom from the top edge (transformOrigin 50% 0%) and never crop more than the camera did. Do NOT shrink the person to fake headroom (it exposes the flat clipped edge).
Usage: matte_headroom.py MATTE.mp4 [--every 2.0] [--thr 128]      Prints per-sample: t, row0 person px, top row, head width at row 0."""
import argparse
import cv2, numpy as np
ap = argparse.ArgumentParser(); ap.add_argument("matte"); ap.add_argument("--every", type=float, default=2.0); ap.add_argument("--thr", type=int, default=128)
a = ap.parse_args(); cap = cv2.VideoCapture(a.matte); fps = cap.get(cv2.CAP_PROP_FPS) or 30; n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)); clipped = 0; tot = 0
for i in range(0, n, max(1, int(a.every * fps))):
    cap.set(cv2.CAP_PROP_POS_FRAMES, i); ok, im = cap.read()
    if not ok: break
    m = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) > a.thr; r0 = int(m[0].sum()); rows = np.where(m.any(1))[0]; top = int(rows[0]) if len(rows) else -1
    clipped += r0 > 0; tot += 1; print(f"t={i/fps:5.1f}s row0_person_px={r0:4d} top_row={top}")
print(f"{clipped}/{tot} samples clip the head at the top edge ->", "source already clipped: anchor top, never crop more" if clipped else "headroom exists: still anchor top, check >=12 % if the brief asks")
