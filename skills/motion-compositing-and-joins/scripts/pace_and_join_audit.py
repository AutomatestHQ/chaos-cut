#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""pace_and_join_audit.py: pre-render edit rehearsal, rough-cut pace analyzer,
muted cold-open sheet, cross-FPS action comparator, and 64-cell join defect verifier.

Pure CPU (0 MiB GPU VRAM): NumPy + Pillow + FFmpeg/ffprobe guarded with `nice -n 10`
(when available), `-nostdin`, `-threads` + `-filter_threads` <= 7, explicit timeouts,
and zero GPL filters.

Modes:
  --rehearse edit.json
  --pace video.mp4 --out pace.json [--tail 1.2] [--window 1.4] [--fail-on-quiet]
  --first-look video.mp4 [--out sheet.png] [--duration 6.0]
  --pair clip_a.mp4 clip_b.mp4 --out pair.png [--action-frame-a N] [--action-frame-b M] [--action-time-s T]
  --joins video.mp4 [--joins-json joins.json] [--strips-dir dir] [--out report.json]

Exit codes: 0 = pass, 1 = gate failure, 2 = CLI / unreadable input error.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Sequence

import numpy as np
from PIL import Image, ImageDraw

REHEARSE_SCHEMA = "chaoscut/edit-rehearsal/v1"
PACE_SCHEMA = "chaoscut/rough-cut-pace/v1"
JOINS_SCHEMA = "chaoscut/join-audit/v1"

FFMPEG_THREADS = 4
FFMPEG_FILTER_THREADS = 2
FFMPEG_MAX_THREAD_SUM = 7
DEFAULT_FFMPEG_TIMEOUT_S = 120.0
DEFAULT_PROBE_TIMEOUT_S = 30.0

MIN_CLEAR_HOLD_S = 0.35
EN_MAX_WPS = 4.5
MIXED_AR_MAX_WPS = 3.4
REQUIRED_BEAT_FIELDS = ("frame", "kind", "label", "carry", "motion", "readable", "read_until")

PACE_LONGEST_EDGE = 192
PACE_SAMPLE_INTERVAL_S = 0.10
PACE_COMPARE_LAG_S = 0.20
PACE_NOISE_GATE = 16
PACE_QUIET_AREA_MAX = 0.035
PACE_QUIET_CENTER_MAX = 0.085
PACE_QUIET_BRIDGE_MAX = 0.065
PACE_QUIET_MIN_SAMPLES = 9
PACE_WEIGHT_AREA = 0.72
PACE_WEIGHT_CENTER = 0.28

FIRST_LOOK_DURATION_S = 6.0
FIRST_LOOK_TILES = 16
FIRST_LOOK_GRID = 4

CELL_GRID = 8
STEPPING_WINDOW = 10
STEPPING_MIN_ZERO_CROSSINGS = 8
JOIN_CARRY_HEIGHT_MIN_FRAC = 1.0 / 6.0
JOIN_DELTA_MAX_FRAC = 0.10

_ARABIC_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
_WORD_CHAR_RE = re.compile(r"[A-Za-z0-9\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
_MIXED_AR_LANGS = {"ar", "ara", "ar-eg", "ar_eg", "egy", "mixed", "ar-en", "ar_en", "mixed_ar"}


class AuditInputError(ValueError):
    """Raised when CLI input files or parameters cannot be parsed."""


def _nice_prefix() -> list[str]:
    nice_bin = shutil.which("nice")
    return [nice_bin, "-n", "10"] if nice_bin else []


def _build_ffmpeg_cmd(
    *args: str,
    threads: int = FFMPEG_THREADS,
    filter_threads: int = FFMPEG_FILTER_THREADS,
) -> list[str]:
    if threads < 1 or filter_threads < 1 or (threads + filter_threads) > FFMPEG_MAX_THREAD_SUM:
        raise ValueError(
            f"ffmpeg thread budget violation: threads={threads} + filter_threads={filter_threads} > {FFMPEG_MAX_THREAD_SUM}"
        )
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise AuditInputError("ffmpeg binary not found in PATH")
    return [
        *_nice_prefix(),
        ffmpeg_bin,
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-threads",
        str(threads),
        "-filter_threads",
        str(filter_threads),
        *args,
    ]


def _build_ffprobe_cmd(*args: str) -> list[str]:
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        raise AuditInputError("ffprobe binary not found in PATH")
    return [*_nice_prefix(), ffprobe_bin, "-v", "error", *args]


def _parse_frac(raw: str | None) -> float:
    if not raw:
        return 0.0
    num_s, _, den_s = raw.partition("/")
    try:
        num = float(num_s)
        den = float(den_s) if den_s else 1.0
    except ValueError:
        return 0.0
    return (num / den) if den != 0.0 else 0.0


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _scaled_dims(src_w: int, src_h: int, longest_edge: int) -> tuple[int, int]:
    if src_w <= 0 or src_h <= 0:
        raise AuditInputError(f"invalid video dimensions: {src_w}x{src_h}")
    if src_w >= src_h:
        out_w = longest_edge
        out_h = max(2, int(round(longest_edge * src_h / src_w / 2.0)) * 2)
    else:
        out_h = longest_edge
        out_w = max(2, int(round(longest_edge * src_w / src_h / 2.0)) * 2)
    return out_w, out_h


def _probe_video(path: Path, timeout: float = DEFAULT_PROBE_TIMEOUT_S) -> dict[str, Any]:
    if not path.is_file():
        raise AuditInputError(f"video file not found: {path}")
    cmd = _build_ffprobe_cmd(
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height,r_frame_rate,avg_frame_rate,duration,nb_frames",
        "-show_entries",
        "format=duration",
        "-of",
        "json",
        str(path),
    )
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise AuditInputError(f"ffprobe failed for {path}: {proc.stderr.strip()}")
    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams") or []
    if not streams:
        raise AuditInputError(f"no video stream found in {path}")
    st = streams[0]
    width = int(st.get("width") or 0)
    height = int(st.get("height") or 0)
    if width <= 0 or height <= 0:
        raise AuditInputError(f"invalid stream dimensions for {path}: {width}x{height}")
    fps = _parse_frac(st.get("avg_frame_rate")) or _parse_frac(st.get("r_frame_rate"))
    if fps <= 0.0:
        raise AuditInputError(f"invalid frame rate for {path}")
    dur = _finite_float(st.get("duration")) or _finite_float((data.get("format") or {}).get("duration"))
    nb_frames_raw = st.get("nb_frames")
    nb_frames = int(nb_frames_raw) if isinstance(nb_frames_raw, str) and nb_frames_raw.isdigit() else None
    if dur is None or dur <= 0.0:
        if nb_frames is not None and nb_frames > 0:
            dur = nb_frames / fps
        else:
            raise AuditInputError(f"could not determine duration for {path}")
    return {
        "width": width,
        "height": height,
        "fps": fps,
        "duration_s": dur,
        "nb_frames": nb_frames,
    }


def _probe_pts(path: Path, timeout: float = DEFAULT_PROBE_TIMEOUT_S) -> list[float]:
    cmd = _build_ffprobe_cmd(
        "-select_streams",
        "v:0",
        "-show_entries",
        "packet=pts_time",
        "-of",
        "csv=p=0",
        str(path),
    )
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise AuditInputError(f"ffprobe pts read failed for {path}: {proc.stderr.strip()}")
    pts: list[float] = []
    for line in proc.stdout.splitlines():
        val = line.strip().rstrip(",")
        if not val or val == "N/A":
            continue
        f = _finite_float(val)
        if f is not None:
            pts.append(f)
    pts.sort()
    return pts


def _read_exact(stream, size: int) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _stream_raw_frames(
    path: Path,
    out_w: int,
    out_h: int,
    *,
    pix_fmt: str,
    vf: str,
    duration_limit_s: float | None = None,
    timeout: float = DEFAULT_FFMPEG_TIMEOUT_S,
):
    channels = 1 if pix_fmt == "gray" else 3
    frame_bytes = out_w * out_h * channels
    extra: list[str] = []
    if duration_limit_s is not None:
        extra.extend(["-t", f"{duration_limit_s:.6f}"])
    cmd = _build_ffmpeg_cmd(
        "-i",
        str(path),
        "-an",
        *extra,
        "-vf",
        vf,
        "-vsync",
        "0",
        "-f",
        "rawvideo",
        "-pix_fmt",
        pix_fmt,
        "pipe:1",
    )
    deadline = time.monotonic() + timeout
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        assert proc.stdout is not None
        while True:
            if time.monotonic() > deadline:
                proc.kill()
                raise TimeoutError(f"ffmpeg timed out after {timeout:.1f}s reading {path}")
            buf = _read_exact(proc.stdout, frame_bytes)
            if len(buf) < frame_bytes:
                break
            arr = np.frombuffer(buf, dtype=np.uint8)
            if channels == 1:
                yield arr.reshape((out_h, out_w)).copy()
            else:
                yield arr.reshape((out_h, out_w, 3)).copy()
        rem = max(0.1, deadline - time.monotonic())
        _, err_b = proc.communicate(timeout=rem)
        if proc.returncode != 0:
            raise AuditInputError(f"ffmpeg decode failed for {path}: {err_b.decode('utf-8', 'replace').strip()}")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5.0)
        if proc.stdout is not None:
            proc.stdout.close()
        if proc.stderr is not None:
            proc.stderr.close()


def _extract_frames_at_indices(
    path: Path,
    indices: Sequence[int],
    width: int,
    height: int,
    *,
    vf_suffix: str = "",
    timeout: float = DEFAULT_FFMPEG_TIMEOUT_S,
) -> dict[int, np.ndarray]:
    if not indices:
        return {}
    lo = min(indices)
    hi = max(indices)
    wanted = set(indices)
    trim = f"trim=start_frame={lo}:end_frame={hi + 1},setpts=PTS-STARTPTS"
    vf = f"{trim},{vf_suffix}" if vf_suffix else trim
    out: dict[int, np.ndarray] = {}
    for offset, frame in enumerate(_stream_raw_frames(path, width, height, pix_fmt="rgb24", vf=vf, timeout=timeout)):
        idx = lo + offset
        if idx in wanted:
            out[idx] = frame
    missing = sorted(wanted - set(out))
    if missing:
        raise AuditInputError(f"could not extract frame indices {missing} from {path}")
    return out


def _merge_frame_intervals(intervals: Sequence[tuple[int, int]]) -> list[list[int]]:
    valid = sorted((a, b) for a, b in intervals if b > a)
    if not valid:
        return []
    merged: list[list[int]] = [[valid[0][0], valid[0][1]]]
    for a, b in valid[1:]:
        if a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return merged


def _count_words(text: str) -> int:
    return sum(1 for tok in text.split() if _WORD_CHAR_RE.search(tok))


def _detect_script_and_limit(text: str, declared_lang: str | None) -> tuple[str, float]:
    lang = (declared_lang or "").strip().lower()
    if lang in _MIXED_AR_LANGS or _ARABIC_RE.search(text):
        return "mixed_ar", MIXED_AR_MAX_WPS
    return "en", EN_MAX_WPS


def rehearse_edit(data: dict[str, Any], *, fps_override: float | None = None) -> dict[str, Any]:
    """Validate edit.json beats, clear holds, text-free gaps, and script-aware reading density."""
    failures: list[str] = []
    if not isinstance(data, dict):
        return {
            "schema": REHEARSE_SCHEMA,
            "ok": False,
            "rc": 1,
            "failures": ["FAIL edit.json root must be an object"],
        }

    fps = _finite_float(fps_override if fps_override is not None else data.get("fps"))
    if fps is None or fps <= 0.0:
        failures.append("FAIL fps: missing or non-positive fps")
        fps = 0.0

    total_frames_raw = data.get("total_frames")
    total_frames: int | None = None
    if total_frames_raw is not None:
        if not _is_strict_int(total_frames_raw) or total_frames_raw <= 0:
            failures.append(f"FAIL total_frames: must be a positive integer (got {total_frames_raw!r})")
        else:
            total_frames = total_frames_raw

    doc_lang = data.get("script_lang") if data.get("script_lang") is not None else data.get("lang")
    beats_raw = data.get("beats")
    if not isinstance(beats_raw, list) or not beats_raw:
        failures.append("FAIL beats: must be a non-empty list")
        return {
            "schema": REHEARSE_SCHEMA,
            "ok": False,
            "rc": 1,
            "fps": fps or None,
            "total_frames": total_frames,
            "beat_count": 0,
            "clear_frames": [],
            "clear_frame_count": 0,
            "gaps": [],
            "min_clear_hold_s": None,
            "max_wps": None,
            "overlaps": 0,
            "beats": [],
            "failures": failures,
        }

    prev_frame: int | None = None
    readable_spans: list[tuple[int, int]] = []
    beat_summaries: list[dict[str, Any]] = []
    holds_s: list[float] = []
    wps_values: list[float] = []
    max_frame_seen = 0

    for idx, beat in enumerate(beats_raw):
        if not isinstance(beat, dict):
            failures.append(f"FAIL beat[{idx}]: entry must be an object")
            continue
        missing = [k for k in REQUIRED_BEAT_FIELDS if k not in beat]
        if missing:
            failures.append(f"FAIL beat[{idx}]: missing required fields {missing}")
            continue

        frame = beat["frame"]
        kind = beat["kind"]
        label = beat["label"]
        carry = beat["carry"]
        motion = beat["motion"]
        readable = beat["readable"]
        read_until = beat["read_until"]
        beat_ok = True

        if not _is_strict_int(frame) or frame < 0:
            failures.append(f"FAIL beat[{idx}]: frame must be a non-negative integer (got {frame!r})")
            beat_ok = False
        else:
            if prev_frame is not None and frame <= prev_frame:
                failures.append(f"FAIL beat[{idx}]: non-monotonic frame {frame} <= previous {prev_frame}")
                beat_ok = False
            prev_frame = frame
            max_frame_seen = max(max_frame_seen, frame)
            if total_frames is not None and frame >= total_frames:
                failures.append(f"FAIL beat[{idx}]: frame {frame} >= total_frames {total_frames}")
                beat_ok = False

        if not isinstance(kind, str) or not kind.strip():
            failures.append(f"FAIL beat[{idx}]: kind must be a non-empty string")
            beat_ok = False
        if not isinstance(label, str) or not label.strip():
            failures.append(f"FAIL beat[{idx}]: label must be a non-empty string")
            beat_ok = False
        if carry is not None and not isinstance(carry, (bool, str, list, dict)):
            failures.append(f"FAIL beat[{idx}]: carry must be bool/str/list/dict/null (got {type(carry).__name__})")
            beat_ok = False
        if not ((isinstance(motion, str) and motion.strip()) or (isinstance(motion, dict) and bool(motion))):
            failures.append(f"FAIL beat[{idx}]: motion must be a non-empty string or object")
            beat_ok = False
        if not isinstance(readable, bool):
            failures.append(f"FAIL beat[{idx}]: readable must be a boolean (got {readable!r})")
            beat_ok = False

        if readable is True:
            if not _is_strict_int(read_until):
                failures.append(f"FAIL beat[{idx}]: read_until must be an integer when readable=true (got {read_until!r})")
                beat_ok = False
            elif _is_strict_int(frame) and read_until <= frame:
                failures.append(f"FAIL beat[{idx}]: read_until {read_until} must be > frame {frame}")
                beat_ok = False
            elif total_frames is not None and read_until > total_frames:
                failures.append(f"FAIL beat[{idx}]: read_until {read_until} > total_frames {total_frames}")
                beat_ok = False
        elif readable is False and read_until is not None:
            if not _is_strict_int(read_until):
                failures.append(f"FAIL beat[{idx}]: read_until must be an integer or null (got {read_until!r})")
                beat_ok = False
            elif _is_strict_int(frame) and read_until < frame:
                failures.append(f"FAIL beat[{idx}]: read_until {read_until} < frame {frame}")
                beat_ok = False
            elif total_frames is not None and read_until > total_frames:
                failures.append(f"FAIL beat[{idx}]: read_until {read_until} > total_frames {total_frames}")
                beat_ok = False

        summary: dict[str, Any] = {
            "index": idx,
            "frame": frame if _is_strict_int(frame) else None,
            "kind": kind if isinstance(kind, str) else None,
            "readable": readable if isinstance(readable, bool) else None,
            "read_until": read_until if _is_strict_int(read_until) else None,
        }
        if beat_ok and readable is True and fps > 0.0:
            max_frame_seen = max(max_frame_seen, read_until)
            hold_frames = read_until - frame
            hold_s = hold_frames / fps
            holds_s.append(hold_s)
            readable_spans.append((frame, read_until))
            words = _count_words(label)
            beat_lang = beat.get("lang") if beat.get("lang") is not None else doc_lang
            script, limit_wps = _detect_script_and_limit(label, beat_lang if isinstance(beat_lang, str) else None)
            wps = words / hold_s
            wps_values.append(wps)
            summary.update(
                {
                    "hold_frames": hold_frames,
                    "hold_s": round(hold_s, 4),
                    "words": words,
                    "script": script,
                    "wps": round(wps, 4),
                    "max_wps": limit_wps,
                }
            )
            if hold_s + 1e-9 < MIN_CLEAR_HOLD_S:
                failures.append(
                    f"FAIL beat[{idx}] ({label[:32]!r}): clear hold {hold_s:.3f}s < minimum {MIN_CLEAR_HOLD_S:.2f}s"
                )
            if wps > limit_wps + 1e-9:
                failures.append(
                    f"FAIL beat[{idx}] ({label[:32]!r}): reading density {wps:.2f} words/s > {limit_wps:.2f} words/s ({script}, {words} words / {hold_s:.3f}s)"
                )
        beat_summaries.append(summary)

    clear_frames = _merge_frame_intervals(readable_spans)
    clear_frame_count = sum(b - a for a, b in clear_frames)

    overlaps = 0
    sorted_spans = sorted(readable_spans)
    for (a0, b0), (a1, b1) in zip(sorted_spans, sorted_spans[1:]):
        if a1 < b0:
            overlaps += 1

    span_end = total_frames if total_frames is not None else max_frame_seen
    gaps: list[dict[str, Any]] = []
    cur = 0
    for a, b in clear_frames:
        if a > cur:
            gap_s = ((a - cur) / fps) if fps > 0.0 else None
            gaps.append({"start": cur, "end": a, "frames": a - cur, "duration_s": round(gap_s, 4) if gap_s is not None else None})
        cur = max(cur, b)
    if span_end > cur:
        gap_s = ((span_end - cur) / fps) if fps > 0.0 else None
        gaps.append({"start": cur, "end": span_end, "frames": span_end - cur, "duration_s": round(gap_s, 4) if gap_s is not None else None})

    ok = not failures
    return {
        "schema": REHEARSE_SCHEMA,
        "ok": ok,
        "rc": 0 if ok else 1,
        "fps": fps or None,
        "total_frames": span_end,
        "beat_count": len(beats_raw),
        "clear_frames": clear_frames,
        "clear_frame_count": clear_frame_count,
        "gaps": gaps,
        "min_clear_hold_s": round(min(holds_s), 4) if holds_s else None,
        "max_wps": round(max(wps_values), 4) if wps_values else None,
        "overlaps": overlaps,
        "beats": beat_summaries,
        "failures": failures,
    }


def _extract_quiet_runs(samples: list[dict[str, Any]], active_end_s: float) -> list[dict[str, Any]]:
    active = [s for s in samples if s["t_s"] <= active_end_s + 1e-6 and s["area"] is not None]
    if not active:
        return []
    raw_quiet = [
        (s["area"] < PACE_QUIET_AREA_MAX and s["center"] < PACE_QUIET_CENTER_MAX)
        for s in active
    ]
    bridged = list(raw_quiet)
    for i in range(1, len(active) - 1):
        # Bridge isolated 1-sample low-amplitude bumps (< 0.065) without mutating neighbor checks.
        if (
            not raw_quiet[i]
            and raw_quiet[i - 1]
            and raw_quiet[i + 1]
            and active[i]["area"] < PACE_QUIET_BRIDGE_MAX
            and active[i]["score"] < PACE_QUIET_BRIDGE_MAX
        ):
            bridged[i] = True

    runs: list[dict[str, Any]] = []
    start: int | None = None
    for i, flag in enumerate(bridged):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            if i - start >= PACE_QUIET_MIN_SAMPLES:
                seg = active[start:i]
                runs.append(
                    {
                        "start_s": round(seg[0]["t_s"], 3),
                        "end_s": round(seg[-1]["t_s"], 3),
                        "samples": len(seg),
                        "mean_area": round(float(np.mean([s["area"] for s in seg])), 5),
                        "mean_center": round(float(np.mean([s["center"] for s in seg])), 5),
                    }
                )
            start = None
    if start is not None and len(active) - start >= PACE_QUIET_MIN_SAMPLES:
        seg = active[start:]
        runs.append(
            {
                "start_s": round(seg[0]["t_s"], 3),
                "end_s": round(seg[-1]["t_s"], 3),
                "samples": len(seg),
                "mean_area": round(float(np.mean([s["area"] for s in seg])), 5),
                "mean_center": round(float(np.mean([s["center"] for s in seg])), 5),
            }
        )
    return runs


def _rank_windows(
    samples: list[dict[str, Any]],
    active_end_s: float,
    window_s: float,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    active = [s for s in samples if s["t_s"] <= active_end_s + 1e-6 and s["score"] is not None]
    if not active:
        return [], None
    candidates: list[dict[str, Any]] = []
    for i, s0 in enumerate(active):
        t0 = s0["t_s"]
        t1 = t0 + window_s
        if t1 > active_end_s + 1e-6 and i > 0:
            break
        in_win = [s for s in active[i:] if s["t_s"] <= t1 + 1e-6]
        if not in_win:
            continue
        candidates.append(
            {
                "start_s": round(t0, 3),
                "end_s": round(min(t1, active[-1]["t_s"]), 3),
                "samples": len(in_win),
                "score": round(float(np.mean([s["score"] for s in in_win])), 5),
                "mean_area": round(float(np.mean([s["area"] for s in in_win])), 5),
                "mean_center": round(float(np.mean([s["center"] for s in in_win])), 5),
                "mean_outside": round(float(np.mean([s["outside"] for s in in_win])), 5),
            }
        )
    if not candidates:
        return [], None
    strongest = max(candidates, key=lambda w: w["score"])
    inspect: list[dict[str, Any]] = []
    for cand in sorted(candidates, key=lambda w: (w["score"], w["start_s"])):
        if any(min(cand["end_s"], sel["end_s"]) - max(cand["start_s"], sel["start_s"]) > 0.01 for sel in inspect):
            continue
        inspect.append(cand)
        if len(inspect) == 3:
            break
    return inspect, strongest


def analyze_pace(
    video_path: Path,
    *,
    tail_s: float = 1.2,
    window_s: float = 1.4,
    fail_on_quiet: bool = False,
) -> dict[str, Any]:
    """192px 100ms/200ms rough-cut pace analyzer with inner 50%x50% center weighting."""
    if tail_s < 0.0:
        raise AuditInputError(f"tail must be >= 0 (got {tail_s})")
    if window_s <= 0.0:
        raise AuditInputError(f"window must be > 0 (got {window_s})")

    meta = _probe_video(video_path)
    out_w, out_h = _scaled_dims(meta["width"], meta["height"], PACE_LONGEST_EDGE)
    pts_all = _probe_pts(video_path)
    dur_s = meta["duration_s"]
    fps = meta["fps"]

    cy0 = out_h // 4
    cy1 = cy0 + max(1, out_h // 2)
    cx0 = out_w // 4
    cx1 = cx0 + max(1, out_w // 2)
    total_px = float(out_w * out_h)
    center_px = float((cy1 - cy0) * (cx1 - cx0))
    outside_px = max(1.0, total_px - center_px)

    n_targets = int(math.floor(dur_s / PACE_SAMPLE_INTERVAL_S + 1e-6)) + 1
    targets = [k * PACE_SAMPLE_INTERVAL_S for k in range(n_targets)]
    target_idx = 0

    sampled: list[tuple[float, np.ndarray]] = []
    prev_item: tuple[float, np.ndarray] | None = None

    vf = f"scale={out_w}:{out_h}:flags=area"
    for f_idx, frame in enumerate(_stream_raw_frames(video_path, out_w, out_h, pix_fmt="rgb24", vf=vf)):
        f_pts = pts_all[f_idx] if f_idx < len(pts_all) else (f_idx / fps)
        cur_item = (f_pts, frame)
        while target_idx < len(targets) and f_pts >= targets[target_idx] - 1e-6:
            t_goal = targets[target_idx]
            if prev_item is None or abs(f_pts - t_goal) <= abs(prev_item[0] - t_goal):
                chosen = cur_item
            else:
                chosen = prev_item
            if abs(chosen[0] - t_goal) <= 0.15:
                sampled.append((t_goal, chosen[1]))
            target_idx += 1
        prev_item = cur_item

    if prev_item is not None:
        while target_idx < len(targets):
            t_goal = targets[target_idx]
            if abs(prev_item[0] - t_goal) <= 0.15:
                sampled.append((t_goal, prev_item[1]))
            target_idx += 1

    active_end_s = max(0.0, dur_s - tail_s) if tail_s > 0.0 else dur_s
    tail_clamped = tail_s >= dur_s
    if tail_clamped:
        active_end_s = dur_s

    records: list[dict[str, Any]] = []
    for i, (t_s, frame_b) in enumerate(sampled):
        in_tail = t_s > active_end_s + 1e-6
        if i < 2:
            records.append(
                {
                    "t_s": round(t_s, 3),
                    "dt_s": None,
                    "area": None,
                    "center": None,
                    "outside": None,
                    "score": None,
                    "in_tail": in_tail,
                }
            )
            continue
        t_prev, frame_a = sampled[i - 2]
        diff = np.abs(frame_b.astype(np.int16) - frame_a.astype(np.int16))
        changed = np.max(diff, axis=2) > PACE_NOISE_GATE
        area = float(changed.sum()) / total_px
        center_hits = float(changed[cy0:cy1, cx0:cx1].sum())
        center = center_hits / center_px
        outside = (float(changed.sum()) - center_hits) / outside_px
        score = PACE_WEIGHT_AREA * area + PACE_WEIGHT_CENTER * center
        records.append(
            {
                "t_s": round(t_s, 3),
                "dt_s": round(t_s - t_prev, 3),
                "area": round(area, 5),
                "center": round(center, 5),
                "outside": round(outside, 5),
                "score": round(score, 5),
                "in_tail": in_tail,
            }
        )

    quiet_runs = _extract_quiet_runs(records, active_end_s)
    inspect, strongest = _rank_windows(records, active_end_s, window_s)
    failures: list[str] = []
    if fail_on_quiet:
        for q in quiet_runs:
            failures.append(
                f"FAIL quiet_run {q['start_s']:.2f}s..{q['end_s']:.2f}s ({q['samples']} samples, mean_area={q['mean_area']:.4f}, mean_center={q['mean_center']:.4f})"
            )

    ok = not failures
    return {
        "schema": PACE_SCHEMA,
        "ok": ok,
        "rc": 0 if ok else 1,
        "video": str(video_path),
        "source_size": [meta["width"], meta["height"]],
        "analysis_size": [out_w, out_h],
        "fps": round(fps, 4),
        "duration_s": round(dur_s, 4),
        "tail_s": round(tail_s, 3),
        "tail_clamped": tail_clamped,
        "window_s": round(window_s, 3),
        "active_end_s": round(active_end_s, 3),
        "sample_interval_s": PACE_SAMPLE_INTERVAL_S,
        "compare_lag_s": PACE_COMPARE_LAG_S,
        "noise_gate": PACE_NOISE_GATE,
        "quiet_bridge_rule": "isolated 1-sample bump with area < 0.065 and score < 0.065",
        "quiet_runs": quiet_runs,
        "inspect": inspect,
        "strongest": strongest,
        "samples": records,
        "failures": failures,
    }


def build_first_look_sheet(
    video_path: Path,
    out_png: Path,
    *,
    duration_s: float = FIRST_LOOK_DURATION_S,
) -> dict[str, Any]:
    """Slice opening 6.0 s into a 16-tile (4x4) contact sheet PNG for muted comprehension check."""
    if duration_s <= 0.0:
        raise AuditInputError(f"duration must be > 0 (got {duration_s})")
    meta = _probe_video(video_path)
    fps = meta["fps"]
    span = min(duration_s, meta["duration_s"])
    max_t = max(0.0, meta["duration_s"] - (0.5 / fps))
    tile_times = [min(max_t, span * i / float(FIRST_LOOK_TILES - 1)) for i in range(FIRST_LOOK_TILES)]
    n_total = max(1, int(round(meta["duration_s"] * fps)))
    frame_indices = [min(n_total - 1, max(0, int(round(t * fps)))) for t in tile_times]

    tile_w, tile_h = _scaled_dims(meta["width"], meta["height"], 320)
    hi = max(frame_indices)
    wanted = set(frame_indices)
    frames_by_idx: dict[int, np.ndarray] = {}
    last_frame: np.ndarray | None = None
    vf = f"trim=start_frame=0:end_frame={hi + 1},setpts=PTS-STARTPTS,scale={tile_w}:{tile_h}:flags=area"
    for idx, frame in enumerate(_stream_raw_frames(video_path, tile_w, tile_h, pix_fmt="rgb24", vf=vf)):
        last_frame = frame
        if idx in wanted:
            frames_by_idx[idx] = frame
    if last_frame is None:
        raise AuditInputError(f"could not decode frames from {video_path}")

    gutter = 6
    label_h = 18
    cell_h = tile_h + label_h
    sheet_w = FIRST_LOOK_GRID * tile_w + (FIRST_LOOK_GRID + 1) * gutter
    sheet_h = FIRST_LOOK_GRID * cell_h + (FIRST_LOOK_GRID + 1) * gutter
    canvas = Image.new("RGB", (sheet_w, sheet_h), (18, 20, 24))
    draw = ImageDraw.Draw(canvas)

    for pos, (t_s, f_idx) in enumerate(zip(tile_times, frame_indices)):
        arr = frames_by_idx.get(f_idx, last_frame)
        row, col = divmod(pos, FIRST_LOOK_GRID)
        x = gutter + col * (tile_w + gutter)
        y = gutter + row * (cell_h + gutter)
        canvas.paste(Image.fromarray(arr, mode="RGB"), (x, y + label_h))
        draw.text((x + 4, y + 3), f"#{pos + 1:02d} t={t_s:.2f}s f={f_idx}", fill=(230, 235, 245))

    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_png, format="PNG")
    return {
        "schema": "chaoscut/first-look/v1",
        "ok": True,
        "rc": 0,
        "video": str(video_path),
        "out": str(out_png),
        "duration_s": round(span, 4),
        "tiles": FIRST_LOOK_TILES,
        "grid": [FIRST_LOOK_GRID, FIRST_LOOK_GRID],
        "tile_size": [tile_w, tile_h],
        "sheet_size": [sheet_w, sheet_h],
        "tile_times_s": [round(t, 4) for t in tile_times],
        "frame_indices": frame_indices,
    }


def _find_peak_action_frame(path: Path, meta: dict[str, Any]) -> int:
    sw, sh = _scaled_dims(meta["width"], meta["height"], PACE_LONGEST_EDGE)
    vf = f"scale={sw}:{sh}:flags=area"
    prev: np.ndarray | None = None
    best_idx = 0
    best_diff = -1.0
    for idx, frame in enumerate(_stream_raw_frames(path, sw, sh, pix_fmt="gray", vf=vf)):
        f32 = frame.astype(np.float32)
        if prev is not None:
            d = float(np.mean(np.abs(f32 - prev)))
            if d > best_diff:
                best_diff = d
                best_idx = idx
        prev = f32
    return best_idx


def build_pair_comparison(
    clip_a: Path,
    clip_b: Path,
    out_png: Path,
    *,
    action_frame_a: int | None = None,
    action_frame_b: int | None = None,
    action_time_s: float | None = None,
) -> dict[str, Any]:
    """Align two clips across differing frame rates on a shared action frame and emit side-by-side PNG."""
    meta_a = _probe_video(clip_a)
    meta_b = _probe_video(clip_b)
    fps_a = meta_a["fps"]
    fps_b = meta_b["fps"]

    n_a = meta_a["nb_frames"] or max(1, int(round(meta_a["duration_s"] * fps_a)))
    n_b = meta_b["nb_frames"] or max(1, int(round(meta_b["duration_s"] * fps_b)))

    if action_time_s is not None:
        if action_time_s < 0.0:
            raise AuditInputError(f"action_time_s must be >= 0 (got {action_time_s})")
        idx_a = min(n_a - 1, max(0, int(round(action_time_s * fps_a))))
        idx_b = min(n_b - 1, max(0, int(round(action_time_s * fps_b))))
        mode = "explicit_time"
    elif action_frame_a is not None and action_frame_b is not None:
        idx_a = action_frame_a
        idx_b = action_frame_b
        mode = "explicit_frames"
    elif action_frame_a is not None:
        idx_a = action_frame_a
        idx_b = min(n_b - 1, max(0, int(round((idx_a / fps_a) * fps_b))))
        mode = "derived_from_a"
    elif action_frame_b is not None:
        idx_b = action_frame_b
        idx_a = min(n_a - 1, max(0, int(round((idx_b / fps_b) * fps_a))))
        mode = "derived_from_b"
    else:
        idx_a = _find_peak_action_frame(clip_a, meta_a)
        idx_b = _find_peak_action_frame(clip_b, meta_b)
        mode = "auto_peak_motion"

    if idx_a < 0 or idx_b < 0:
        raise AuditInputError(f"action frame indices must be >= 0 (got a={idx_a}, b={idx_b})")

    target_h = min(max(meta_a["height"], meta_b["height"]), 720)
    target_h = max(2, (target_h // 2) * 2)
    wa = max(2, int(round(target_h * meta_a["width"] / meta_a["height"] / 2.0)) * 2)
    wb = max(2, int(round(target_h * meta_b["width"] / meta_b["height"] / 2.0)) * 2)

    img_a = _extract_frames_at_indices(clip_a, [idx_a], wa, target_h, vf_suffix=f"scale={wa}:{target_h}:flags=area")[idx_a]
    img_b = _extract_frames_at_indices(clip_b, [idx_b], wb, target_h, vf_suffix=f"scale={wb}:{target_h}:flags=area")[idx_b]

    t_a = idx_a / fps_a
    t_b = idx_b / fps_b
    header_h = 28
    gutter = 8
    canvas_w = wa + wb + gutter * 3
    canvas_h = target_h + header_h + gutter * 2
    canvas = Image.new("RGB", (canvas_w, canvas_h), (18, 20, 24))
    draw = ImageDraw.Draw(canvas)

    canvas.paste(Image.fromarray(img_a, mode="RGB"), (gutter, header_h + gutter))
    canvas.paste(Image.fromarray(img_b, mode="RGB"), (gutter * 2 + wa, header_h + gutter))
    draw.text(
        (gutter, 8),
        f"A: {clip_a.name} f={idx_a} ({fps_a:.2f}fps t={t_a:.3f}s)",
        fill=(235, 240, 250),
    )
    draw.text(
        (gutter * 2 + wa, 8),
        f"B: {clip_b.name} f={idx_b} ({fps_b:.2f}fps t={t_b:.3f}s) | dt={abs(t_a - t_b):.4f}s",
        fill=(235, 240, 250),
    )

    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_png, format="PNG")
    return {
        "schema": "chaoscut/pair-compare/v1",
        "ok": True,
        "rc": 0,
        "mode": mode,
        "clip_a": str(clip_a),
        "clip_b": str(clip_b),
        "fps_a": round(fps_a, 4),
        "fps_b": round(fps_b, 4),
        "frame_a": idx_a,
        "frame_b": idx_b,
        "time_a_s": round(t_a, 4),
        "time_b_s": round(t_b, 4),
        "delta_t_s": round(abs(t_a - t_b), 4),
        "out": str(out_png),
        "size": [canvas_w, canvas_h],
    }


def _detect_64cell_defects(frames: np.ndarray) -> dict[str, Any]:
    """Detect 1-3f pops, dead stops, hard starts, and 10-frame quantized stepping on 8x8 grayscale frames."""
    n = int(frames.shape[0])
    if n < 3:
        return {
            "noise_floor": 0.35,
            "q20": 0.0,
            "pops": [],
            "dead_stops": [],
            "hard_starts": [],
            "stepping": [],
        }

    f = frames.astype(np.float32)
    cell_diffs = np.abs(f[1:] - f[:-1])  # shape (N-1, 8, 8)
    diff_mean = cell_diffs.mean(axis=(1, 2))  # shape (N-1,)
    q20 = float(np.percentile(diff_mean, 20))
    noise_floor = max(0.35, min(3.0, 4.0 * q20 + 0.2))

    # 1. 1-3f pops: departure and return across 1, 2, or 3 frames in at least one cell.
    pops: list[dict[str, Any]] = []
    pop_thresh = max(4.0 * noise_floor, 2.0)
    covered_until = -1
    for s in range(1, n - 1):
        if s <= covered_until:
            continue
        for length in (1, 2, 3):
            e = s + length - 1
            if e + 1 >= n:
                continue
            before = f[s - 1]
            after = f[e + 1]
            d_in = np.abs(f[s] - before)
            d_out = np.abs(after - f[e])
            d_ret = np.abs(after - before)
            mask = (d_in > pop_thresh) & (d_out > pop_thresh) & (d_ret < 0.5 * np.minimum(d_in, d_out))
            if bool(mask.any()):
                inner_ok = True
                for mid in range(s, e + 1):
                    if not bool((np.abs(f[mid] - before)[mask] > pop_thresh).any()):
                        inner_ok = False
                        break
                if inner_ok:
                    pops.append(
                        {
                            "start_frame": s,
                            "end_frame": e,
                            "length": length,
                            "cells": int(mask.sum()),
                            "max_delta": round(float(np.maximum(d_in[mask], d_out[mask]).max()), 3),
                        }
                    )
                    covered_until = e
                    break

    # 2. Dead stops: active motion stops abruptly without ease-out and stays flat.
    dead_stops: list[dict[str, Any]] = []
    for t in range(3, len(diff_mean) - 1):
        prev3 = diff_mean[t - 3 : t]
        if bool((prev3 > max(noise_floor, 0.5)).all()):
            med_prev = float(np.median(prev3))
            if (
                diff_mean[t - 1] >= 2.0 * noise_floor
                and diff_mean[t - 1] >= 0.6 * med_prev
                and diff_mean[t] <= noise_floor
                and diff_mean[t + 1] <= noise_floor
            ):
                dead_stops.append(
                    {
                        "frame": t + 1,
                        "prev_diff": round(float(diff_mean[t - 1]), 4),
                        "diff": round(float(diff_mean[t]), 4),
                    }
                )

    # 3. Hard starts: flat hold jumps abruptly into full-speed motion without ease-in.
    hard_starts: list[dict[str, Any]] = []
    for t in range(2, len(diff_mean) - 1):
        if (
            diff_mean[t - 2] <= noise_floor
            and diff_mean[t - 1] <= noise_floor
            and diff_mean[t] >= 2.0 * noise_floor
            and diff_mean[t + 1] > noise_floor
            and diff_mean[t] >= 0.7 * diff_mean[t + 1]
        ):
            hard_starts.append(
                {
                    "frame": t + 1,
                    "diff": round(float(diff_mean[t]), 4),
                    "next_diff": round(float(diff_mean[t + 1]), 4),
                }
            )

    # 4. 10-frame quantized whole-px stepping: >= 8 zero-crossings around window mean.
    raw_stepping: list[tuple[int, int, int]] = []
    if len(diff_mean) >= STEPPING_WINDOW:
        for t in range(0, len(diff_mean) - STEPPING_WINDOW + 1):
            win = diff_mean[t : t + STEPPING_WINDOW]
            mean_v = float(win.mean())
            std_v = float(win.std())
            if mean_v <= noise_floor or std_v <= 0.25 * noise_floor or float(win.max()) < 1.5 * noise_floor:
                continue
            centered = win - mean_v
            signs = [1 if x > 1e-4 else (-1 if x < -1e-4 else 0) for x in centered]
            nz_signs = [s for s in signs if s != 0]
            zc = sum(1 for a, b in zip(nz_signs, nz_signs[1:]) if a != b)
            if zc >= STEPPING_MIN_ZERO_CROSSINGS:
                raw_stepping.append((t + 1, t + STEPPING_WINDOW, zc))

    stepping: list[dict[str, Any]] = []
    for st, en, zc in raw_stepping:
        if stepping and st <= stepping[-1]["end_frame"]:
            stepping[-1]["end_frame"] = max(stepping[-1]["end_frame"], en)
            stepping[-1]["zero_crossings"] = max(stepping[-1]["zero_crossings"], zc)
        else:
            stepping.append({"start_frame": st, "end_frame": en, "zero_crossings": zc})

    return {
        "noise_floor": round(noise_floor, 4),
        "q20": round(q20, 4),
        "pops": pops,
        "dead_stops": dead_stops,
        "hard_starts": hard_starts,
        "stepping": stepping,
    }


def _check_carry_subject(
    carry: dict[str, Any],
    frame_w: int,
    frame_h: int,
    join_label: str,
) -> list[str]:
    fails: list[str] = []
    if not isinstance(carry, dict):
        return [f"FAIL {join_label}: carry must be an object"]
    before = carry.get("before")
    after = carry.get("after")
    if not isinstance(before, dict) or not isinstance(after, dict):
        return [f"FAIL {join_label}: carry requires 'before' and 'after' objects"]

    for side_name, side in (("before", before), ("after", after)):
        h = _finite_float(side.get("h"))
        h_frac = _finite_float(side.get("height_frac"))
        if h_frac is None and h is not None:
            h_frac = h / float(frame_h)
        if h_frac is None or h_frac <= 0.0:
            fails.append(f"FAIL {join_label}: carry.{side_name} missing positive h or height_frac")
        elif h_frac + 1e-9 < JOIN_CARRY_HEIGHT_MIN_FRAC:
            fails.append(
                f"FAIL {join_label}: carry.{side_name} height {h_frac:.4f} of frame < 1/6 ({JOIN_CARRY_HEIGHT_MIN_FRAC:.4f})"
            )

    bx, by = _finite_float(before.get("x")), _finite_float(before.get("y"))
    ax, ay = _finite_float(after.get("x")), _finite_float(after.get("y"))
    if None not in (bx, by, ax, ay):
        dx_frac = abs(ax - bx) / float(frame_w)
        dy_frac = abs(ay - by) / float(frame_h)
        if dx_frac > JOIN_DELTA_MAX_FRAC + 1e-9 or dy_frac > JOIN_DELTA_MAX_FRAC + 1e-9:
            fails.append(
                f"FAIL {join_label}: carried position delta dx={dx_frac:.3%} dy={dy_frac:.3%} > 10%"
            )

    bs = _finite_float(before.get("scale"))
    as_ = _finite_float(after.get("scale"))
    if bs is not None and as_ is not None:
        if bs <= 0.0 or as_ <= 0.0:
            fails.append(f"FAIL {join_label}: carry scale must be > 0 (before={bs}, after={as_})")
        else:
            ds = abs(as_ - bs) / bs
            if ds > JOIN_DELTA_MAX_FRAC + 1e-9:
                fails.append(f"FAIL {join_label}: carried scale delta {ds:.3%} > 10%")
    else:
        bh = _finite_float(before.get("h"))
        ah = _finite_float(after.get("h"))
        if bh is not None and ah is not None and bh > 0.0:
            ds = abs(ah - bh) / bh
            if ds > JOIN_DELTA_MAX_FRAC + 1e-9:
                fails.append(f"FAIL {join_label}: carried height/scale delta {ds:.3%} > 10%")
    return fails


def _render_join_strip(
    video_path: Path,
    at_frame: int,
    n_frames: int,
    frame_w: int,
    frame_h: int,
    out_png: Path,
) -> dict[str, Any]:
    offsets = list(range(-2, 5))
    raw_indices = [at_frame + off for off in offsets]
    clamped = [min(n_frames - 1, max(0, idx)) for idx in raw_indices]
    unique_indices = sorted(set(clamped))
    imgs = _extract_frames_at_indices(video_path, unique_indices, frame_w, frame_h)

    label_h = 24
    strip_w = frame_w * len(offsets)
    strip_h = frame_h + label_h
    canvas = Image.new("RGB", (strip_w, strip_h), (18, 20, 24))
    draw = ImageDraw.Draw(canvas)
    for col, (off, idx) in enumerate(zip(offsets, clamped)):
        x = col * frame_w
        canvas.paste(Image.fromarray(imgs[idx], mode="RGB"), (x, label_h))
        tag = f"{off:+d}f (f={idx})"
        color = (255, 220, 120) if off == 0 else (225, 232, 242)
        draw.text((x + 6, 5), tag, fill=color)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_png, format="PNG")
    return {
        "out": str(out_png),
        "at": at_frame,
        "offsets": offsets,
        "frames": clamped,
        "size": [strip_w, strip_h],
    }


def audit_joins(
    video_path: Path,
    *,
    joins_json: Path | None = None,
    strips_dir: Path | None = None,
) -> dict[str, Any]:
    """Run 64-cell defect detection and optional JOINS strip rendering + carry continuity checks."""
    meta = _probe_video(video_path)
    frame_w, frame_h = meta["width"], meta["height"]
    vf = f"scale={CELL_GRID}:{CELL_GRID}:flags=area"
    cell_list = list(_stream_raw_frames(video_path, CELL_GRID, CELL_GRID, pix_fmt="gray", vf=vf))
    if not cell_list:
        raise AuditInputError(f"no frames decoded from {video_path}")
    frames = np.stack(cell_list, axis=0)
    n_frames = int(frames.shape[0])

    defects = _detect_64cell_defects(frames)
    failures: list[str] = []
    for p in defects["pops"]:
        failures.append(
            f"FAIL pop frames {p['start_frame']}..{p['end_frame']} (len={p['length']}f, cells={p['cells']}, max_delta={p['max_delta']})"
        )
    for d in defects["dead_stops"]:
        failures.append(
            f"FAIL dead_stop frame {d['frame']} (prev_diff={d['prev_diff']} -> diff={d['diff']})"
        )
    for h in defects["hard_starts"]:
        failures.append(
            f"FAIL hard_start frame {h['frame']} (diff={h['diff']}, next_diff={h['next_diff']})"
        )
    for s in defects["stepping"]:
        failures.append(
            f"FAIL stepping frames {s['start_frame']}..{s['end_frame']} (zero_crossings={s['zero_crossings']})"
        )

    join_results: list[dict[str, Any]] = []
    if joins_json is not None:
        if not joins_json.is_file():
            raise AuditInputError(f"joins JSON file not found: {joins_json}")
        raw = json.loads(joins_json.read_text(encoding="utf-8"))
        entries = raw if isinstance(raw, list) else (raw.get("joins") if isinstance(raw, dict) else None)
        if not isinstance(entries, list):
            raise AuditInputError("joins JSON must be a list or an object with a 'joins' list")

        eff_strips_dir = strips_dir if strips_dir is not None else (joins_json.parent / "join_strips")
        for i, entry in enumerate(entries):
            if not isinstance(entry, dict) or not _is_strict_int(entry.get("at")):
                failures.append(f"FAIL join[{i}]: entry must be an object with integer 'at'")
                continue
            at = int(entry["at"])
            kind = str(entry.get("kind") or "cut")
            length = entry.get("len")
            label = f"join[{i}] ({kind}@{at})"
            if at < 0 or at >= n_frames:
                failures.append(f"FAIL {label}: at={at} outside video range 0..{n_frames - 1}")
                continue
            if length is not None and (not _is_strict_int(length) or length < 0):
                failures.append(f"FAIL {label}: len must be a non-negative integer (got {length!r})")

            strip_path = eff_strips_dir / f"join_{i:02d}_at{at}.png"
            strip_info = _render_join_strip(video_path, at, n_frames, frame_w, frame_h, strip_path)
            carry_fails: list[str] = []
            carry_checked = False
            if "carry" in entry and entry["carry"] is not None:
                carry_checked = True
                carry_fails = _check_carry_subject(entry["carry"], frame_w, frame_h, label)
                failures.extend(carry_fails)
            join_results.append(
                {
                    "index": i,
                    "at": at,
                    "len": length,
                    "kind": kind,
                    "strip": strip_info,
                    "carry_checked": carry_checked,
                    "carry_ok": not carry_fails,
                }
            )

    ok = not failures
    return {
        "schema": JOINS_SCHEMA,
        "ok": ok,
        "rc": 0 if ok else 1,
        "video": str(video_path),
        "frame_count": n_frames,
        "frame_size": [frame_w, frame_h],
        "fps": round(meta["fps"], 4),
        "cell_grid": [CELL_GRID, CELL_GRID],
        **defects,
        "joins": join_results,
        "failures": failures,
    }


def _emit_report(report: dict[str, Any], out_path: Path | None) -> int:
    payload = json.dumps(report, indent=2)
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload + "\n", encoding="utf-8")
        print(f"wrote {out_path} (ok={report['ok']})")
        for line in report.get("failures") or []:
            print(line)
    else:
        print(payload)
        for line in report.get("failures") or []:
            print(line, file=sys.stderr)
    return int(report.get("rc", 0 if report.get("ok") else 1))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ChaosCut edit rehearsal, pace analyzer, and 64-cell join auditor.")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--rehearse", type=Path, help="Pre-render edit.json rehearsal")
    mode.add_argument("--pace", type=Path, help="Rough-cut 192px 100ms/200ms pace analyzer")
    mode.add_argument("--first-look", type=Path, help="Opening 6.0s 16-tile contact sheet")
    mode.add_argument("--pair", nargs=2, type=Path, metavar=("CLIP_A", "CLIP_B"), help="Cross-FPS shared-action comparator")
    mode.add_argument("--joins", type=Path, help="64-cell defect detector and optional JOINS strip verifier")

    ap.add_argument("--out", type=Path, default=None, help="Output JSON or PNG path")
    ap.add_argument("--fps", type=float, default=None, help="Optional FPS override for --rehearse")
    ap.add_argument("--tail", type=float, default=1.2, help="Tail seconds excluded from quiet runs/window ranking (default 1.2)")
    ap.add_argument("--window", type=float, default=1.4, help="Window length in seconds for --pace (default 1.4)")
    ap.add_argument("--fail-on-quiet", action="store_true", help="Exit 1 if --pace detects any quiet_runs")
    ap.add_argument("--duration", type=float, default=FIRST_LOOK_DURATION_S, help="Opening duration for --first-look (default 6.0)")
    ap.add_argument("--action-frame-a", type=int, default=None, help="Shared action frame index in CLIP_A for --pair")
    ap.add_argument("--action-frame-b", type=int, default=None, help="Shared action frame index in CLIP_B for --pair")
    ap.add_argument("--action-time-s", type=float, default=None, help="Shared action timestamp (s) for --pair")
    ap.add_argument("--joins-json", type=Path, default=None, help="JOINS manifest for strip rendering and carry checks")
    ap.add_argument("--strips-dir", type=Path, default=None, help="Output directory for -2..+4f join strip PNGs")
    ap.add_argument("--json", action="store_true", help="Emit JSON report to stdout (default when --out is omitted)")
    a = ap.parse_args(argv)

    try:
        if a.rehearse is not None:
            if not a.rehearse.is_file():
                raise AuditInputError(f"edit.json not found: {a.rehearse}")
            edit_data = json.loads(a.rehearse.read_text(encoding="utf-8"))
            report = rehearse_edit(edit_data, fps_override=a.fps)
            return _emit_report(report, a.out)

        if a.pace is not None:
            report = analyze_pace(a.pace, tail_s=a.tail, window_s=a.window, fail_on_quiet=a.fail_on_quiet)
            return _emit_report(report, a.out)

        if a.first_look is not None:
            out_png = a.out if a.out is not None else a.first_look.with_name(f"{a.first_look.stem}_first_look.png")
            report = build_first_look_sheet(a.first_look, out_png, duration_s=a.duration)
            print(json.dumps(report, indent=2))
            return 0

        if a.pair is not None:
            out_png = a.out if a.out is not None else a.pair[0].with_name(f"{a.pair[0].stem}_vs_{a.pair[1].stem}_pair.png")
            report = build_pair_comparison(
                a.pair[0],
                a.pair[1],
                out_png,
                action_frame_a=a.action_frame_a,
                action_frame_b=a.action_frame_b,
                action_time_s=a.action_time_s,
            )
            print(json.dumps(report, indent=2))
            return 0

        if a.joins is not None:
            strips_dir = a.strips_dir
            if strips_dir is None and a.out is not None:
                strips_dir = a.out.parent / f"{a.out.stem}_strips"
            report = audit_joins(a.joins, joins_json=a.joins_json, strips_dir=strips_dir)
            return _emit_report(report, a.out)

    except (AuditInputError, OSError, json.JSONDecodeError, ValueError, TimeoutError) as exc:
        print(f"pace_and_join_audit: bad input: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
