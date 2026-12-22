#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Frame-level proof of a title opener render (shift-left stage 'render', cheap: run it on the 3-second opener render alone, not the
whole Short). Needs ffmpeg and numpy. The opener must sit on a flat plate (the colour of the frame corners) so the ink is findable.

  python3 opener_frames_check.py OPENER.mp4 [--zones top,bottom,right,left] [--report out.json]

Checks, all on every frame:
  SAFE_ZONE   the ink bounding box stays inside the safe box (house safe_zones_1080x1920), including the blur halo
  PLATE_FLASH the plate colour never changes (no flash frame)
  ENTRANCE    ink energy never drops by more than the dip limit between two frames from the first ink frame to the settle frame (a dip is flicker or a pop-out)
  HOLD        between settle and exit start no frame differs from the previous one by more than a spike limit; a hold is allowed to
              breathe, not to jump
  HOLD_ALIVE  the hold is not a dead freeze longer than the limit (house rule: always in motion)
Exit 0 pass, 1 fail, 2 usage. The limits below are PROVISIONAL (not house keys yet): they come from the example render and are
printed with the report so a later A/B can pin them.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

W, H = 1080, 1920
ENTRANCE_DIP = 0.03        # allowed fraction of ink-area loss frame to frame during the entrance (provisional)
HOLD_SPIKE = 6.0           # a hold frame diff above SPIKE x the median hold diff (plus floor) is a jump (provisional)
HOLD_DIFF_FLOOR = 0.02     # luma units, 0..255
DEAD_HOLD_FRAMES = 15      # identical frames in a row = dead hold (cinetic and the house motion rule use the same number)
INK_THRESHOLD = 40         # max channel distance from the plate that counts as ink


def house_zones() -> dict:
    for p in Path(__file__).resolve().parents:
        f = p / "shared" / "house-standards.json"
        if f.is_file():
            return json.loads(f.read_text(encoding="utf-8"))["safe_zones_1080x1920"]
    raise SystemExit("house-standards.json not found; pass --zones top,bottom,right,left")


def read_frames(video: str):
    cmd = [*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-threads", "7", "-i", video, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    n = W * H * 3
    while True:
        buf = p.stdout.read(n)
        if len(buf) < n:
            break
        yield np.frombuffer(buf, np.uint8).reshape(H, W, 3)
    p.wait()


def series(frames) -> dict:
    """Streaming per-frame stats: ink bbox and area (pixels over the threshold), ink ENERGY (sum of distance from the plate, so
    opacity and blur change it the way the eye sees it), plate colour, luma diff to the previous frame."""
    out = {"bbox": [], "area": [], "energy": [], "plate": [], "diff": []}
    prev = None
    for fr in frames:
        plate = np.median(np.stack([fr[2, 2], fr[2, -3], fr[-3, 2], fr[-3, -3]]), axis=0)
        dist = np.abs(fr.astype(np.int16) - plate.astype(np.int16)).max(axis=2)
        mask = dist > INK_THRESHOLD
        ys, xs = np.nonzero(mask)
        out["area"].append(int(mask.sum()))
        out["energy"].append(float(dist.sum()) / 255.0)
        out["bbox"].append([int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())] if len(xs) else None)
        out["plate"].append([int(v) for v in plate])
        luma = fr.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)
        out["diff"].append(float(np.abs(luma - prev).mean()) if prev is not None else 0.0)
        prev = luma
    return out


def evaluate(s: dict, zones: dict, w: int = W, h: int = H) -> dict:
    findings: list[dict] = []
    en = np.array(s["energy"], float)
    n = len(en)
    if n < 8 or en.max() == 0:
        return {"ok": False, "findings": [{"check": "INK", "message": "no ink found (wrong plate, empty render or under 8 frames)"}]}
    left, top, right, bottom = zones["left"], zones["top"], w - zones["right"], h - zones["bottom"]
    for i, b in enumerate(s["bbox"]):
        if b and (b[0] < left or b[1] < top or b[2] > right or b[3] > bottom):
            findings.append({"check": "SAFE_ZONE", "frame": i, "bbox": b, "box": [left, top, right, bottom]})
            break
    if len({tuple(p) for p in s["plate"]}) > 1:
        findings.append({"check": "PLATE_FLASH", "message": "the plate colour changes between frames"})
    # phases from the ink energy: reference = median of the central 40 percent (the hold)
    ref = float(np.median(en[int(n * 0.3): int(n * 0.7) + 1]))
    first = int(np.argmax(en > 0.02 * ref))
    low = np.nonzero(en[: n // 2] < 0.97 * ref)[0]
    settle = int(low[-1]) + 1 if len(low) else first
    late = np.nonzero(en[n // 2:] < 0.97 * ref)[0]
    exit_start = int(n // 2 + late[0]) - 1 if len(late) else n - 1
    for i in range(first + 1, settle + 1):
        if en[i] < en[i - 1] * (1 - ENTRANCE_DIP):
            findings.append({"check": "ENTRANCE", "frame": i, "message": f"ink energy fell {en[i-1]:.0f} -> {en[i]:.0f} during the entrance"})
            break
    hold = np.array(s["diff"][settle + 1: exit_start + 1])
    info = {"frames": n, "first_ink": first, "settle": settle, "exit_start": exit_start, "hold_frames": int(len(hold))}
    if len(hold) < 3:
        findings.append({"check": "HOLD", "message": "no hold between the entrance and the exit (fewer than 3 frames)"})
    else:
        med = float(np.median(hold))
        limit = HOLD_SPIKE * med + HOLD_DIFF_FLOOR
        bad = np.nonzero(hold > limit)[0]
        if len(bad):
            findings.append({"check": "HOLD", "frame": int(settle + 1 + bad[0]), "message": f"diff {hold[bad[0]]:.3f} > {limit:.3f} (median {med:.3f})"})
        run = best = 0
        for d in hold:
            run = run + 1 if d <= 1e-6 else 0
            best = max(best, run)
        if best >= DEAD_HOLD_FRAMES:
            findings.append({"check": "HOLD_ALIVE", "message": f"{best} identical frames in a row: the hold freezes (add or strengthen the slow idle)"})
        info["hold_median_diff"] = med
        info["longest_identical_run"] = best
    return {"ok": not findings, "findings": findings, "info": info,
            "limits_provisional": {"entrance_dip": ENTRANCE_DIP, "hold_spike": HOLD_SPIKE, "hold_floor": HOLD_DIFF_FLOOR, "dead_hold_frames": DEAD_HOLD_FRAMES, "ink_threshold": INK_THRESHOLD}}


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 2
    zones = house_zones()
    if "--zones" in argv:
        t, b, r, l = (int(x) for x in argv[argv.index("--zones") + 1].split(","))
        zones = {"top": t, "bottom": b, "right": r, "left": l}
        args = [a for a in args if a != argv[argv.index("--zones") + 1]]
    rep_path = argv[argv.index("--report") + 1] if "--report" in argv else None
    if rep_path:
        args = [a for a in args if a != rep_path]
    rep = evaluate(series(read_frames(args[0])), zones)
    text = json.dumps(rep, indent=1)
    if rep_path:
        Path(rep_path).write_text(text, encoding="utf-8")
    print(text)
    print("opener_frames_check: " + ("PASS" if rep["ok"] else "FAIL"))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
