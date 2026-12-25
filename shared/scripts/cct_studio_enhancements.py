#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room Content & Motion Studio Enhancements for ChaosCut v4.2 (0 copied upstream lines).

Implements eight verified production subsystems distilled from the 14-plugin audit & HyperFrames v0.10.65:
1. Phrase-boundary breath-cut planner ("cut between phrases, never inside one") with bilateral-silence
   filler excision, atempo==1.0 lock, and [-10f..+10f] seam-strip QA windows (herk-edit-kit).
2. Equal-loudness + true-peak-limit-only per-line gain planner preventing -5 dB transient attenuation (herk-edit-kit).
3. Exact rational FPS (num/den) stitch validator & sub-frame rounding black-flash guard (OpenMontage spec, HyperFrames #10650).
4. SRT/ASS override tag sanitizer stripping {\\an8}/{\\pos(...)} + zero-width junk while keeping Arabic BiDi marks (HyperFrames #10558, instagram-agent-skill).
5. Speaker face-occlusion brief-overlap detector across per-frame overlay tracks (HyperFrames #10675).
6. 5-dimension Shorts candidate scorer (0-100, >=60 pass) + jerk-clamped EMA active-cursor 16:9->9:16 pan solver (claude-shorts).
7. Orthogonal BodyStyle x ThumbnailLayout x ThumbnailRenderStyle spec resolver with 0 master re-encode (stickman-video-director).
8. 3-wall headless Linux Chromium preflight & 127.0.0.1 Host-header DNS-rebinding preview guard (video-shotcraft, OpenMontage spec).
"""
from __future__ import annotations

from fractions import Fraction
import math
from pathlib import Path
import re
import sys
from typing import Any, Mapping, Sequence

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402

_ZERO_WIDTH_JUNK_RE = re.compile(r"[\u200B\u200C\u200D\u2060\uFEFF\u202A-\u202E\u2066-\u2069]")
_NON_WORD_TOKEN_RE = re.compile(r"[^\w\u0600-\u06FF]+")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")
_SHA256_HEX_RE = re.compile(r"[0-9a-f]{64}")
_PATH_SEP_RE = re.compile(r"[/\\]")
_FPS_INT_RE = re.compile(r"^[0-9]+$")
_FPS_DEC_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)?$")
_SHELL_META_RE = re.compile(r"[;&|`$<>()!*?\"'\n\r\t]")
_DEFAULT_FILLERS = frozenset({"um", "uh", "erm", "hmm"})
_ALLOWED_BROWSER_BASENAMES = frozenset(
    {
        "chrome",
        "chrome.exe",
        "chromium",
        "chromium.exe",
        "chromium-browser",
        "google-chrome",
        "google-chrome-stable",
        "chrome-headless-shell",
        "chrome-headless-shell.exe",
        "headless-shell",
        "headless-shell.exe",
    }
)
_MAX_FPS_STR_LEN = 64
_MAX_FPS_NUM = 10**9
_MAX_FPS_DENOM = 1_000_000


def _has_ctrl_chars(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def _as_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number, got {type(value).__name__}")
    try:
        out = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} overflows float: {value!r}") from exc
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return out


def _as_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    return value


def _validate_bbox(bbox: Sequence[Any], name: str) -> tuple[float, float, float, float]:
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        raise ValueError(f"{name} must be a 4-element bounding box")
    x0 = _as_finite_float(bbox[0], f"{name}[0]")
    y0 = _as_finite_float(bbox[1], f"{name}[1]")
    x1 = _as_finite_float(bbox[2], f"{name}[2]")
    y1 = _as_finite_float(bbox[3], f"{name}[3]")
    if x1 < x0 or y1 < y0:
        raise ValueError(f"{name} has inverted coordinates: {(x0, y0, x1, y1)!r}")
    return x0, y0, x1, y1


def plan_phrase_boundary_cuts(
    words: Sequence[Mapping[str, Any]],
    *,
    fps: int = 30,
    dead_air_threshold_s: float = 0.45,
    natural_beat_keep_s: float = 0.24,
    bilateral_filler_silence_s: float = 0.08,
    atempo: float = 1.0,
) -> dict[str, Any]:
    """Build phrase-boundary keep spans without cutting inside breath groups or speeding up voice."""
    atempo_val = _as_finite_float(atempo, "atempo")
    if abs(atempo_val - 1.0) > 1e-6:
        raise ValueError("Speech speedup (atempo != 1.0) is forbidden by phrase-boundary conform law")
    fps_val = _as_int(fps, "fps")
    if fps_val <= 0:
        raise ValueError(f"fps must be positive, got {fps_val}")
    dead_air = _as_finite_float(dead_air_threshold_s, "dead_air_threshold_s")
    beat_keep = _as_finite_float(natural_beat_keep_s, "natural_beat_keep_s")
    bilateral = _as_finite_float(bilateral_filler_silence_s, "bilateral_filler_silence_s")
    if dead_air < 0.0 or beat_keep < 0.0 or bilateral < 0.0:
        raise ValueError("Timing thresholds must be non-negative")
    if not words:
        return {"keep_spans": [], "excised_fillers": [], "seam_windows_frames": []}

    parsed_words: list[tuple[Mapping[str, Any], float, float]] = []
    for idx, w in enumerate(words):
        start_s = _as_finite_float(w["start"], f"words[{idx}].start")
        end_s = _as_finite_float(w["end"], f"words[{idx}].end")
        if start_s < 0.0 or end_s < start_s:
            raise ValueError(f"Invalid word span at index {idx}: start={start_s}, end={end_s}")
        parsed_words.append((w, start_s, end_s))

    filtered: list[tuple[float, float]] = []
    excised_fillers: list[str] = []
    n = len(parsed_words)
    for idx, (w, start_s, end_s) in enumerate(parsed_words):
        tok = _NON_WORD_TOKEN_RE.sub("", str(w.get("word") or "").lower())
        prev_end = parsed_words[idx - 1][2] if idx > 0 else max(0.0, start_s - 1.0)
        next_start = parsed_words[idx + 1][1] if idx + 1 < n else end_s + 1.0
        left_gap = start_s - prev_end
        right_gap = next_start - end_s
        is_explicit_filler = bool(w.get("is_filler")) or tok in _DEFAULT_FILLERS
        if is_explicit_filler and left_gap >= bilateral and right_gap >= bilateral:
            excised_fillers.append(tok or "<filler>")
            continue
        filtered.append((start_s, end_s))

    if not filtered:
        return {"keep_spans": [], "excised_fillers": excised_fillers, "seam_windows_frames": []}

    keep_spans: list[tuple[float, float]] = []
    cur_s, cur_e = filtered[0]
    half_pad = beat_keep * 0.5
    for ws, we in filtered[1:]:
        gap = ws - cur_e
        if gap > dead_air:
            pad = min(half_pad, gap * 0.5)
            keep_spans.append((round(cur_s, 4), round(cur_e + pad, 4)))
            cur_s = max(cur_e + pad, ws - pad)
            cur_e = we
        else:
            cur_e = max(cur_e, we)
    keep_spans.append((round(cur_s, 4), round(cur_e, 4)))

    seam_windows: list[tuple[int, int]] = []
    acc_frames = 0
    for s0, s1 in keep_spans[:-1]:
        acc_frames += max(1, int(round((s1 - s0) * fps_val)))
        seam_windows.append((max(0, acc_frames - 10), acc_frames + 10))

    return {
        "keep_spans": keep_spans,
        "excised_fillers": excised_fillers,
        "seam_windows_frames": seam_windows,
    }


def compute_line_gain_peak_limited(
    line_lufs: float,
    line_true_peak_dbtp: float,
    *,
    target_lufs: float | None = None,
    true_peak_ceiling_dbtp: float | None = None,
) -> dict[str, float | bool]:
    """Level voice line toward target LUFS while clamping strictly by true-peak ceiling (no peak-norm drop)."""
    if target_lufs is None:
        target_lufs = float(house_standards.get("loudness.integrated_lufs"))
    if true_peak_ceiling_dbtp is None:
        true_peak_ceiling_dbtp = float(house_standards.get("loudness.true_peak_max_dbtp"))
    lufs_val = _as_finite_float(line_lufs, "line_lufs")
    tp_val = _as_finite_float(line_true_peak_dbtp, "line_true_peak_dbtp")
    target_val = _as_finite_float(target_lufs, "target_lufs")
    ceil_val = _as_finite_float(true_peak_ceiling_dbtp, "true_peak_ceiling_dbtp")

    desired_gain_db = target_val - lufs_val
    max_safe_gain_db = ceil_val - tp_val
    applied_gain_db = min(desired_gain_db, max_safe_gain_db)
    limiter_reduction_db = max(0.0, desired_gain_db - max_safe_gain_db)
    return {
        "desired_gain_db": round(desired_gain_db, 3),
        "applied_gain_db": round(applied_gain_db, 3),
        "limiter_reduction_db": round(limiter_reduction_db, 3),
        "peak_limited": limiter_reduction_db > 1e-6,
    }


def _validate_fps_fraction(val: Fraction, raw: Any) -> Fraction:
    if val <= 0 or val.numerator > _MAX_FPS_NUM or val.denominator > _MAX_FPS_DENOM:
        raise ValueError(f"rational fps out of bounds: {raw!r}")
    return val


def parse_rational_fps(rate: str | tuple[int, int] | int | float) -> Fraction:
    """Parse '30000/1001' or (30000, 1001) into an exact Fraction without integer FPS rounding."""
    if isinstance(rate, bool):
        raise ValueError(f"invalid boolean fps: {rate!r}")
    if isinstance(rate, tuple):
        if len(rate) != 2:
            raise ValueError(f"invalid fps tuple: {rate!r}")
        num = _as_int(rate[0], "fps[0]")
        den = _as_int(rate[1], "fps[1]")
        if not (1 <= num <= _MAX_FPS_NUM) or not (1 <= den <= _MAX_FPS_DENOM):
            raise ValueError(f"invalid fps tuple: {rate!r}")
        return _validate_fps_fraction(Fraction(num, den), rate)
    if isinstance(rate, (int, float)):
        fval = _as_finite_float(rate, "fps")
        if fval <= 0.0 or fval > float(_MAX_FPS_NUM):
            raise ValueError(f"invalid scalar fps: {rate!r}")
        val = Fraction(fval).limit_denominator(_MAX_FPS_DENOM)
        return _validate_fps_fraction(val, rate)
    if not isinstance(rate, str):
        raise ValueError(f"unsupported fps type: {type(rate).__name__}")
    if not rate.isascii() or _has_ctrl_chars(rate):
        raise ValueError(f"invalid rational fps: {rate!r}")
    text = rate.strip()
    if not text or len(text) > _MAX_FPS_STR_LEN:
        raise ValueError(f"invalid rational fps: {rate!r}")
    if "/" in text:
        n_str, d_str = text.split("/", 1)
        n_s, d_s = n_str.strip(), d_str.strip()
        if not _FPS_INT_RE.fullmatch(n_s) or not _FPS_INT_RE.fullmatch(d_s):
            raise ValueError(f"invalid rational fps: {rate!r}")
        num, den = int(n_s), int(d_s)
        if not (1 <= num <= _MAX_FPS_NUM) or not (1 <= den <= _MAX_FPS_DENOM):
            raise ValueError(f"invalid rational fps: {rate!r}")
        return _validate_fps_fraction(Fraction(num, den), rate)
    if not _FPS_DEC_RE.fullmatch(text):
        raise ValueError(f"invalid scalar fps: {rate!r}")
    try:
        fval = float(text)
    except OverflowError as exc:
        raise ValueError(f"invalid scalar fps: {rate!r}") from exc
    if not math.isfinite(fval) or fval <= 0.0 or fval > float(_MAX_FPS_NUM):
        raise ValueError(f"invalid scalar fps: {rate!r}")
    val = Fraction(text)
    if val.denominator > _MAX_FPS_DENOM:
        val = val.limit_denominator(_MAX_FPS_DENOM)
    return _validate_fps_fraction(val, rate)


def verify_rational_fps_and_seam_continuity(
    clips: Sequence[Mapping[str, Any]],
    *,
    target_fps: str | tuple[int, int] = "30/1",
) -> dict[str, Any]:
    """Flag fractional-to-integer FPS coercion risk and sub-frame black-flash gaps between adjacent clips."""
    target = parse_rational_fps(target_fps)
    target_float = float(target)
    fps_mismatches: list[str] = []
    seam_black_flash_gaps: list[dict[str, Any]] = []
    prev_end_frame: int | None = None

    for idx, clip in enumerate(clips):
        cid = str(clip.get("id") or f"clip_{idx}")
        raw_fps = clip.get("fps")
        c_fps = parse_rational_fps(target_fps if raw_fps is None else raw_fps)
        if c_fps != target and not bool(clip.get("explicit_retime_verified")):
            fps_mismatches.append(f"{cid}:{c_fps.numerator}/{c_fps.denominator}!={target.numerator}/{target.denominator}")
        start_s = _as_finite_float(clip["start_s"], f"clips[{idx}].start_s")
        end_s = _as_finite_float(clip["end_s"], f"clips[{idx}].end_s")
        if start_s < 0.0 or end_s < start_s:
            raise ValueError(f"Invalid clip timing for {cid}: start_s={start_s}, end_s={end_s}")
        start_scaled = start_s * target_float + 1e-9
        end_scaled = end_s * target_float + 1e-9
        if not (math.isfinite(start_scaled) and math.isfinite(end_scaled)):
            raise ValueError(f"Clip timing overflows frame index for {cid}: start_s={start_s}, end_s={end_s}")
        start_f = int(math.floor(start_scaled))
        end_f = int(math.floor(end_scaled))
        if prev_end_frame is not None and start_f > prev_end_frame:
            seam_black_flash_gaps.append({"clip": cid, "gap_frames": start_f - prev_end_frame})
        prev_end_frame = end_f

    return {
        "ok": not fps_mismatches and not seam_black_flash_gaps,
        "target_fps": f"{target.numerator}/{target.denominator}",
        "fps_mismatches": fps_mismatches,
        "seam_black_flash_gaps": seam_black_flash_gaps,
    }


def _strip_ass_override_tags(text: str) -> str:
    """Single-line O(N) libass-faithful stripper for ASS override blocks (starts at '{\\', closes at first '}')."""
    if "{" not in text or "}" not in text or "\\" not in text:
        return text
    out: list[str] = []
    open_braces: list[int] = []
    in_ass_pos: int | None = None
    for ch in text:
        if ch in ("\r", "\n"):
            open_braces.clear()
            in_ass_pos = None
            out.append(ch)
        elif ch == "{":
            if in_ass_pos is None:
                open_braces.append(len(out))
            out.append(ch)
        elif ch == "\\":
            out.append(ch)
            if in_ass_pos is None and open_braces and open_braces[-1] == len(out) - 2:
                in_ass_pos = open_braces[-1]
        elif ch == "}":
            if in_ass_pos is not None:
                del out[in_ass_pos:]
                open_braces.pop()
                in_ass_pos = None
            elif open_braces:
                open_braces.pop()
                out.append(ch)
            else:
                out.append(ch)
        else:
            out.append(ch)
    return "".join(out)


def sanitize_srt_override_tags(caption_text: str) -> str:
    """Strip zero-width/BiDi-override junk then ASS/SRT override blocks while keeping Arabic BiDi marks."""
    if not isinstance(caption_text, str):
        raise TypeError(f"caption_text must be str, got {type(caption_text).__name__}")
    no_zw = _ZERO_WIDTH_JUNK_RE.sub("", caption_text)
    no_tags = _strip_ass_override_tags(no_zw)
    return _MULTI_SPACE_RE.sub(" ", no_tags).strip()


def _box_intersection_area(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ix0 = max(a[0], b[0])
    iy0 = max(a[1], b[1])
    ix1 = min(a[2], b[2])
    iy1 = min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    return (ix1 - ix0) * (iy1 - iy0)


def detect_speaker_face_occlusion(
    frame_samples: Sequence[Mapping[str, Any]],
    *,
    max_face_covered_ratio: float = 0.05,
) -> dict[str, Any]:
    """Catch cards, images, or B-roll overlays covering a speaker's face even briefly on screen."""
    max_ratio = _as_finite_float(max_face_covered_ratio, "max_face_covered_ratio")
    if max_ratio < 0.0 or max_ratio > 1.0:
        raise ValueError(f"max_face_covered_ratio must lie in [0.0, 1.0], got {max_ratio}")

    violations: list[dict[str, Any]] = []
    for idx, sample in enumerate(frame_samples):
        frame_idx = _as_int(sample["frame"], f"frame_samples[{idx}].frame")
        if frame_idx < 0:
            raise ValueError(f"frame must be non-negative, got {frame_idx}")
        face = sample.get("face_bbox")
        if not face:
            continue
        fx0, fy0, fx1, fy1 = _validate_bbox(face, f"frame_samples[{idx}].face_bbox")
        face_area = (fx1 - fx0) * (fy1 - fy0)
        if face_area <= 0.0:
            continue
        for ov_idx, ov in enumerate(sample.get("overlays") or ()):
            ob = ov.get("bbox")
            if not ob:
                continue
            ob_box = _validate_bbox(ob, f"frame_samples[{idx}].overlays[{ov_idx}].bbox")
            inter = _box_intersection_area((fx0, fy0, fx1, fy1), ob_box)
            ratio = inter / face_area
            if ratio > max_ratio:
                violations.append(
                    {
                        "frame": frame_idx,
                        "overlay_id": str(ov.get("id") or "overlay"),
                        "face_covered_ratio": round(ratio, 4),
                    }
                )
    return {"ok": not violations, "violations": violations}


def score_short_candidate_5d(
    *,
    hook_strength: float,
    standalone_coherence: float,
    stakes_intensity: float,
    value_density: float,
    payoff_closure: float,
    min_score: float = 60.0,
) -> dict[str, Any]:
    """5-dimension weighted narrative rubric (0..100, >= 60 pass) for long-form-to-Shorts triage."""
    named = (
        ("hook_strength", hook_strength),
        ("standalone_coherence", standalone_coherence),
        ("stakes_intensity", stakes_intensity),
        ("value_density", value_density),
        ("payoff_closure", payoff_closure),
    )
    vals = [_as_finite_float(v, k) for k, v in named]
    if any(d < 0.0 or d > 100.0 for d in vals):
        raise ValueError("All 5 rubric dimensions must lie in [0.0, 100.0]")
    min_s = _as_finite_float(min_score, "min_score")
    if min_s < 0.0 or min_s > 100.0:
        raise ValueError("min_score must lie in [0.0, 100.0]")
    weighted = (
        0.30 * vals[0]
        + 0.25 * vals[1]
        + 0.20 * vals[2]
        + 0.15 * vals[3]
        + 0.10 * vals[4]
    )
    score = round(weighted, 2)
    return {"score": score, "approved": score >= min_s}


def solve_cursor_pan_9x16(
    cursor_xs: Sequence[float],
    *,
    src_w: int = 1920,
    crop_w: int = 1080,
    ema_alpha: float = 0.18,
    max_step_px: float = 28.0,
) -> list[int]:
    """Smooth active-cursor X positions into a jerk-clamped 9:16 crop X0 track inside [0, src_w - crop_w]."""
    sw = _as_int(src_w, "src_w")
    cw = _as_int(crop_w, "crop_w")
    if sw <= 0 or cw <= 0 or cw > sw:
        raise ValueError(f"Invalid dimensions: src_w={sw}, crop_w={cw}")
    alpha = _as_finite_float(ema_alpha, "ema_alpha")
    if not (0.0 < alpha <= 1.0):
        raise ValueError(f"ema_alpha must lie in (0.0, 1.0], got {alpha}")
    step_cap = _as_finite_float(max_step_px, "max_step_px")
    if step_cap < 0.0:
        raise ValueError(f"max_step_px must be non-negative, got {step_cap}")
    if not cursor_xs:
        return []

    max_x0 = sw - cw
    half = cw * 0.5
    first_x = _as_finite_float(cursor_xs[0], "cursor_xs[0]")
    cur = min(float(max_x0), max(0.0, first_x - half))
    track: list[int] = [int(round(cur))]
    for idx, raw_x in enumerate(cursor_xs[1:], start=1):
        x_val = _as_finite_float(raw_x, f"cursor_xs[{idx}]")
        target = min(float(max_x0), max(0.0, x_val - half))
        ema_next = cur + alpha * (target - cur)
        delta = max(-step_cap, min(step_cap, ema_next - cur))
        cur = min(float(max_x0), max(0.0, cur + delta))
        track.append(int(round(cur)))
    return track


def resolve_orthogonal_thumbnail_spec(
    *,
    video_body_style: str,
    thumbnail_layout_id: str,
    thumbnail_render_style: str,
    approved_video_sha256: str,
) -> dict[str, Any]:
    """Decouple video body style x thumbnail layout x thumbnail render style without re-encoding video master."""
    for name, val in (
        ("video_body_style", video_body_style),
        ("thumbnail_layout_id", thumbnail_layout_id),
        ("thumbnail_render_style", thumbnail_render_style),
        ("approved_video_sha256", approved_video_sha256),
    ):
        if not isinstance(val, str):
            raise TypeError(f"{name} must be str, got {type(val).__name__}")
        if _has_ctrl_chars(val):
            raise ValueError(f"{name} contains forbidden control characters")
    body = video_body_style.strip()
    layout = thumbnail_layout_id.strip()
    render = thumbnail_render_style.strip()
    digest = approved_video_sha256.strip().lower()
    if not all((body, layout, render)):
        raise ValueError("All three orthogonal style matrix axes are required")
    if not _SHA256_HEX_RE.fullmatch(digest):
        raise ValueError("approved_video_sha256 must be a 64-hex SHA-256 digest")
    return {
        "schema": "style-matrix/v1",
        "matrix_code": f"{body}x{layout}x{render}",
        "reencode_video_master": False,
        "locked_video_sha256": digest,
    }


def _is_valid_browser_executable(browser_executable: str) -> bool:
    if (
        not browser_executable
        or not browser_executable.isascii()
        or _has_ctrl_chars(browser_executable)
        or browser_executable != browser_executable.strip()
        or browser_executable.startswith("-")
        or _SHELL_META_RE.search(browser_executable)
    ):
        return False
    parts = _PATH_SEP_RE.split(browser_executable)
    if any(p == ".." for p in parts):
        return False
    exe_base = parts[-1].lower()
    if not exe_base or exe_base.startswith("-"):
        return False
    return exe_base in _ALLOWED_BROWSER_BASENAMES


def preflight_headless_render_and_preview_host(
    *,
    cpu_cores: int,
    browser_executable: str,
    host_header: str,
    listen_port: int,
) -> dict[str, Any]:
    """3-wall headless Linux Chromium preflight + 127.0.0.1 DNS-rebinding Host-header check."""
    cores = _as_int(cpu_cores, "cpu_cores")
    if cores < 1:
        raise ValueError(f"cpu_cores must be >= 1, got {cores}")
    port = _as_int(listen_port, "listen_port")
    if not (1 <= port <= 65535):
        raise ValueError(f"listen_port must be in [1, 65535], got {port}")
    if not isinstance(browser_executable, str):
        raise TypeError("browser_executable must be str")
    if not isinstance(host_header, str):
        raise TypeError("host_header must be str")

    errors: list[str] = []
    if not _is_valid_browser_executable(browser_executable):
        errors.append("missing_local_headless_browser_executable")

    concurrency = 1 if cores <= 2 else min(4, max(1, cores // 2))
    valid_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    if not host_header.isascii() or _has_ctrl_chars(host_header) or host_header.lower() not in valid_hosts:
        errors.append(f"dns_rebinding_host_rejected:{host_header!r}")
    return {
        "ok": not errors,
        "recommended_concurrency": concurrency,
        "require_headless_shell": True,
        "errors": errors,
    }
