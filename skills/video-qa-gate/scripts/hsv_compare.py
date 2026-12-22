#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Aspect-aware, letterbox-safe HSV 4x4 frame comparator (clean-room).

Scales reference and candidate frames onto a distortion-free analysis grid:
  - 9:16 portrait:  144x256 (WxH)
  - 16:9 landscape: 256x144 (WxH)
using FFmpeg force_original_aspect_ratio=decrease + centered pad + setsar=1,
then reports signed and mean-absolute Saturation and Value deltas per grid cell.
Optionally writes a side-by-side PNG stack via hstack.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np

ANALYSIS_GRIDS: dict[str, tuple[int, int]] = {
    "9:16": (144, 256),
    "16:9": (256, 144),
}


def _nice_prefix() -> list[str]:
    return ["nice", "-n", "10"] if shutil.which("nice") else []


def _parse_ratio(raw: str | None) -> float:
    if not raw or raw in {"0:1", "N/A"}:
        return 1.0
    if ":" in raw:
        num_s, den_s = raw.split(":", 1)
        num, den = float(num_s), float(den_s)
        if num > 0 and den > 0 and math.isfinite(num) and math.isfinite(den):
            return num / den
        return 1.0
    val = float(raw)
    return val if val > 0 and math.isfinite(val) else 1.0


def probe_dimensions(path: str | Path, *, timeout: float = 30.0) -> tuple[int, int]:
    """Return display-aspect-adjusted (width, height) via ffprobe."""
    if not shutil.which("ffprobe"):
        raise RuntimeError("ffprobe not found on PATH")
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"media file not found: {target}")
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,sample_aspect_ratio",
            "-of",
            "json",
            str(target),
        ],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {target}: {proc.stderr.strip()}")
    try:
        payload = json.loads(proc.stdout)
        streams = payload.get("streams") or []
        stream = streams[0]
        width = int(stream["width"])
        height = int(stream["height"])
        sar = _parse_ratio(stream.get("sample_aspect_ratio"))
    except (IndexError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"invalid ffprobe stream metadata for {target}: {exc}") from exc
    if width <= 0 or height <= 0:
        raise RuntimeError(f"non-positive dimensions for {target}: {width}x{height}")
    display_w = max(1, int(round(width * sar)))
    return display_w, height


def resolve_grid(aspect: str = "auto", ref_size: tuple[int, int] | None = None) -> tuple[str, tuple[int, int]]:
    """Resolve canonical aspect label and (width, height) analysis grid."""
    if aspect in ANALYSIS_GRIDS:
        return aspect, ANALYSIS_GRIDS[aspect]
    if aspect != "auto":
        raise ValueError(f"unsupported aspect {aspect!r}; expected 'auto', '9:16', or '16:9'")
    if ref_size is None:
        raise ValueError("ref_size is required when aspect='auto'")
    w, h = ref_size
    if w <= 0 or h <= 0:
        raise ValueError(f"ref_size must be positive, got {ref_size!r}")
    label = "9:16" if h > w else "16:9"
    return label, ANALYSIS_GRIDS[label]


def build_letterbox_vf(width: int, height: int, *, pad_color: str = "black") -> str:
    """Build aspect-preserving letterbox filter chain with SAR locked to 1."""
    if width <= 0 or height <= 0:
        raise ValueError(f"grid dimensions must be positive, got {width}x{height}")
    return (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:{pad_color},"
        "setsar=1"
    )


def _validate_timestamp(timestamp_s: float | None) -> float | None:
    if timestamp_s is None:
        return None
    ts = float(timestamp_s)
    if not math.isfinite(ts) or ts < 0.0:
        raise ValueError(f"timestamp_s must be finite and >= 0, got {timestamp_s!r}")
    return ts


def extract_frame_rgb(
    path: str | Path,
    *,
    grid: tuple[int, int],
    timestamp_s: float | None = None,
    timeout: float = 60.0,
) -> np.ndarray:
    """Decode one letterbox-safe RGB24 frame onto grid (width, height)."""
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg not found on PATH")
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"media file not found: {target}")
    width, height = grid
    vf = f"{build_letterbox_vf(width, height)},format=rgb24"
    ts = _validate_timestamp(timestamp_s)
    cmd = [
        *_nice_prefix(),
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-filter_threads",
        "3",
        "-threads",
        "4",
    ]
    if ts is not None and ts > 0.0:
        cmd.extend(["-ss", f"{ts:.6f}"])
    cmd.extend([
        "-i",
        str(target),
        "-frames:v",
        "1",
        "-vf",
        vf,
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    ])
    proc = subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg frame extract failed for {target}: {err}")
    expected = width * height * 3
    if len(proc.stdout) != expected:
        raise RuntimeError(
            f"unexpected frame byte count for {target}: got {len(proc.stdout)}, expected {expected}"
        )
    return np.frombuffer(proc.stdout, dtype=np.uint8).reshape((height, width, 3)).copy()


def write_side_by_side_png(
    ref_path: str | Path,
    cand_path: str | Path,
    out_path: str | Path,
    *,
    grid: tuple[int, int],
    ref_timestamp_s: float | None = None,
    cand_timestamp_s: float | None = None,
    timeout: float = 60.0,
) -> Path:
    """Write a letterbox-safe side-by-side PNG stack (reference | candidate)."""
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg not found on PATH")
    ref = Path(ref_path)
    cand = Path(cand_path)
    out = Path(out_path)
    if not ref.is_file():
        raise FileNotFoundError(f"reference file not found: {ref}")
    if not cand.is_file():
        raise FileNotFoundError(f"candidate file not found: {cand}")
    width, height = grid
    vf = build_letterbox_vf(width, height)
    ref_ts = _validate_timestamp(ref_timestamp_s)
    cand_ts = _validate_timestamp(cand_timestamp_s)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        *_nice_prefix(),
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-filter_threads",
        "3",
        "-threads",
        "4",
    ]
    if ref_ts is not None and ref_ts > 0.0:
        cmd.extend(["-ss", f"{ref_ts:.6f}"])
    cmd.extend(["-i", str(ref)])
    if cand_ts is not None and cand_ts > 0.0:
        cmd.extend(["-ss", f"{cand_ts:.6f}"])
    cmd.extend([
        "-i",
        str(cand),
        "-filter_complex",
        f"[0:v]{vf}[left];[1:v]{vf}[right];[left][right]hstack=inputs=2[out]",
        "-map",
        "[out]",
        "-frames:v",
        "1",
        str(out),
    ])
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg side-by-side stack failed: {proc.stderr.strip()}")
    if not out.is_file() or out.stat().st_size == 0:
        raise RuntimeError(f"side-by-side PNG was not written: {out}")
    return out


def rgb_to_hsv(rgb: np.ndarray) -> np.ndarray:
    """Convert RGB uint8/float image (H, W, 3) to HSV float64 (H in [0,360), S/V in [0,1])."""
    arr = np.asarray(rgb, dtype=np.float64)
    if arr.ndim != 3 or arr.shape[2] != 3:
        raise ValueError(f"expected RGB array shaped (H, W, 3), got {arr.shape}")
    if np.issubdtype(np.asarray(rgb).dtype, np.integer):
        arr = arr / 255.0
    if not np.all(np.isfinite(arr)):
        raise ValueError("RGB array contains non-finite values")
    arr = np.clip(arr, 0.0, 1.0)
    r, g, b = arr[..., 0], arr[..., 1], arr[..., 2]
    cmax = np.maximum(np.maximum(r, g), b)
    cmin = np.minimum(np.minimum(r, g), b)
    delta = cmax - cmin

    hue = np.zeros_like(cmax)
    nz = delta > 0.0
    mask_r = nz & (cmax == r)
    mask_g = nz & (cmax == g)
    mask_b = nz & (cmax == b)
    hue[mask_r] = (60.0 * ((g[mask_r] - b[mask_r]) / delta[mask_r])) % 360.0
    hue[mask_g] = (60.0 * (((b[mask_g] - r[mask_g]) / delta[mask_g]) + 2.0)) % 360.0
    hue[mask_b] = (60.0 * (((r[mask_b] - g[mask_b]) / delta[mask_b]) + 4.0)) % 360.0

    sat = np.zeros_like(cmax)
    nz_max = cmax > 0.0
    sat[nz_max] = delta[nz_max] / cmax[nz_max]
    val = cmax
    return np.stack([hue, sat, val], axis=-1)


def compare_hsv_grid(
    ref_rgb: np.ndarray,
    cand_rgb: np.ndarray,
    *,
    grid_cells: int = 4,
    sat_threshold: float = 0.08,
    val_threshold: float = 0.08,
) -> dict[str, Any]:
    """Compare Saturation and Value across a grid_cells x grid_cells partition."""
    ref_arr = np.asarray(ref_rgb)
    cand_arr = np.asarray(cand_rgb)
    if ref_arr.shape != cand_arr.shape:
        raise ValueError(f"frame shapes must match: {ref_arr.shape} vs {cand_arr.shape}")
    if ref_arr.ndim != 3 or ref_arr.shape[2] != 3:
        raise ValueError(f"expected (H, W, 3) images, got {ref_arr.shape}")
    height, width, _ = ref_arr.shape
    if grid_cells < 1 or height < grid_cells or width < grid_cells:
        raise ValueError(f"grid_cells={grid_cells} invalid for frame size {width}x{height}")
    if not (math.isfinite(sat_threshold) and sat_threshold >= 0.0):
        raise ValueError(f"sat_threshold must be finite and >= 0, got {sat_threshold!r}")
    if not (math.isfinite(val_threshold) and val_threshold >= 0.0):
        raise ValueError(f"val_threshold must be finite and >= 0, got {val_threshold!r}")

    ref_hsv = rgb_to_hsv(ref_arr)
    cand_hsv = rgb_to_hsv(cand_arr)
    ref_s, ref_v = ref_hsv[..., 1], ref_hsv[..., 2]
    cand_s, cand_v = cand_hsv[..., 1], cand_hsv[..., 2]

    cells: list[dict[str, Any]] = []
    flagged: list[dict[str, int]] = []
    max_abs_ds = 0.0
    max_abs_dv = 0.0

    for row in range(grid_cells):
        r0 = (row * height) // grid_cells
        r1 = ((row + 1) * height) // grid_cells
        for col in range(grid_cells):
            c0 = (col * width) // grid_cells
            c1 = ((col + 1) * width) // grid_cells
            rs = ref_s[r0:r1, c0:c1]
            cs = cand_s[r0:r1, c0:c1]
            rv = ref_v[r0:r1, c0:c1]
            cv = cand_v[r0:r1, c0:c1]

            rs_mean = float(rs.mean())
            cs_mean = float(cs.mean())
            rv_mean = float(rv.mean())
            cv_mean = float(cv.mean())
            delta_s = cs_mean - rs_mean
            delta_v = cv_mean - rv_mean
            abs_ds = abs(delta_s)
            abs_dv = abs(delta_v)
            sat_mae = float(np.abs(cs - rs).mean())
            val_mae = float(np.abs(cv - rv).mean())
            is_flag = abs_ds > sat_threshold or abs_dv > val_threshold

            max_abs_ds = max(max_abs_ds, abs_ds)
            max_abs_dv = max(max_abs_dv, abs_dv)
            if is_flag:
                flagged.append({"row": row, "col": col})

            cells.append({
                "row": row,
                "col": col,
                "ref_sat_mean": round(rs_mean, 6),
                "cand_sat_mean": round(cs_mean, 6),
                "delta_sat": round(delta_s, 6),
                "abs_delta_sat": round(abs_ds, 6),
                "sat_mae": round(sat_mae, 6),
                "ref_val_mean": round(rv_mean, 6),
                "cand_val_mean": round(cv_mean, 6),
                "delta_val": round(delta_v, 6),
                "abs_delta_val": round(abs_dv, 6),
                "val_mae": round(val_mae, 6),
                "flag": is_flag,
            })

    return {
        "grid_size": {"width": width, "height": height},
        "grid_cells": grid_cells,
        "sat_threshold": sat_threshold,
        "val_threshold": val_threshold,
        "max_abs_delta_sat": round(max_abs_ds, 6),
        "max_abs_delta_val": round(max_abs_dv, 6),
        "global_delta_sat": round(float(cand_s.mean() - ref_s.mean()), 6),
        "global_delta_val": round(float(cand_v.mean() - ref_v.mean()), 6),
        "flagged_cells": flagged,
        "pass": len(flagged) == 0,
        "cells": cells,
    }


def compare_media(
    ref_path: str | Path,
    cand_path: str | Path,
    *,
    aspect: str = "auto",
    ref_timestamp_s: float | None = None,
    cand_timestamp_s: float | None = None,
    grid_cells: int = 4,
    sat_threshold: float = 0.08,
    val_threshold: float = 0.08,
    stack_out: str | Path | None = None,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """Extract letterbox-safe frames for ref and candidate and compare HSV 4x4 grid."""
    ref_size = probe_dimensions(ref_path, timeout=min(timeout, 30.0)) if aspect == "auto" else None
    aspect_label, grid = resolve_grid(aspect, ref_size=ref_size)
    ref_rgb = extract_frame_rgb(ref_path, grid=grid, timestamp_s=ref_timestamp_s, timeout=timeout)
    cand_rgb = extract_frame_rgb(cand_path, grid=grid, timestamp_s=cand_timestamp_s, timeout=timeout)
    report = compare_hsv_grid(
        ref_rgb,
        cand_rgb,
        grid_cells=grid_cells,
        sat_threshold=sat_threshold,
        val_threshold=val_threshold,
    )
    report["aspect"] = aspect_label
    report["reference"] = str(ref_path)
    report["candidate"] = str(cand_path)
    if stack_out is not None:
        saved = write_side_by_side_png(
            ref_path,
            cand_path,
            stack_out,
            grid=grid,
            ref_timestamp_s=ref_timestamp_s,
            cand_timestamp_s=cand_timestamp_s,
            timeout=timeout,
        )
        report["stack_out"] = str(saved)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Aspect-aware letterbox-safe 4x4 HSV frame comparator.")
    parser.add_argument("reference", help="Reference video or image path")
    parser.add_argument("candidate", help="Candidate video or image path")
    parser.add_argument("--aspect", choices=("auto", "9:16", "16:9"), default="auto")
    parser.add_argument("--ss", type=float, default=None, help="Seek timestamp (s) for reference (and candidate default)")
    parser.add_argument("--cand-ss", type=float, default=None, help="Optional separate seek timestamp (s) for candidate")
    parser.add_argument("--grid", type=int, default=4, help="Grid divisions per axis (default: 4)")
    parser.add_argument("--sat-threshold", type=float, default=0.08, help="Max allowed |delta_sat| per cell")
    parser.add_argument("--val-threshold", type=float, default=0.08, help="Max allowed |delta_val| per cell")
    parser.add_argument("--stack-out", type=Path, default=None, help="Optional output PNG for side-by-side stack")
    parser.add_argument("--timeout", type=float, default=60.0, help="FFmpeg timeout in seconds")
    parser.add_argument("--json", action="store_true", help="Emit JSON report")
    args = parser.parse_args(argv)

    cand_ss = args.ss if args.cand_ss is None else args.cand_ss
    try:
        report = compare_media(
            args.reference,
            args.candidate,
            aspect=args.aspect,
            ref_timestamp_s=args.ss,
            cand_timestamp_s=cand_ss,
            grid_cells=args.grid,
            sat_threshold=args.sat_threshold,
            val_threshold=args.val_threshold,
            stack_out=args.stack_out,
            timeout=args.timeout,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        status = "PASS" if report["pass"] else "FAIL"
        gs = report["grid_size"]
        print(
            f"{status} aspect={report['aspect']} grid={gs['width']}x{gs['height']} "
            f"cells={report['grid_cells']}x{report['grid_cells']} "
            f"max|dS|={report['max_abs_delta_sat']:.4f} max|dV|={report['max_abs_delta_val']:.4f} "
            f"flagged={len(report['flagged_cells'])}"
        )
        if report["flagged_cells"]:
            coords = ", ".join(f"({c['row']},{c['col']})" for c in report["flagged_cells"])
            print(f"FLAGGED_CELLS: {coords}")
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
