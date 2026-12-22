#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""alpha_cleanup.py ALPHA.mkv OUT.mkv [--face-boxes FILE.json] [--mode fog|fog_hair (fog_hair is REJECTED: 6x edge flicker)] [--r0 3] [--r1 8] [--hair-r 14]

Fog clean-up for a presenter matte whose hair and room are both dark (2026-12-12 diagnosis: ViTMatte leaves terraced, flickering partial
alpha in the room next to the head, visible on a LIGHT background; dark hair is classed as background).
  fog:      the solid core is a 5-frame majority of (alpha >= 0.6) (temporally stable). Alpha is multiplied by a ramp of the distance to the core:
            1 inside r0 px, 0 beyond r1 px (px at 540 px frame width, scaled with the frame). Kills fog and flickering islands, keeps the soft edge.
  fog_hair: additionally fills a head/hair prior: an ellipse from the per-frame YuNet face box (wider and higher than the face), limited to
            hair_r px around the stable core, so dark hair next to the head is kept instead of lost. --face-boxes is the interior-box JSON that
            matte_flicker.py uses (list of [x,y,w,h] fractions, one per frame; interior = central 60 % width, 30-90 % height of the YuNet box).
Streaming: one 5-frame window in memory. Lossless FFV1 gray out. Run AFTER the temporal smoothing (it uses no source video)."""
from __future__ import annotations

import argparse
import collections
import json
import os
import shutil
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../matte-temporal-smoothing/scripts"))


def face_ellipse(box, w, h, scale):
    """Head/hair prior from an interior face box (fractions): returns a filled bool mask."""
    import cv2
    fx, fy, fw, fh = box
    bw, bh = fw * w / 0.6, fh * h / 0.6
    x, y = fx * w - 0.2 * bw, fy * h - 0.3 * bh
    m = np.zeros((h, w), np.uint8)
    cv2.ellipse(m, (int(x + bw / 2), int(y + bh / 2 - 0.12 * bh)), (int(0.8 * bw), int(0.85 * bh)), 0, 0, 360, 1, -1)
    return m.astype(bool)


def fill_glasses_roi(out, box, w, h, sc, glasses_close_px=5.5, thr=0.45, thr_rim=0.25):
    """Fill enclosed cutout holes inside the expanded YuNet eye/glasses ROI while preserving outer silhouette."""
    import cv2
    from scipy import ndimage
    fx, fy, fw, fh = box
    x0 = max(0, int((fx - 0.35 * fw) * w))
    x1 = min(w, int((fx + 1.35 * fw) * w))
    y0 = max(0, int((fy - 0.25 * fh) * h))
    y1 = min(h, int((fy + 0.75 * fh) * h))
    if x1 <= x0 + 4 or y1 <= y0 + 4:
        return out
    top_h = min(h, y1 + max(16, int(round(24.0 * sc))))
    fg_t = out[:top_h, :] >= thr
    if not fg_t[y0:y1, x0:x1].any():
        return out
    r = max(1, int(round(glasses_close_px * sc)))
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    closed = cv2.morphologyEx(fg_t.astype(np.uint8), cv2.MORPH_CLOSE, k) > 0
    # Secondary lower-threshold directional H+V rim close bounded by head prior for angled outer eyeglass rims
    head_prior = face_ellipse(box, w, h, sc)[:top_h, :]
    roi_mask = np.zeros_like(fg_t, dtype=bool)
    roi_mask[y0:y1, x0:x1] = True
    rim_fg = fg_t | ((out[:top_h, :] >= thr_rim) & head_prior & roi_mask)
    kh = cv2.getStructuringElement(cv2.MORPH_RECT, (2 * r + 3, 3))
    kv = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 2 * r + 3))
    rim_closed = (
        (cv2.morphologyEx(rim_fg.astype(np.uint8), cv2.MORPH_CLOSE, kh) > 0)
        | (cv2.morphologyEx(rim_fg.astype(np.uint8), cv2.MORPH_CLOSE, kv) > 0)
    ) & (head_prior | closed)
    closed_all = closed | rim_closed
    filled = ndimage.binary_fill_holes(closed_all)
    cand = filled & ~fg_t
    pure_interior = (filled & ~closed_all) | (ndimage.binary_fill_holes(fg_t) & ~fg_t)
    if cand.any() and pure_interior.any():
        lab, _ = ndimage.label(cand)
        keep_labels = np.unique(lab[pure_interior])
        keep_labels = keep_labels[keep_labels > 0]
        if keep_labels.size:
            holes_t = np.isin(lab, keep_labels)
            out[y0:y1, x0:x1] = np.maximum(out[y0:y1, x0:x1], holes_t[y0:y1, x0:x1].astype(np.float32))
    return out


def cleanup_stream(frames, boxes=None, mode="fog_hair", r0=3.0, r1=8.0, hair_r=14.0, half=2, thr=0.6,
                   fill_face_holes=False, glasses_close_px=5.5):
    import cv2
    win = collections.deque(maxlen=2 * half + 1); pend = collections.deque(); n = 0; emitted = 0
    state = {}

    def emit():
        nonlocal emitted
        a = pend.popleft()
        h, w = a.shape; sc = w / 540.0
        if mode == "holes":
            out = a.copy()
        else:
            core = np.mean(np.stack(list(win)).astype(np.float32), 0) >= 0.5
            d = cv2.distanceTransform((~core).astype(np.uint8), cv2.DIST_L2, 3)
            out = a * np.clip(1.0 - (d - r0 * sc) / ((r1 - r0) * sc), 0.0, 1.0)
            if mode == "fog_hair" and boxes is not None:
                hair = face_ellipse(boxes[min(emitted, len(boxes) - 1)], w, h, sc) & (d <= hair_r * sc)
                out = np.maximum(out, cv2.GaussianBlur(hair.astype(np.float32), (0, 0), 2.0 * sc))
        if fill_face_holes and boxes is not None:
            out = fill_glasses_roi(out, boxes[min(emitted, len(boxes) - 1)], w, h, sc, glasses_close_px=glasses_close_px)
        emitted += 1
        return np.clip(out * 255.0 + 0.5, 0, 255).astype(np.uint8)

    for f in frames:
        a = f.astype(np.float32) / 255.0
        win.append(a >= thr); pend.append(a); n += 1
        if n > half:
            yield emit()
    first = True
    while pend:
        if not first and len(win) > half + 1:
            win.popleft()
        first = False
        yield emit()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("alpha"); ap.add_argument("out")
    ap.add_argument("--face-boxes"); ap.add_argument("--mode", choices=["fog", "fog_hair", "holes"], default="fog")
    ap.add_argument("--r0", type=float, default=3.0); ap.add_argument("--r1", type=float, default=8.0); ap.add_argument("--hair-r", type=float, default=14.0)
    ap.add_argument("--fill-face-holes", action="store_true", help="Fill enclosed cutouts (eyeglasses/eyes) inside the tracked face ROI")
    ap.add_argument("--glasses-close-px", type=float, default=5.5, help="Morphological close radius at 540w inside eye/glasses ROI")
    ap.add_argument("--fps", default="30")
    a = ap.parse_args(argv)
    from _vio import _hwaccel_args_for, probe_wh
    import subprocess
    w, h = probe_wh(a.alpha)
    boxes = None
    if a.face_boxes:
        with open(a.face_boxes, encoding="utf-8") as fh:
            boxes = [tuple(b) for b in json.load(fh)]
    elif a.mode == "fog_hair" or a.fill_face_holes:
        a.mode = "fog"; print("alpha_cleanup: no --face-boxes, falling back to mode fog without face-box hole fill")
    expected = int(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", a.alpha],
                                  capture_output=True, text=True, timeout=180).stdout.strip().split(",")[0] or 0)
    # Budget concurrent reader + writer threads <= 7 with cross-platform nice guard, -nostdin, and -filter_threads.
    _nice = ["nice", "-n", "10"] if shutil.which("nice") else []
    rd = subprocess.Popen(
        [*_nice, "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "1", "-threads", "2",
         "-sws_dither", "none", *_hwaccel_args_for(a.alpha), "-i", a.alpha,
         "-vf", f"scale={w}:{h}:flags=lanczos:sws_dither=none", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        stdout=subprocess.PIPE,
    )
    wr = subprocess.Popen(
        [*_nice, "ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "3",
         "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}", "-r", a.fps, "-i", "-",
         "-c:v", "ffv1", "-level", "3", a.out],
        stdin=subprocess.PIPE,
    )
    def _iter_frames():
        frame_bytes = w * h
        assert rd.stdout is not None
        while True:
            buf = rd.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            yield np.frombuffer(buf, np.uint8).reshape(h, w)
    n = 0
    rd_rc = 0
    try:
        assert wr.stdin is not None
        for o in cleanup_stream(_iter_frames(), boxes, a.mode, a.r0, a.r1, a.hair_r,
                                fill_face_holes=a.fill_face_holes, glasses_close_px=a.glasses_close_px):
            wr.stdin.write(o.tobytes()); n += 1
        wr.stdin.close()
    except BrokenPipeError:   # the encoder died (bad output path, no codec): report it below with its exit code
        pass
    finally:
        if rd.stdout is not None:
            rd.stdout.close()
        rd_rc = rd.wait()
    rc = wr.wait()
    if rd_rc != 0 or rc != 0 or n != expected or n == 0:
        print(f"alpha_cleanup: FAILED: ffmpeg reader exit {rd_rc}, writer exit {rc}, wrote {n} of {expected} frames to {a.out}", file=sys.stderr)
        return 2
    print(f"alpha_cleanup: {n} frames -> {a.out} (mode={a.mode}, r0={a.r0}, r1={a.r1}, hair_r={a.hair_r}, fill_face_holes={a.fill_face_holes})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
