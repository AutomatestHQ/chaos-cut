#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Does the camera move read as ONE continuous move? Run it on the 5-second probe render of the board before the full render
(shift-left stage 'render'). Frames are downscaled to 270x480 grey; motion = mean absolute difference between neighbouring frames.

  camera_move_check.py FILM.mp4 [--allow-cuts 0] [--report out.json]

Checks:
  DEAD_HOLD  a run of identical-looking frames longer than the limit (the picture stops dead)
  JERK       one frame whose motion jumps against both neighbours (a pop or a step, not a move)
  CUT        a frame whose difference is a scene-cut sized jump (a continuous move has none; --allow-cuts N permits N)
Limits are PROVISIONAL (set from the example render; not house keys yet) and printed with the report.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

DEAD_FRAMES = 15      # identical frames in a row
STILL_EPS = 0.05      # mean abs diff below this is 'identical'
JERK_RATIO = 4.0      # motion[i] > ratio x max(neighbours) and above the floor
JERK_FLOOR = 1.0
CUT_DIFF = 25.0       # mean abs diff of a hard cut


def motion_series(video: str) -> np.ndarray:
    cmd = [*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "3", "-threads", "4", "-i", video, "-vf", "scale=270:480", "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    n, prev, out = 270 * 480, None, []
    while True:
        b = p.stdout.read(n)
        if len(b) < n:
            break
        f = np.frombuffer(b, np.uint8).astype(np.float32)
        if prev is not None:
            out.append(float(np.abs(f - prev).mean()))
        prev = f
    p.wait()
    return np.array(out)


def evaluate(m: np.ndarray, allow_cuts: int = 0) -> dict:
    findings: list[dict] = []
    if len(m) < 3:
        return {"ok": False, "findings": [{"check": "FRAMES", "message": "fewer than 4 frames"}]}
    run = best = at = 0
    for i, d in enumerate(m):
        run = run + 1 if d < STILL_EPS else 0
        if run > best:
            best, at = run, i
    if best >= DEAD_FRAMES:
        findings.append({"check": "DEAD_HOLD", "frame": int(at - best + 1), "message": f"{best} identical frames"})
    cuts = [int(i) for i in np.nonzero(m > CUT_DIFF)[0]]
    if len(cuts) > allow_cuts:
        findings.append({"check": "CUT", "frames": cuts[:5], "message": f"{len(cuts)} cut-sized jumps, {allow_cuts} allowed"})
    for i in range(1, len(m) - 1):
        if i in cuts:
            continue
        nb = max(m[i - 1], m[i + 1])
        if m[i] > JERK_RATIO * max(nb, 1e-6) and m[i] > JERK_FLOOR:
            findings.append({"check": "JERK", "frame": i, "message": f"motion {m[i]:.2f} vs neighbours {nb:.2f}"})
            break
    return {"ok": not findings, "findings": findings, "frames": int(len(m) + 1), "median_motion": float(np.median(m)),
            "limits_provisional": {"dead_frames": DEAD_FRAMES, "still_eps": STILL_EPS, "jerk_ratio": JERK_RATIO, "jerk_floor": JERK_FLOOR, "cut_diff": CUT_DIFF}}


def main(argv: list[str]) -> int:
    opt = lambda k, d=None: argv[argv.index(k) + 1] if k in argv else d
    skip = {opt("--allow-cuts"), opt("--report")}
    args = [a for a in argv if not a.startswith("--") and a not in skip]
    if not args:
        print(__doc__)
        return 2
    rep = evaluate(motion_series(args[0]), int(opt("--allow-cuts", "0")))
    text = json.dumps(rep, indent=1)
    if opt("--report"):
        Path(opt("--report")).write_text(text, encoding="utf-8")
    print(text)
    print("camera_move_check: " + ("PASS" if rep["ok"] else "FAIL"))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
