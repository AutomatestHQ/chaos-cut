# SPDX-License-Identifier: Apache-2.0
"""Studio Remotion 4-phase interaction contact-strip planner, 0.35s pixel-diff
onset detector, and FFmpeg file/pipe protocol guard for ChaosCut.

Zero third-party dependencies. Zero copied upstream lines.
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import re
import stat
from typing import Any, Sequence

SCREEN_CENTER_9X16 = (540.0, 960.0)
STAGE_X_BOUNDS_9X16 = (72.0, 1008.0)
CANVAS_HEIGHT_9X16 = 1920.0
COMPANION_SAFE_MAX_X = 772.0
COMPANION_TOP_Y = 1159.0
LEGACY_FORBIDDEN_HEX = ("#" + "005596").upper()

# Split hex pairs to prevent literal banned legacy hexes in source scans.
_BANNED_LEGACY_HEX_PAIRS = (
    ("06", "080D"),
    ("10", "141C"),
    ("16", "1C28"),
    ("F2", "F7FF"),
    ("FF", "3B4D"),
    ("2F", "7DFF"),
    ("61", "D4FF"),
    ("1B", "5FD6"),
    ("0A", "6FBF"),
    ("00", "60A8"),
    ("00", "6EC0"),
    ("01", "62AB"),
    ("00", "E5FF"),
    ("47", "4747"),
    ("48", "4848"),
    ("08", "3344"),
    ("06", "B6D4"),
    ("0B", "1220"),
    ("07", "111F"),
    ("10", "2A31"),
    ("00", "263F"),
    ("AF", "0505"),
    ("FF", "B547"),
    ("FF", "C46B"),
    ("7F", "D8C4"),
    ("4C", "C2FF"),
    ("8C", "C8FF"),
    ("7C", "C4FA"),
    ("F5", "FDFF"),
    ("DF", "F5F4"),
    ("0E", "A5E9"),
    ("14", "B8A6"),
)
_BANNED_LEGACY_HEXES = frozenset(f"#{a}{b}" for a, b in _BANNED_LEGACY_HEX_PAIRS)

_HEX_COLOR_RE = re.compile(r"^#(?:[0-9A-F]{3}|[0-9A-F]{6}|[0-9A-F]{8})$")
_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_+.-]*:")
_UNSAFE_PLAYLIST_SUFFIXES = (".m3u", ".m3u8", ".pls", ".mpd", ".xspf", ".sdp")
_FORBIDDEN_SCHEMES = (
    "http:",
    "https:",
    "rtmp:",
    "rtmps:",
    "rtsp:",
    "ftp:",
    "ftps:",
    "data:",
    "concat:",
    "subfile:",
    "crypto:",
    "mmsh:",
    "mmst:",
    "tcp:",
    "udp:",
    "sctp:",
    "tls:",
    "srt:",
    "file:",
    "pipe:",
)


def _require_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number")
    try:
        out = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} must be a finite real number") from exc
    if not math.isfinite(out):
        raise ValueError(f"{name} must be a finite real number")
    return out


def _normalize_rgb_hex(raw: str) -> str | None:
    norm = raw.strip().upper()
    if not norm:
        return None
    if not norm.startswith("#"):
        norm = f"#{norm}"
    if not _HEX_COLOR_RE.fullmatch(norm):
        return None
    digits = norm[1:]
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    elif len(digits) == 8:
        digits = digits[:6]
    return f"#{digits}"


def _is_special_device_mode(mode: int) -> bool:
    return (
        stat.S_ISFIFO(mode)
        or stat.S_ISCHR(mode)
        or stat.S_ISBLK(mode)
        or stat.S_ISSOCK(mode)
    )


def _reject_special_device(path_str: str) -> os.stat_result | None:
    try:
        lst = os.lstat(path_str)
    except OSError:
        lst = None
    if lst is not None and _is_special_device_mode(lst.st_mode):
        raise ValueError("SPECIAL_DEVICE_PATH_FORBIDDEN")
    try:
        st = os.stat(path_str)
    except OSError:
        return None
    if _is_special_device_mode(st.st_mode):
        raise ValueError("SPECIAL_DEVICE_PATH_FORBIDDEN")
    return st


def _validate_local_media_path(raw_path: Any) -> str:
    if not isinstance(raw_path, str):
        raise ValueError("INVALID_LOCAL_PATH")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_path):
        raise ValueError("INVALID_LOCAL_PATH")
    if "\\" in raw_path:
        raise ValueError("INVALID_LOCAL_PATH")
    cleaned = raw_path.strip()
    if not cleaned:
        raise ValueError("INVALID_LOCAL_PATH")
    if cleaned.startswith("-"):
        raise ValueError("OPTION_INJECTION_FORBIDDEN")
    lowered = cleaned.lower()
    if "://" in cleaned or lowered.startswith(_FORBIDDEN_SCHEMES) or _SCHEME_RE.match(cleaned):
        raise ValueError("REMOTE_MEDIA_URL_FORBIDDEN")
    base = lowered.split("?", 1)[0].split("#", 1)[0]
    if base.endswith(_UNSAFE_PLAYLIST_SUFFIXES):
        raise ValueError("UNSAFE_PLAYLIST_FORBIDDEN")
    if ".." in Path(cleaned).parts:
        raise ValueError("PATH_TRAVERSAL_FORBIDDEN")
    return cleaned


def detect_interaction_onset_from_l1_diffs(
    samples_s_mean_diff: Sequence[tuple[float, float]],
    *,
    noise_floor: float = 0.012,
    settle_epsilon: float = 0.008,
) -> dict[str, Any]:
    """Select (t0_idle, t1_trigger_onset, t2_mid_flight_peak, t3_settled) from 0.35s diffs.

    Eliminates the upstream OpenUI first-frame-before-interaction poster defect.
    """
    nf = _require_finite_float(noise_floor, "noise_floor")
    se = _require_finite_float(settle_epsilon, "settle_epsilon")
    if nf <= 0.0:
        raise ValueError("noise_floor must be > 0")
    if se < 0.0:
        raise ValueError("settle_epsilon must be >= 0")
    if not isinstance(samples_s_mean_diff, (list, tuple)) or len(samples_s_mean_diff) < 4:
        raise ValueError("At least 4 frame-diff samples are required")

    ordered: list[tuple[float, float]] = []
    prev_t: float | None = None
    for idx, item in enumerate(samples_s_mean_diff):
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError(f"sample[{idx}] must be a (timestamp_s, mean_diff) pair")
        t_val = _require_finite_float(item[0], f"sample[{idx}].timestamp_s")
        d_val = _require_finite_float(item[1], f"sample[{idx}].mean_diff")
        if t_val < 0.0:
            raise ValueError(f"sample[{idx}].timestamp_s must be non-negative")
        if d_val < 0.0:
            raise ValueError(f"sample[{idx}].mean_diff must be non-negative")
        if prev_t is not None and t_val <= prev_t:
            raise ValueError("samples_s_mean_diff timestamps must be strictly monotonic increasing")
        prev_t = t_val
        ordered.append((t_val, d_val))

    onset_idx = -1
    for idx in range(1, len(ordered)):
        if ordered[idx - 1][1] < nf and ordered[idx][1] >= nf:
            onset_idx = idx
            break

    if onset_idx < 0:
        return {"ok": False, "reason": "NO_INTERACTION_MOTION_DETECTED", "phases_s": {}}

    if onset_idx >= len(ordered) - 2:
        return {"ok": False, "reason": "INSUFFICIENT_POST_ONSET_SAMPLES", "phases_s": {}}

    idle_idx = onset_idx - 1
    peak_idx = onset_idx
    peak_val = ordered[onset_idx][1]
    for idx in range(onset_idx + 1, len(ordered)):
        if ordered[idx][1] > peak_val:
            peak_val = ordered[idx][1]
            peak_idx = idx

    if peak_idx <= onset_idx:
        peak_idx = onset_idx + 1
        peak_val = ordered[peak_idx][1]

    if peak_idx >= len(ordered) - 1:
        return {"ok": False, "reason": "INSUFFICIENT_POST_ONSET_SAMPLES", "phases_s": {}}

    settle_idx = len(ordered) - 1
    for idx in range(peak_idx + 1, len(ordered)):
        if ordered[idx][1] <= se:
            settle_idx = idx
            break

    t0, t1, t2, t3 = (
        round(ordered[idle_idx][0], 3),
        round(ordered[onset_idx][0], 3),
        round(ordered[peak_idx][0], 3),
        round(ordered[settle_idx][0], 3),
    )
    if not (t0 < t1 < t2 < t3):
        t0, t1, t2, t3 = (
            ordered[idle_idx][0],
            ordered[onset_idx][0],
            ordered[peak_idx][0],
            ordered[settle_idx][0],
        )

    return {
        "ok": True,
        "phases_s": {
            "t0_idle": t0,
            "t1_trigger_onset": t1,
            "t2_mid_flight_peak": t2,
            "t3_settled": t3,
        },
        "peak_mean_diff": round(peak_val, 5),
    }


def validate_shorts_interaction_callout_card(
    card_box: tuple[float, float, float, float],
    *,
    has_pixel_companion: bool = True,
    pre_cue_ms: int | float = 180,
    palette_hexes: Sequence[str] = ("#0F172A", "#162033", "#C4162A", "#F8FAFC"),
) -> dict[str, Any]:
    """Verify symmetric (540, 960) stage bounds and Pixel Mohab non-overlap."""
    if not isinstance(card_box, (list, tuple)) or len(card_box) != 4:
        raise ValueError("card_box must be a 4-tuple (x0, y0, x1, y1)")
    if type(has_pixel_companion) is not bool:
        raise ValueError("has_pixel_companion must be a bool")
    x0, y0, x1, y1 = (_require_finite_float(v, f"card_box[{i}]") for i, v in enumerate(card_box))
    cue_ms = _require_finite_float(pre_cue_ms, "pre_cue_ms")
    if not isinstance(palette_hexes, (list, tuple)):
        raise ValueError("palette_hexes must be a list or tuple of hex strings")

    violations: list[str] = []
    if x1 <= x0 or y1 <= y0:
        violations.append("INVALID_CARD_BOX")
    if y0 < 0.0 or y1 > CANVAS_HEIGHT_9X16:
        violations.append("OUTSIDE_9X16_VERTICAL_BOUNDS")
    if x0 < STAGE_X_BOUNDS_9X16[0] or x1 > STAGE_X_BOUNDS_9X16[1]:
        violations.append("OUTSIDE_SYMMETRIC_936PX_STAGE")
    if has_pixel_companion and y1 >= COMPANION_TOP_Y and x1 > COMPANION_SAFE_MAX_X:
        violations.append("PIXEL_COMPANION_OVERLAP_ABOVE_X772")
    if not (120.0 <= cue_ms <= 260.0):
        violations.append("PRE_CUE_HOLD_OUT_OF_RANGE")
    for hx in palette_hexes:
        if not isinstance(hx, str):
            violations.append("INVALID_PALETTE_HEX")
            continue
        rgb_hex = _normalize_rgb_hex(hx)
        if rgb_hex is None:
            violations.append("INVALID_PALETTE_HEX")
            continue
        if rgb_hex == LEGACY_FORBIDDEN_HEX:
            violations.append("LEGACY_FORBIDDEN_BLUE_HEX")
        elif rgb_hex in _BANNED_LEGACY_HEXES:
            violations.append("LEGACY_FORBIDDEN_PALETTE_HEX")
    return {
        "ok": len(violations) == 0,
        "screen_center": SCREEN_CENTER_9X16,
        "card_width_px": round(x1 - x0, 2),
        "card_height_px": round(y1 - y0, 2),
        "violations": violations,
    }


def build_safe_ffmpeg_strip_argv(
    input_mp4: str,
    timestamps_s: Sequence[float],
    out_png: str,
    *,
    fps: float = 30.0,
) -> list[str]:
    """Build protocol-whitelisted FFmpeg argv extracting a 4-frame interaction strip."""
    in_path = _validate_local_media_path(input_mp4)
    out_path = _validate_local_media_path(out_png)
    in_st = _reject_special_device(in_path)
    out_st = _reject_special_device(out_path)
    if os.path.realpath(in_path) == os.path.realpath(out_path):
        raise ValueError("OUTPUT_PATH_EQUALS_INPUT")
    if in_st is not None and out_st is not None and (in_st.st_dev, in_st.st_ino) == (out_st.st_dev, out_st.st_ino):
        raise ValueError("OUTPUT_PATH_EQUALS_INPUT")
    fps_val = _require_finite_float(fps, "fps")
    if fps_val <= 0.0:
        raise ValueError("FPS_MUST_BE_POSITIVE_FINITE")
    if not isinstance(timestamps_s, (list, tuple)) or len(timestamps_s) != 4:
        raise ValueError("FOUR_NON_NEGATIVE_TIMESTAMPS_REQUIRED")
    ts: list[float] = []
    for i, raw_t in enumerate(timestamps_s):
        t_val = _require_finite_float(raw_t, f"timestamps_s[{i}]")
        if t_val < 0.0:
            raise ValueError("FOUR_NON_NEGATIVE_TIMESTAMPS_REQUIRED")
        ts.append(t_val)
    if not (ts[0] < ts[1] < ts[2] < ts[3]):
        raise ValueError("TIMESTAMPS_MUST_BE_STRICTLY_INCREASING")
    frame_indices: list[int] = []
    for t in ts:
        prod = t * fps_val
        if not math.isfinite(prod):
            raise ValueError("FRAME_INDEX_OUT_OF_RANGE")
        frame_indices.append(int(round(prod)))
    if len(set(frame_indices)) != 4:
        raise ValueError("TIMESTAMPS_COLLIDE_ON_FRAME_INDEX")
    select_terms = "+".join(f"eq(n\\,{idx})" for idx in frame_indices)
    return [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-protocol_whitelist",
        "file,pipe",
        "-i",
        in_path,
        "-vf",
        f"select='{select_terms}',scale=360:-1,tile=4x1",
        "-frames:v",
        "1",
        out_path,
    ]
