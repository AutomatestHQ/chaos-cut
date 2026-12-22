#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Detect 2-frame duplicate+jump stutters, freezes, and PTS jitter before splice."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "shared" / "scripts"))
from frame_stream import iter_bgr_frames  # noqa: E402


def packet_pts(path: Path) -> list[float]:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "json", str(path)],
        check=True, capture_output=True, text=True, timeout=60,
    )
    packets = json.loads(proc.stdout).get("packets") or []
    pts = [float(p["pts_time"]) for p in packets if p.get("pts_time") is not None]
    return sorted(pts)


def _luma_small(frame: np.ndarray) -> np.ndarray:
    import cv2

    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    return cv2.resize(gray, (160, 90), interpolation=cv2.INTER_AREA)


def luma_ssim(a: np.ndarray, b: np.ndarray) -> float:
    """Global luma SSIM on downsampled frames. 1.0 means the frames match."""
    x = a.astype(np.float64)
    y = b.astype(np.float64)
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    mu_x = float(x.mean())
    mu_y = float(y.mean())
    var_x = float(x.var())
    var_y = float(y.var())
    cov = float(((x - mu_x) * (y - mu_y)).mean())
    num = (2.0 * mu_x * mu_y + c1) * (2.0 * cov + c2)
    den = (mu_x * mu_x + mu_y * mu_y + c1) * (var_x + var_y + c2)
    return float(num / max(den, 1e-12))


def _near(delta: float) -> bool:
    return delta <= 0.005


def _regular_hold_cadence(deltas: list[float]) -> bool:
    """True when holds repeat on a 12 fps style cadence instead of one dropped frame."""
    if len(deltas) < 6:
        return False
    near = [_near(d) for d in deltas]
    # 12 fps on a 30 fps timeline holds each pose for 2 or 3 frames, so near-zero
    # deltas arrive every second or third step across the clip.
    period2 = sum(near[i] != near[i - 1] for i in range(1, len(near))) / (len(near) - 1)
    period3 = 0
    triples = 0
    for i in range(0, len(near) - 2, 3):
        triples += 1
        if near[i] and near[i + 1] and not near[i + 2]:
            period3 += 1
    return period2 >= 0.8 or (triples > 0 and period3 / triples >= 0.8)


def stutter_indexes(deltas: list[float]) -> list[int]:
    """Flag an isolated duplicate frame followed by a jump. Regular holds stay clean."""
    if len(deltas) < 2 or _regular_hold_cadence(deltas):
        return []
    flags = []
    for i in range(1, len(deltas)):
        prev, cur = deltas[i - 1], deltas[i]
        window = deltas[max(0, i - 8) : i]
        med = float(np.median(window)) if window else 0.0
        dropped = prev <= max(0.005, 0.25 * med)
        if dropped and med > 0.01 and cur > 2.5 * max(med, 0.01):
            flags.append(i)
    return flags


def scan_luma(path: Path) -> tuple[int, list[int]]:
    """Stream downsampled frames and return decoded count plus stutter indexes."""
    prev = None
    deltas: list[float] = []
    n = 0
    for frame in iter_bgr_frames(path):
        small = _luma_small(frame)
        n += 1
        if prev is not None:
            deltas.append(1.0 - luma_ssim(prev, small))
        prev = small
    return n, stutter_indexes(deltas)


def stutter_flags(frames: list[np.ndarray], *, allow_holds: bool = False) -> list[int]:
    if len(frames) < 3 or allow_holds:
        return []
    deltas = [1.0 - luma_ssim(frames[i - 1], frames[i]) for i in range(1, len(frames))]
    return stutter_indexes(deltas)


def pts_flags(pts: list[float], fps: float) -> list[str]:
    fails = []
    expect = 1.0 / fps
    for a, b in zip(pts, pts[1:]):
        delta = b - a
        if delta <= 0:
            fails.append(f"non_monotonic_pts {a}->{b}")
        elif abs(delta - expect) > 0.002:
            fails.append(f"pts_jitter delta={delta:.4f}")
    return fails


def freeze_flags(path: Path, *, fps: float) -> list[str]:
    """Flag holds of at least 2 frames. Intentional sprite holds are filtered by the caller."""
    hold_s = 2.0 / float(fps)
    proc = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "info", "-i", str(path), "-vf", "freezedetect=n=-60dB:d=0.06", "-an", "-f", "null", "-"],
        capture_output=True, text=True, timeout=60,
    )
    text = (proc.stderr or "") + (proc.stdout or "")
    fails = []
    open_start = None
    for line in text.splitlines():
        if "freeze_start:" in line:
            try:
                open_start = float(line.rsplit("freeze_start:", 1)[1].strip().split()[0])
            except (IndexError, ValueError):
                open_start = None
        if "freeze_duration" in line:
            try:
                dur = float(line.rsplit("freeze_duration:", 1)[1].strip().split()[0])
            except (IndexError, ValueError):
                continue
            open_start = None
            if dur + 1e-6 >= hold_s:
                fails.append(f"freeze_duration={dur:.3f}")
    if open_start is not None:
        pts = packet_pts(path)
        end = (pts[-1] + (1.0 / float(fps))) if pts else open_start
        dur = max(0.0, end - open_start)
        if dur + 1e-6 >= hold_s:
            fails.append(f"freeze_duration={dur:.3f}")
    return fails


def audit(path: Path, *, fps: float = 30.0, intentional_hold: bool = False) -> dict:
    pts = packet_pts(path)
    frame_count, stutters = scan_luma(path)
    if intentional_hold:
        stutters = []
    fails = pts_flags(pts, fps)
    if not intentional_hold:
        fails.extend(freeze_flags(path, fps=fps))
    if stutters:
        fails.append("stutter_frames=" + ",".join(str(i) for i in stutters))
    if pts and frame_count and abs(len(pts) - frame_count) > 1:
        fails.append(f"frame_count packets={len(pts)} decoded={frame_count}")
    return {"ok": not fails, "frames": frame_count, "fails": fails, "dirty": bool(fails)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("video", type=Path)
    ap.add_argument("--fps", type=float, default=30.0)
    ap.add_argument("--intentional-hold", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    report = audit(args.video, fps=args.fps, intentional_hold=args.intentional_hold)
    print(json.dumps(report, indent=2) if args.json else ("PASS" if report["ok"] else "FAIL " + "; ".join(report["fails"])))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
