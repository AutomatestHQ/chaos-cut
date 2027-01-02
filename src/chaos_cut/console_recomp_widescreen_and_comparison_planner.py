# SPDX-License-Identifier: Apache-2.0
"""CPU-only widescreen and TIM2 HD-texture comparison planner for console recompilation."""
from __future__ import annotations

import html
import json
import math
from pathlib import Path
import re
from typing import Any

CLOUD_VM_VRAM_MIB = 0
SUPPORTED_FPS = (30, 60)

SOURCE_GEOMETRIES: dict[str, tuple[int, int]] = {
    "NTSC": (640, 448),
    "PAL": (640, 512),
}

LANDSCAPE_CANVAS = (1920, 1080)
LANDSCAPE_SAFE_BOX = (64, 48, 1856, 984)

VERTICAL_CANVAS = (1080, 1920)
VERTICAL_CENTER = (540.0, 960.0)
VERTICAL_SAFE_BOX = (72, 339, 1008, 1581)
VERTICAL_LOWER_ROW_MAX_X = 772


def _load_house_loudness() -> tuple[float, float]:
    hs_path = Path(__file__).resolve().parents[2] / "shared" / "house-standards.json"
    if hs_path.is_file():
        doc = json.loads(hs_path.read_text(encoding="utf-8"))
        loud = doc["loudness"]
        return float(loud["integrated_lufs"]), float(loud["true_peak_max_dbtp"])
    import house_standards  # type: ignore[import-not-found]

    return (
        float(house_standards.get("loudness.integrated_lufs")),
        float(house_standards.get("loudness.true_peak_max_dbtp")),
    )


HOUSE_LUFS_TARGET, HOUSE_TRUE_PEAK_MAX_DBTP = _load_house_loudness()
HOUSE_LUFS_TOLERANCE = 0.5

BANNED_WALL_CLOCK_LIBS = ("gsap", "animejs", "typed.js")
DISALLOWED_INPUT_EXTS = (".rom", ".iso", ".bios", ".bin", ".elf", ".irx", ".chd", ".cso")
ALLOWED_PROTOCOLS = frozenset({"file", "pipe"})


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _has_safe_protocol_whitelist(ffmpeg_args: list[str]) -> bool:
    tokens: list[str] = []
    for arg in ffmpeg_args:
        tokens.extend(str(arg).split())
    first_input_idx = next((i for i, tok in enumerate(tokens) if tok == "-i"), None)
    found_before_input = False
    found_any = False
    for idx, tok in enumerate(tokens):
        if tok == "-protocol_whitelist":
            found_any = True
            if idx + 1 >= len(tokens):
                return False
            protos = {p.strip().lower() for p in tokens[idx + 1].split(",") if p.strip()}
            if not protos or "file" not in protos or not protos.issubset(ALLOWED_PROTOCOLS):
                return False
            if first_input_idx is None or idx < first_input_idx:
                found_before_input = True
    return found_any and found_before_input


def _validate_inputs(
    region: str,
    fps: int,
    duration_seconds: int,
    input_paths: list[str],
    libraries: list[str],
    ffmpeg_args: list[str],
    audio_metrics: dict[str, Any],
) -> list[str]:
    errors: list[str] = []
    if region.upper() not in SOURCE_GEOMETRIES:
        errors.append(f"unsupported_region:{region}")
    if not _is_strict_int(fps) or fps not in SUPPORTED_FPS:
        errors.append(f"unsupported_fps:{fps}")
    if not _is_strict_int(duration_seconds) or duration_seconds <= 0:
        errors.append(f"invalid_duration_seconds:{duration_seconds}")

    for p in input_paths:
        lower = str(p).lower()
        if any(lower.endswith(ext) for ext in DISALLOWED_INPUT_EXTS):
            errors.append(f"blocked_copyrighted_input:{p}")

    for lib in libraries:
        norm = str(lib).strip().lower()
        if any(banned in norm for banned in BANNED_WALL_CLOCK_LIBS):
            errors.append(f"banned_wall_clock_lib:{lib}")

    if not _has_safe_protocol_whitelist(ffmpeg_args):
        errors.append("missing_protocol_whitelist_file")

    raw_lufs = audio_metrics.get("integrated_lufs", 0.0)
    raw_tp = audio_metrics.get("true_peak_dbtp", 0.0)
    alimiter_level = audio_metrics.get("alimiter_level")

    if isinstance(raw_lufs, bool) or not math.isfinite(float(raw_lufs)):
        errors.append("loudness_out_of_house_range")
    elif abs(float(raw_lufs) - HOUSE_LUFS_TARGET) > HOUSE_LUFS_TOLERANCE:
        errors.append("loudness_out_of_house_range")

    if isinstance(raw_tp, bool) or not math.isfinite(float(raw_tp)):
        errors.append("true_peak_exceeds_limit")
    elif float(raw_tp) > HOUSE_TRUE_PEAK_MAX_DBTP:
        errors.append("true_peak_exceeds_limit")

    if not _is_strict_int(alimiter_level) or alimiter_level != 0:
        errors.append("alimiter_level_must_be_zero")

    return errors


def _escape_callouts(callouts: list[str]) -> list[str]:
    return [html.escape(str(item), quote=True) for item in callouts]


def _build_split_wipe_keyframes(total_frames: int, fps: int) -> list[dict[str, Any]]:
    if total_frames < 2:
        raise ValueError("total_frames must be >= 2")
    keyframes: list[dict[str, Any]] = []
    for frame in (0, total_frames // 2, total_frames - 1):
        ratio = round(frame / float(total_frames - 1), 6)
        keyframes.append(
            {
                "frame": frame,
                "timestamp_s": round(frame / float(fps), 6),
                "wipe_ratio": ratio,
            }
        )
    return keyframes


def plan_comparison_render(
    *,
    region: str,
    fps: int,
    duration_seconds: int,
    aspect_mode: str,
    input_paths: list[str],
    libraries: list[str],
    ffmpeg_args: list[str],
    audio_metrics: dict[str, Any],
    callouts: list[str],
    lower_row_max_x: int = VERTICAL_LOWER_ROW_MAX_X,
    comparison_kind: str = "tim2_hd_texture_before_after",
) -> dict[str, Any]:
    """Plan a frame-deterministic CPU-only comparison render for 16:9 or 9:16."""
    errors = _validate_inputs(region, fps, duration_seconds, input_paths, libraries, ffmpeg_args, audio_metrics)

    src_w, src_h = SOURCE_GEOMETRIES.get(region.upper(), (640, 448))
    mode = aspect_mode.strip()

    if mode == "16:9":
        canvas = LANDSCAPE_CANVAS
        safe_box = LANDSCAPE_SAFE_BOX
        center = (canvas[0] / 2.0, canvas[1] / 2.0)
    elif mode == "9:16":
        canvas = VERTICAL_CANVAS
        safe_box = VERTICAL_SAFE_BOX
        center = VERTICAL_CENTER
        if not _is_strict_int(lower_row_max_x) or lower_row_max_x > VERTICAL_LOWER_ROW_MAX_X:
            errors.append("vertical_lower_row_max_x_exceeded")
    else:
        errors.append(f"unsupported_aspect_mode:{mode}")
        canvas = (0, 0)
        safe_box = (0, 0, 0, 0)
        center = (0.0, 0.0)

    valid_fps = not isinstance(fps, bool) and fps in SUPPORTED_FPS
    valid_dur = not isinstance(duration_seconds, bool) and isinstance(duration_seconds, int) and duration_seconds > 0
    total_frames = max(2, int(duration_seconds) * int(fps)) if (valid_fps and valid_dur) else 2
    keyframes = _build_split_wipe_keyframes(total_frames, fps) if valid_fps else []
    escaped_callouts = _escape_callouts(callouts)

    # Ensure no raw script tags survive in escaped callouts.
    for text in escaped_callouts:
        if re.search(r"<script", text, re.IGNORECASE):
            errors.append("unescaped_script_in_callout")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "vram_budget_mib": CLOUD_VM_VRAM_MIB,
        "compute_mode": "cpu_only_cloud_vm",
        "comparison_kind": comparison_kind,
        "region": region.upper(),
        "source_resolution": {"width": src_w, "height": src_h},
        "aspect_mode": mode,
        "canvas": {"width": canvas[0], "height": canvas[1]},
        "center": {"x": center[0], "y": center[1]},
        "safe_box": {
            "x_min": safe_box[0],
            "y_min": safe_box[1],
            "x_max": safe_box[2],
            "y_max": safe_box[3],
        },
        "fps": fps,
        "frame_deterministic": True,
        "total_frames": total_frames,
        "split_wipe_keyframes": keyframes,
        "escaped_callouts": escaped_callouts,
        "audio_house_target": {
            "integrated_lufs": HOUSE_LUFS_TARGET,
            "tolerance_lufs": HOUSE_LUFS_TOLERANCE,
            "true_peak_max_dbtp": HOUSE_TRUE_PEAK_MAX_DBTP,
            "alimiter_level": 0,
        },
    }
