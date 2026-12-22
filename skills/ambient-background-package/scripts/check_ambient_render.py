#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Gate for a rendered ambient background video: no static seconds, nothing competing in the character and caption zones, loop seam,
photosensitivity screen (WCAG 2.3.1 / Harding limits), and the real-motion gate: true 60 fps without undeclared held frames, no warped or
stretched stills, no edge smear or resampling blur outside declared depth-of-field blur, subtle motion below the ceiling. Exit 1 on any error.

Usage: check_ambient_render.py VIDEO.mp4 --package PKG [--foreground-mask MASK.png] [--json] [--skip-motion]
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ambient_motion as am  # noqa: E402
import ambient_motion_qa as mq  # noqa: E402
import ambient_qa as qa  # noqa: E402


def decode_full(path: str, w: int, h: int, fps: int = 60) -> np.ndarray:
    cmd = [*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "3", "-threads", "4", "-i", str(path), "-vf", f"fps={fps}", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True, timeout=900).stdout
    size = w * h * 3
    n = len(raw) // size
    return np.frombuffer(raw[: n * size], dtype=np.uint8).reshape(n, h, w, 3)


def probe_size(path: str) -> tuple[int, int]:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True, timeout=30).stdout
    st = json.loads(out)["streams"][0]
    return int(st["width"]), int(st["height"])


def blur_active(m: dict, n_frames: int, fps: int) -> np.ndarray:
    """Bool per rendered frame: True where a declared depth-of-field blur (including its ramps) is active. The loop repeats."""
    loop = am.blur_curve(m, am.loop_frames(m))
    loop = np.asarray(loop) > 0.01
    return loop[np.arange(n_frames) % len(loop)]


def timeline_moves(tl: dict, n_frames: int) -> np.ndarray:
    """Bool per transition i -> i+1 of the rendered clip: True where the declared timeline changes something visible."""
    n = tl["n"]
    ch = np.zeros(n, dtype=bool)

    def mark(a, vis=None):
        a = np.asarray(a, dtype=float)
        d = (np.abs(np.roll(a, -1, axis=0) - a) > 1e-6).reshape(n, -1).any(axis=1)
        if vis is not None:
            d &= vis
        ch.__ior__(d)

    for v in tl["slot_offset"].values():
        mark(v)
    for s in tl["sprites"]:
        op = np.asarray(s["op"], dtype=float)
        vis = (op > 0.01) | (np.roll(op, -1) > 0.01)  # a change of an invisible sprite is not visible motion
        for k in ("x", "y", "op", "cell", "rot", "sx", "sy"):
            mark(s[k], vis)
    mark(tl.get("blur", [0] * n))
    idx = np.arange(n_frames - 1) % n
    return ch[idx]


def motion_gate(video: str, pkg: Path, m: dict, foreground_mask: str | None = None) -> tuple[dict, list]:
    fps = m["canvas"]["fps"]
    W, H = m["canvas"]["delivery_width"], m["canvas"]["delivery_height"]
    res: list = []
    rep: dict = {}
    fi, r = mq.fps_check(video)
    rep["fps"] = fi
    res += r
    vw, vh = probe_size(video)
    if (vw, vh) != (W, H):
        res.append(("error", f"render is {vw}x{vh}, the package delivery size is {W}x{H}: a resized render is upscaled or downscaled"))
    frames = decode_full(video, vw, vh, fps)
    tl = am.build_timeline(m)
    step = int(tl.get("step", 1) or 1)
    moves = timeline_moves(tl, len(frames)) if step > 1 else None
    di, r = mq.duplicate_check(frames, declared_step=step, declared_every_frame=moves)
    rep["duplicates"] = di
    res += r
    ex = blur_active(m, len(frames), fps)
    wi, r = mq.warp_check(frames, exclude=ex if ex.any() else None, stepped=step > 1 or am.style_of(m) == "retro-pixel")
    rep["warp"] = wi
    res += r
    src = mq.source_acutance_of_plates(pkg, m)
    ei, r = mq.edge_check(frames, src, exclude=ex if ex.any() else None)
    rep["edges"] = ei
    res += r
    fm = None
    if foreground_mask:
        from PIL import Image
        im = Image.open(foreground_mask).convert("L").resize((vw, vh), Image.NEAREST)
        fm = np.asarray(im) >= 128
    si, r = mq.subtle_check(frames, fm, fps)
    rep["subtle"] = si
    res += r
    rep["declared_blur_frames"] = int(ex.sum())
    return rep, res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("video")
    ap.add_argument("--package", required=True)
    ap.add_argument("--foreground-mask", help="mask of the presenter or foreground (white = foreground) for the background-to-foreground motion ratio")
    ap.add_argument("--skip-motion", action="store_true", help="only the older energy, seam, zone and flash checks")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    m = am.load_manifest(a.package)
    grid = tuple(qa.hs("ambient.energy_grid_px"))
    frames = qa.decode_video(a.video, grid, m["canvas"]["fps"])
    rep = qa.analyze(frames, m, m["canvas"]["fps"])
    results = list(rep["results"])
    if not a.skip_motion:
        mrep, mres = motion_gate(a.video, Path(a.package), m, a.foreground_mask)
        rep["motion_gate"] = mrep
        results += mres
    ok = rep["ok"] and not any(lv == "error" for lv, _ in results)
    rep["results"] = results
    rep["ok"] = ok
    if a.json:
        print(json.dumps(rep, indent=1))
    else:
        print(f"frames {len(frames)}  energy mean {rep['energy_mean']}  seam {rep['seam_ratio']}  zones {rep['zone_ratio']}  flash {rep['flash']}")
        if "motion_gate" in rep:
            print("motion gate", json.dumps(rep["motion_gate"]))
        for lv, msg in results:
            print(f"{lv.upper()}: {msg}")
        print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
