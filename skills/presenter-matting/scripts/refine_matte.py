#!/usr/bin/env python3
"""Soften matte edge shimmer cheaply on CPU from a SAVED matte (no re-run of segmentation), then composite over the studio background.
Inputs: the RGB source (e.g. aroll_up.mp4, same size/fps as the matte), the alpha matte as a gray video (any matting engine; CRF <= 12), background PNG. ~1.5 min CPU per 40 s of 1080x1920.
Alpha chain per frame: temporal EMA (s = 0.6*a + 0.4*s_prev, but take the new alpha where it changed by > 0.35 so fast hands do not ghost)
-> 1 px erode (3x3 min) -> Gaussian feather (5x5, sigma 1.2). Streams ffmpeg rawvideo in/out (no frame dump).
Usage: refine_matte.py SRC MATTE BG OUT [--still-frame N --still-out PNG]"""
import argparse, shutil, subprocess, numpy as np, cv2
ap = argparse.ArgumentParser(); ap.add_argument("src"); ap.add_argument("matte"); ap.add_argument("bg"); ap.add_argument("out")
ap.add_argument("--ema", type=float, default=0.4); ap.add_argument("--jump", type=float, default=0.35)
ap.add_argument("--size", default="1080x1920"); ap.add_argument("--fps", default="30"); ap.add_argument("--still-frame", type=int, default=-1); ap.add_argument("--still-out", default=""); ap.add_argument("--crf", type=int, default=16)
a = ap.parse_args(); W, H = map(int, a.size.split("x"))
_nice = ["nice", "-n", "10"] if shutil.which("nice") else []
def rd(p, fmt, ch):
    return subprocess.Popen([*_nice, "ffmpeg", "-nostdin", "-v", "error", "-threads", "1", "-i", p, "-f", "rawvideo", "-pix_fmt", fmt, "-"], stdout=subprocess.PIPE), W * H * ch
ps, ns = rd(a.src, "rgb24", 3); pm, nm = rd(a.matte, "gray", 1)
bg = cv2.cvtColor(cv2.resize(cv2.imread(a.bg), (W, H)), cv2.COLOR_BGR2RGB).astype(np.float32)
enc = subprocess.Popen([*_nice, "ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", a.fps, "-i", "-",
                        "-threads", "4", "-c:v", "libx264", "-crf", str(a.crf), "-preset", "medium", "-pix_fmt", "yuv420p", a.out], stdin=subprocess.PIPE)
k = np.ones((3, 3), np.uint8); prev = None; n = 0
while True:
    b1 = ps.stdout.read(ns); b2 = pm.stdout.read(nm)
    if len(b1) < ns or len(b2) < nm: break
    fg = np.frombuffer(b1, np.uint8).reshape(H, W, 3).astype(np.float32)
    al = np.frombuffer(b2, np.uint8).reshape(H, W).astype(np.float32) / 255.0
    if prev is not None:
        sm = (1 - a.ema) * al + a.ema * prev
        al = np.where(np.abs(al - prev) > a.jump, al, sm)
    prev = al
    al2 = cv2.GaussianBlur(cv2.erode(al, k), (5, 5), 1.2)[..., None]
    out = (fg * al2 + bg * (1 - al2)).clip(0, 255).astype(np.uint8)
    enc.stdin.write(out.tobytes())
    if n == a.still_frame and a.still_out: cv2.imwrite(a.still_out, cv2.cvtColor(out, cv2.COLOR_RGB2BGR))
    n += 1
enc.stdin.close(); enc.wait(); print("frames", n)
