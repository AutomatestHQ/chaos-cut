#!/usr/bin/env python3
"""skinhue.py VIDEO [...] [--ss 4] [--crop W:H:X:Y] [--vectorscope-iline]: mean Y, Cb, Cr, hue angle and saturation of a skin patch.
House target (shared/house-standards.json picture.skin_hue_target_deg): hue ~118-123 deg (vectorscope skin line), face Y 75-95.
Default crop 200:160:440:430 = cheek/forehead of a centred 1080x1920 presenter; move it to the face. Source: REVAMP research 2026-12-11."""
from __future__ import annotations

import argparse
import math
import re
import shutil
import subprocess
import sys
from typing import Any

import numpy as np

ILINE_TARGET_DEG = 123.0
DEFAULT_ILINE_TOL_DEG = 8.0
DEFAULT_MIN_SAT = 2.0


def circular_hue_delta_deg(angle_deg: float, target_deg: float = ILINE_TARGET_DEG) -> float:
    """Return shortest signed circular deviation (angle_deg - target_deg) in [-180, 180)."""
    return ((angle_deg - target_deg + 180.0) % 360.0) - 180.0


def evaluate_vectorscope_iline(
    cb: float,
    cr: float,
    target_deg: float = ILINE_TARGET_DEG,
    tol_deg: float = DEFAULT_ILINE_TOL_DEG,
    min_sat: float = DEFAULT_MIN_SAT,
) -> dict[str, Any]:
    """Evaluate a CbCr mean vector against the BT.709 skin-tone I-line (123.0 deg)."""
    if not (math.isfinite(cb) and math.isfinite(cr) and math.isfinite(target_deg) and math.isfinite(tol_deg) and math.isfinite(min_sat)):
        raise ValueError("Inputs to evaluate_vectorscope_iline must be finite")
    if tol_deg < 0.0 or min_sat < 0.0:
        raise ValueError("tol_deg and min_sat must be non-negative")
    hue_deg = math.degrees(math.atan2(cr, cb)) % 360.0
    sat = math.hypot(cb, cr)
    delta_deg = circular_hue_delta_deg(hue_deg, target_deg)
    if sat < min_sat:
        return {
            "target_deg": float(target_deg),
            "hue_deg": round(hue_deg, 2),
            "delta_deg": round(delta_deg, 2),
            "tol_deg": float(tol_deg),
            "sat": round(sat, 2),
            "min_sat": float(min_sat),
            "status": "FAIL",
            "ok": False,
            "reason": "low_saturation",
        }
    ok = abs(delta_deg) <= tol_deg
    return {
        "target_deg": float(target_deg),
        "hue_deg": round(hue_deg, 2),
        "delta_deg": round(delta_deg, 2),
        "tol_deg": float(tol_deg),
        "sat": round(sat, 2),
        "min_sat": float(min_sat),
        "status": "PASS" if ok else "FAIL",
        "ok": ok,
        "reason": "ok" if ok else "hue_out_of_tolerance",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("videos", nargs="+")
    ap.add_argument("--ss", default="4")
    ap.add_argument("--crop", default="200:160:440:430")
    ap.add_argument("--vectorscope-iline", action="store_true", help="Gate CbCr hue against the BT.709 123 deg skin-tone I-line")
    ap.add_argument("--iline-target", type=float, default=ILINE_TARGET_DEG)
    ap.add_argument("--iline-tol", type=float, default=DEFAULT_ILINE_TOL_DEG)
    ap.add_argument("--min-sat", type=float, default=DEFAULT_MIN_SAT)
    a = ap.parse_args(argv)
    if not re.fullmatch(r"[0-9]+:[0-9]+:[0-9]+:[0-9]+", a.crop):
        print(f"ERROR invalid --crop {a.crop!r}: expected W:H:X:Y non-negative integers", file=sys.stderr)
        return 2
    cw, ch, cx, cy = map(int, a.crop.split(":"))
    if cw <= 0 or ch <= 0:
        print(f"ERROR invalid --crop {a.crop!r}: width and height must be positive", file=sys.stderr)
        return 2
    crop_expr = f"{cw}:{ch}:{cx}:{cy}"
    expected_bytes = 3 * cw * ch
    failed = False
    for p in a.videos:
        cmd = [
            *(["nice", "-n", "10"] if shutil.which("nice") else []),
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-filter_threads",
            "3",
            "-threads",
            "4",
            "-ss",
            a.ss,
            "-i",
            p,
            "-frames:v",
            "1",
            "-vf",
            f"crop={crop_expr},format=yuv444p",
            "-f",
            "rawvideo",
            "-",
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=180)
        if proc.returncode != 0 or len(proc.stdout) != expected_bytes:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            print(f"{p} ERROR rc={proc.returncode} bytes={len(proc.stdout)}/{expected_bytes} {err}", file=sys.stderr)
            failed = True
            continue
        x = np.frombuffer(proc.stdout, np.uint8).reshape(3, ch, cw).astype(float)
        cb = float(x[1].mean() - 128.0)
        cr = float(x[2].mean() - 128.0)
        hue_deg = math.degrees(math.atan2(cr, cb)) % 360.0
        sat = math.hypot(cb, cr)
        line = f"{p} Y {round(float(x[0].mean()), 1)} Cb {round(cb, 1)} Cr {round(cr, 1)} hue_deg {round(hue_deg, 1)} sat {round(sat, 1)}"
        if a.vectorscope_iline:
            res = evaluate_vectorscope_iline(
                cb,
                cr,
                target_deg=a.iline_target,
                tol_deg=a.iline_tol,
                min_sat=a.min_sat,
            )
            line += f" iline={res['status']} target_deg={res['target_deg']:.1f} delta_deg={res['delta_deg']:+.2f} tol_deg={res['tol_deg']:.1f}"
            if res["reason"] != "ok":
                line += f" reason={res['reason']}"
            if not res["ok"]:
                failed = True
        print(line)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
