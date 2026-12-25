#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""--sparse active-span Remotion/HyperFrames overlay compositor over untouched source frames (#FFM-CUT-E1).

Coalesces overlay event spans into disjoint active windows with motion-blur padding,
renders only active RGBA stretches when coverage < 75%, composites them frame-accurately
over the untouched source plate via ffmpeg_safe.py, and optionally keeps transparent
graphics layers (--keep-graphics) for NLE handoff.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Sequence

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
import ffmpeg_safe  # noqa: E402

SCHEMA = "chaoscut-sparse-overlay/1"
DEFAULT_PAD_FRAMES = 2
DEFAULT_MERGE_GAP = 6
SPARSE_COVERAGE_LIMIT = 0.75
ALLOWED_KINDS = frozenset({"caption", "hud", "callout", "stinger"})


def _require_nonbool_int(val: Any, name: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"{name} must be a non-bool integer, got {val!r}")
    return val


def _safe_cli_path(path: str | Path) -> str:
    """Resolve path so leading '-' filenames can never be parsed as FFmpeg CLI flags."""
    s = str(Path(path).resolve())
    return f"./{s}" if s.startswith("-") else s


def coalesce_active_spans(
    events: Sequence[dict[str, Any]],
    total_frames: int,
    *,
    pad_frames: int = DEFAULT_PAD_FRAMES,
    merge_gap: int = DEFAULT_MERGE_GAP,
) -> list[tuple[int, int]]:
    """Merge overlapping or < merge_gap-frame-adjacent overlay spans into disjoint [start, end) windows."""
    total_frames = _require_nonbool_int(total_frames, "total_frames")
    pad_frames = _require_nonbool_int(pad_frames, "pad_frames")
    merge_gap = _require_nonbool_int(merge_gap, "merge_gap")
    if total_frames <= 0:
        raise ValueError(f"total_frames must be positive, got {total_frames}")
    if pad_frames < 0 or merge_gap < 0:
        raise ValueError("pad_frames and merge_gap must be non-negative")

    raw_intervals: list[tuple[int, int]] = []
    for ev in events:
        kind = str(ev.get("kind", "caption"))
        if kind not in ALLOWED_KINDS:
            raise ValueError(f"unsupported overlay event kind {kind!r}; expected one of {sorted(ALLOWED_KINDS)}")
        s = _require_nonbool_int(ev["start_frame"], "start_frame")
        e = _require_nonbool_int(ev["end_frame"], "end_frame")
        if e <= s:
            continue
        a = max(0, s - pad_frames)
        b = min(total_frames, e + pad_frames)
        if b > a:
            raw_intervals.append((a, b))

    if not raw_intervals:
        return []

    raw_intervals.sort()
    merged: list[list[int]] = [[raw_intervals[0][0], raw_intervals[0][1]]]
    for a, b in raw_intervals[1:]:
        prev = merged[-1]
        if a <= prev[1] + merge_gap:
            prev[1] = max(prev[1], b)
        else:
            merged.append([a, b])
    return [(w[0], w[1]) for w in merged]


def plan_sparse_windows(
    events: Sequence[dict[str, Any]],
    total_frames: int,
    *,
    pad_frames: int = DEFAULT_PAD_FRAMES,
    merge_gap: int = DEFAULT_MERGE_GAP,
    coverage_limit: float = SPARSE_COVERAGE_LIMIT,
) -> dict[str, Any]:
    """Compute active windows and decide sparse vs full-span rendering mode."""
    windows = coalesce_active_spans(events, total_frames, pad_frames=pad_frames, merge_gap=merge_gap)
    active_frames = sum(b - a for a, b in windows)
    coverage = active_frames / total_frames
    if not windows:
        mode = "sparse"
    elif coverage < coverage_limit:
        mode = "sparse"
    else:
        mode = "full"
        windows = [(0, total_frames)]
        active_frames = total_frames
    saved_ratio = round(max(0.0, 1.0 - (active_frames / total_frames)), 6)
    return {
        "schema": SCHEMA,
        "mode": mode,
        "windows": [{"start_frame": a, "end_frame": b} for a, b in windows],
        "sparse_stats": {
            "active_frames": active_frames,
            "total_frames": total_frames,
            "saved_ratio": saved_ratio,
        },
    }


def probe_source_plate(source_video: str | Path, *, timeout: float = 15.0) -> dict[str, Any]:
    """Probe exact rational r_frame_rate, nb_frames, dimensions, pix_fmt, and color_transfer."""
    p = Path(source_video)
    if not p.is_file():
        raise FileNotFoundError(f"Source video not found: {p}")
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-count_frames",
        "-show_entries",
        "stream=width,height,r_frame_rate,nb_frames,nb_read_frames,pix_fmt,color_transfer,color_space,color_primaries",
        "-of",
        "json",
        _safe_cli_path(p),
    ]
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, check=False)
    if proc.returncode != 0:
        raise ffmpeg_safe.FFmpegGuardError(f"ffprobe failed on {p} (rc={proc.returncode}): {proc.stderr.strip()}")
    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams") or []
    if not streams:
        raise ffmpeg_safe.FFmpegGuardError(f"No video stream found in {p}")
    st = streams[0]
    nb_raw = st.get("nb_read_frames") or st.get("nb_frames")
    nb_frames = int(nb_raw) if nb_raw and str(nb_raw).isdigit() else 0
    if nb_frames <= 0:
        raise ffmpeg_safe.FFmpegGuardError(f"Could not determine positive nb_frames for {p}")
    return {
        "width": int(st["width"]),
        "height": int(st["height"]),
        "r_frame_rate": str(st.get("r_frame_rate") or "30/1"),
        "nb_frames": nb_frames,
        "pix_fmt": str(st.get("pix_fmt") or "yuv420p"),
        "color_transfer": str(st.get("color_transfer") or "bt709"),
    }


def _encode_args(codec: str, pix_fmt: str) -> list[str]:
    if codec == "ffv1":
        return ["-c:v", "ffv1", "-level", "3", "-pix_fmt", pix_fmt]
    if codec == "rawvideo":
        return ["-c:v", "rawvideo", "-pix_fmt", pix_fmt]
    if codec == "prores_ks":
        return ["-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le"]
    return ["-c:v", codec, "-pix_fmt", pix_fmt]


def _render_span_mov(
    png_dir: Path,
    span_len: int,
    fps: str,
    out_mov: Path,
    *,
    timeout: float = 120.0,
) -> Path:
    """Pack a sequence of RGBA PNGs (frame_000000.png ..) into a lossless transparent .mov."""
    if out_mov.is_symlink():
        raise ffmpeg_safe.FFmpegGuardError(f"Refused symlink graphics output: {out_mov}")
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-framerate",
        fps,
        "-start_number",
        "0",
        "-i",
        _safe_cli_path(png_dir / "frame_%06d.png"),
        "-frames:v",
        str(span_len),
        "-c:v",
        "png",
        "-pix_fmt",
        "rgba",
        _safe_cli_path(out_mov),
    ]
    ffmpeg_safe.run_ffmpeg_safe(cmd, output_path=out_mov, timeout=timeout, check_protocol_whitelist=False)
    return out_mov


def _parse_positive_fps_fraction(fps_str: str) -> Fraction:
    try:
        frac = Fraction(str(fps_str).strip())
    except (ValueError, ZeroDivisionError) as exc:
        raise ffmpeg_safe.FFmpegGuardError(f"Invalid r_frame_rate {fps_str!r}") from exc
    if frac <= 0:
        raise ffmpeg_safe.FFmpegGuardError(f"Non-positive r_frame_rate {fps_str!r}")
    return frac


def composite_sparse_overlays(
    source_video: str | Path,
    events: Sequence[dict[str, Any]],
    output_video: str | Path,
    *,
    render_span_fn: Callable[[int, int, Path, int, int], None],
    pad_frames: int = DEFAULT_PAD_FRAMES,
    merge_gap: int = DEFAULT_MERGE_GAP,
    keep_graphics_dir: str | Path | None = None,
    codec: str = "ffv1",
    force_full: bool = False,
    timeout: float = 300.0,
) -> dict[str, Any]:
    """Render active overlay spans and composite them frame-accurately onto source_video."""
    src = Path(source_video)
    out = Path(output_video)
    if out.is_symlink():
        raise ffmpeg_safe.FFmpegGuardError(f"Refused symlink output path: {out}")
    ffmpeg_safe.check_output_is_input([src], out)
    info = probe_source_plate(src)
    total_frames = info["nb_frames"]
    fps_str = info["r_frame_rate"]
    fps_frac = _parse_positive_fps_fraction(fps_str)
    width, height = info["width"], info["height"]
    pix_fmt = info["pix_fmt"]

    plan = plan_sparse_windows(
        events,
        total_frames,
        pad_frames=pad_frames,
        merge_gap=merge_gap,
        coverage_limit=0.0 if force_full else SPARSE_COVERAGE_LIMIT,
    )
    windows = [(w["start_frame"], w["end_frame"]) for w in plan["windows"]]

    out.parent.mkdir(parents=True, exist_ok=True)
    kept_graphics: list[str] = []

    if not windows:
        fd, tmp_name = tempfile.mkstemp(prefix=f".{out.name}.", suffix=".tmp", dir=str(out.parent))
        os.close(fd)
        try:
            shutil.copyfile(src, tmp_name)
            os.replace(tmp_name, out)
        except BaseException:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
        plan["kept_graphics"] = kept_graphics
        plan["output_video"] = str(out)
        return plan

    with tempfile.TemporaryDirectory(prefix="sparse-overlay-") as tmp_str:
        tmp = Path(tmp_str)
        graphics_root = Path(keep_graphics_dir) if keep_graphics_dir else tmp / "graphics"
        graphics_root.mkdir(parents=True, exist_ok=True)

        span_inputs: list[tuple[int, int, Path]] = []
        for idx, (a, b) in enumerate(windows):
            span_dir = tmp / f"span_{idx:03d}"
            span_dir.mkdir(parents=True, exist_ok=True)
            render_span_fn(a, b, span_dir, width, height)
            mov_path = graphics_root / f"overlay_span_{idx:03d}_{a}_{b}.mov"
            if mov_path.is_symlink():
                raise ffmpeg_safe.FFmpegGuardError(f"Refused symlink graphics output: {mov_path}")
            ffmpeg_safe.check_output_is_input([src], mov_path)
            _render_span_mov(span_dir, b - a, fps_str, mov_path, timeout=timeout)
            span_inputs.append((a, b, mov_path))
            if keep_graphics_dir:
                kept_graphics.append(str(mov_path))

        cmd: list[str] = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", _safe_cli_path(src)]
        for _, _, mov_path in span_inputs:
            cmd.extend(["-i", _safe_cli_path(mov_path)])

        fps_num = fps_frac.numerator
        fps_den = fps_frac.denominator
        filter_parts: list[str] = [f"[0:v]settb=1/{fps_num},setpts=N*{fps_den}[v0]"]
        cur_label = "[v0]"
        for idx, (a, b, _) in enumerate(span_inputs, start=1):
            ov_label = f"[ov{idx}]"
            next_label = f"[v{idx}]"
            filter_parts.append(f"[{idx}:v]settb=1/{fps_num},setpts=(N+{a})*{fps_den}{ov_label}")
            enable_expr = f"between(n,{a},{b - 1})"
            filter_parts.append(
                f"{cur_label}{ov_label}overlay=0:0:eof_action=pass:enable='{enable_expr}'{next_label}"
            )
            cur_label = next_label

        cmd.extend(["-filter_complex", ";".join(filter_parts), "-map", cur_label])
        cmd.extend(["-map", "0:a?", "-c:a", "copy"])
        cmd.extend(_encode_args(codec, pix_fmt))
        cmd.extend(["-frames:v", str(total_frames), _safe_cli_path(out)])

        ffmpeg_safe.run_ffmpeg_safe(cmd, output_path=out, timeout=timeout)

    plan["kept_graphics"] = kept_graphics
    plan["output_video"] = str(out)
    return plan


def measure_video_ssim(video_a: str | Path, video_b: str | Path, *, timeout: float = 60.0) -> float:
    """Measure mean frame-by-frame SSIM between two equal-length videos via ffmpeg ssim filter."""
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "info",
        "-i",
        _safe_cli_path(video_a),
        "-i",
        _safe_cli_path(video_b),
        "-lavfi",
        "ssim",
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, check=False)
    if proc.returncode != 0:
        raise ffmpeg_safe.FFmpegGuardError(f"ffmpeg ssim failed (rc={proc.returncode}): {proc.stderr[-300:]}")
    for line in reversed(proc.stderr.splitlines()):
        if "All:" in line:
            part = line.split("All:", 1)[1].strip().split()[0]
            return float(part)
    raise ffmpeg_safe.FFmpegGuardError("ffmpeg ssim output did not contain 'All:' score")


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Plan or composite --sparse active-span overlays over source footage.")
    ap.add_argument("--source", type=Path, required=True, help="Source video plate path")
    ap.add_argument("--events", type=Path, required=True, help="JSON file with overlay event spans")
    ap.add_argument("--output", type=Path, default=None, help="Output composited video path (omit with --plan-only)")
    ap.add_argument("--plan-only", action="store_true", help="Compute and print sparse window plan without rendering")
    ap.add_argument("--pad-frames", type=int, default=DEFAULT_PAD_FRAMES, help="Motion-blur pad frames per span")
    ap.add_argument("--merge-gap", type=int, default=DEFAULT_MERGE_GAP, help="Merge spans closer than N frames")
    ap.add_argument("--keep-graphics", type=Path, default=None, help="Directory to retain transparent .mov layers")
    ap.add_argument("--json", action="store_true", help="Emit JSON summary")
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    ap = _build_parser()
    ns = ap.parse_args(list(argv) if argv is not None else None)
    info = probe_source_plate(ns.source)
    events = json.loads(ns.events.read_text(encoding="utf-8"))
    if isinstance(events, dict):
        events = list(events.get("events") or [])
    plan = plan_sparse_windows(events, info["nb_frames"], pad_frames=ns.pad_frames, merge_gap=ns.merge_gap)
    if ns.plan_only or ns.output is None:
        print(json.dumps(plan, indent=2))
        return 0
    print(json.dumps({"error": "CLI rendering requires a registered overlay renderer; use Python API or --plan-only"}))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
