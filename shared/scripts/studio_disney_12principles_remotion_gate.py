# SPDX-License-Identifier: Apache-2.0
"""Deterministic Remotion 12-principles studio QA gate for ChaosCut.

Wave DMP (Slot 02/10: DMP-CUT-E1). Zero third-party dependencies. Caliber v2.1 compliant.
Reads ROG VRAM cap and motion damping/exit ranges from shared/house-standards.json via house_standards.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Sequence

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import house_standards  # noqa: E402

LEGACY_FORBIDDEN_HEX: str = "#" + "005596"
MAX_ROG_VRAM_MIB: int = int(house_standards.vram_limits()["guard_mib"])
CANONICAL_CENTER_XY: tuple[float, float] = (540.0, 960.0)
_HOUSE_SPRING_DAMPING = house_standards.get("motion.spring_damping_ratio_premium")
SPRING_DAMPING_RATIO_RANGE: tuple[float, float] = (float(_HOUSE_SPRING_DAMPING[0]), float(_HOUSE_SPRING_DAMPING[1]))
_HOUSE_EXIT_RATIO = house_standards.get("motion.exit_to_entrance_ratio")
ASYMMETRIC_EXIT_RATIO_RANGE: tuple[float, float] = (float(_HOUSE_EXIT_RATIO[0]), float(_HOUSE_EXIT_RATIO[1]))
COMPOSITOR_ONLY_PROPERTIES: frozenset[str] = frozenset({
    "transform",
    "opacity",
    "clip-path",
    "filter",
})
LAYOUT_THRASH_PROPERTIES: frozenset[str] = frozenset({
    "width",
    "height",
    "top",
    "left",
    "right",
    "bottom",
    "margin",
    "padding",
    "font-size",
})
MAX_STAGGER_ITEMS: int = 6
# UI chip stagger (40..70 ms, capped at 6 slots); distinct from caption word_stagger_ms in house-standards.json
STAGGER_MS_RANGE: tuple[float, float] = (40.0, 70.0)
SOLID_DRAWING_PERSPECTIVE_PX_RANGE: tuple[float, float] = (600.0, 1000.0)
SOLID_DRAWING_MAX_DARKENING_RATIO: float = 0.30
RTL_CAPTION_MAX_BOUNCE: float = 0.08

_NONDETERMINISTIC_RE = re.compile(
    r"(?:\b(?:Date\.now|Math\.random|performance\.now|crypto\.getRandomValues)\s*\(|\bnew\s+Date\s*\(|\bMath\s*\[\s*['\"]random['\"]\s*\])"
)


def _is_finite(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    try:
        return math.isfinite(float(val))
    except OverflowError:
        return False


def _reject_non_finite_json(constant: str) -> None:
    raise ValueError(f"non_finite_json_constant:{constant}")


def evaluate_remotion_motion_gate(
    frame: int,
    fps: int = 30,
    expression: str = "",
    scale_x: float = 1.0,
    scale_y: float = 1.0,
    is_caption_or_subtitle: bool = False,
    is_rare_hero: bool = False,
    anticipation_ms: float = 0.0,
    anticipation_scale: float = 1.0,
    child_damping_ratio: float = 0.78,
    child_overshoot_ratio: float = 0.02,
    secondary_amplitude: float = 0.20,
    primary_amplitude: float = 1.0,
    stage_center_xy: tuple[float, float] | None = None,
    scrim_opacity: float = 0.45,
    palette_hexes: Sequence[str] = (),
    rog_vram_mib: int = 3200,
    *,
    canvas_size: tuple[float, float] = (1080.0, 1920.0),
    animated_properties: Sequence[str] | None = None,
    stagger_ms: float | None = None,
    stagger_item_count: int | None = None,
    animation_fill_mode: str | None = None,
    perspective_px: float | None = None,
    receding_darkening_ratio: float | None = None,
    enter_ms: float | None = None,
    exit_ms: float | None = None,
    rtl_caption_bounce: float | None = None,
) -> dict[str, Any]:
    """Evaluate a Remotion frame against deterministic Disney 12-principle studio gates."""
    violations: list[str] = []

    if isinstance(frame, bool) or not isinstance(frame, int) or frame < 0:
        violations.append("INVALID_FRAME")
    if isinstance(fps, bool) or not isinstance(fps, int) or fps <= 0:
        violations.append("INVALID_FPS")
        time_s = 0.0
    else:
        time_s = frame / float(fps) if isinstance(frame, int) and not isinstance(frame, bool) and frame >= 0 else 0.0

    if not isinstance(expression, str) or (expression and _NONDETERMINISTIC_RE.search(expression)):
        violations.append("NON_DETERMINISTIC_EXPRESSION_FORBIDDEN")

    if not (_is_finite(scale_x) and _is_finite(scale_y)) or scale_x <= 0.0 or scale_y <= 0.0:
        violations.append("VOLUME_CONSERVATION_VIOLATION")
    elif is_caption_or_subtitle and (abs(scale_x - 1.0) > 1e-6 or abs(scale_y - 1.0) > 1e-6):
        violations.append("CAPTION_OR_SUBTITLE_SQUASH_FORBIDDEN")
    elif abs(scale_x * scale_y - 1.0) > 0.04:
        violations.append("VOLUME_CONSERVATION_VIOLATION")

    if is_rare_hero:
        if not _is_finite(anticipation_ms) or not (80.0 <= anticipation_ms <= 120.0):
            violations.append("ANTICIPATION_WINDOW_OUT_OF_RANGE")
        if not _is_finite(anticipation_scale) or anticipation_scale < 0.95 or anticipation_scale > 1.0:
            violations.append("ANTICIPATION_SCALE_TOO_SMALL")

    if not _is_finite(child_damping_ratio) or not (
        SPRING_DAMPING_RATIO_RANGE[0] <= child_damping_ratio <= SPRING_DAMPING_RATIO_RANGE[1]
    ):
        violations.append("FOLLOW_THROUGH_DAMPING_OUT_OF_RANGE")
    if not _is_finite(child_overshoot_ratio) or child_overshoot_ratio < 0.0 or child_overshoot_ratio >= 0.04:
        violations.append("FOLLOW_THROUGH_OVERSHOOT_EXCEEDED")

    if (
        not (_is_finite(primary_amplitude) and _is_finite(secondary_amplitude))
        or float(primary_amplitude) < 0.0
        or float(secondary_amplitude) < 0.0
        or float(secondary_amplitude) > (float(primary_amplitude) / 3.0) + 1e-9
    ):
        violations.append("SECONDARY_ACTION_AMPLITUDE_EXCEEDED")

    if (
        not isinstance(canvas_size, (tuple, list))
        or len(canvas_size) != 2
        or not (_is_finite(canvas_size[0]) and _is_finite(canvas_size[1]))
        or float(canvas_size[0]) <= 0.0
        or float(canvas_size[1]) <= 0.0
    ):
        violations.append("STAGE_CENTER_OFF_AXIS")
    else:
        expected_center = (
            CANONICAL_CENTER_XY
            if (float(canvas_size[0]), float(canvas_size[1])) == (1080.0, 1920.0)
            else (float(canvas_size[0]) / 2.0, float(canvas_size[1]) / 2.0)
        )
        actual_center = expected_center if stage_center_xy is None else stage_center_xy
        if (
            not isinstance(actual_center, (tuple, list))
            or len(actual_center) != 2
            or not (_is_finite(actual_center[0]) and _is_finite(actual_center[1]))
            or abs(float(actual_center[0]) - expected_center[0]) > 1e-3
            or abs(float(actual_center[1]) - expected_center[1]) > 1e-3
        ):
            violations.append("STAGE_CENTER_OFF_AXIS")

    if not _is_finite(scrim_opacity) or not (0.40 <= scrim_opacity <= 0.50):
        violations.append("STAGING_SCRIM_OUT_OF_RANGE")

    if isinstance(palette_hexes, (str, bytes, bytearray)) or not isinstance(palette_hexes, Sequence):
        violations.append("LEGACY_FORBIDDEN_BLUE_HEX")
    else:
        for hex_val in palette_hexes:
            if not isinstance(hex_val, str) or hex_val.strip().lower() == LEGACY_FORBIDDEN_HEX.lower():
                violations.append("LEGACY_FORBIDDEN_BLUE_HEX")
                break

    if isinstance(rog_vram_mib, bool) or not isinstance(rog_vram_mib, int) or rog_vram_mib < 0 or rog_vram_mib > MAX_ROG_VRAM_MIB:
        violations.append("ROG_VRAM_CAP_EXCEEDED")

    if animated_properties is not None:
        if isinstance(animated_properties, (str, bytes, bytearray)) or not isinstance(animated_properties, Sequence):
            violations.append("NON_COMPOSITOR_PROPERTY_FORBIDDEN")
        else:
            norm_props = [p.strip().lower() for p in animated_properties if isinstance(p, str)]
            bad_props = [
                p for p in norm_props
                if p in LAYOUT_THRASH_PROPERTIES or p not in COMPOSITOR_ONLY_PROPERTIES
            ]
            if len(norm_props) != len(animated_properties) or bad_props:
                violations.append("NON_COMPOSITOR_PROPERTY_FORBIDDEN")

    if stagger_ms is not None:
        if not _is_finite(stagger_ms) or not (STAGGER_MS_RANGE[0] <= float(stagger_ms) <= STAGGER_MS_RANGE[1]):
            violations.append("STAGGER_DELAY_OUT_OF_RANGE")
    if stagger_item_count is not None:
        if isinstance(stagger_item_count, bool) or not isinstance(stagger_item_count, int) or stagger_item_count < 1 or stagger_item_count > MAX_STAGGER_ITEMS:
            violations.append("STAGGER_ITEM_CAP_EXCEEDED")
    if animation_fill_mode is not None:
        if not isinstance(animation_fill_mode, str) or animation_fill_mode.strip().lower() != "both":
            violations.append("STAGGER_FILL_MODE_NOT_BOTH")

    if perspective_px is not None:
        if not _is_finite(perspective_px) or not (
            SOLID_DRAWING_PERSPECTIVE_PX_RANGE[0] <= float(perspective_px) <= SOLID_DRAWING_PERSPECTIVE_PX_RANGE[1]
        ):
            violations.append("SOLID_DRAWING_PERSPECTIVE_OUT_OF_RANGE")
    if receding_darkening_ratio is not None:
        if not _is_finite(receding_darkening_ratio) or not (0.0 <= float(receding_darkening_ratio) <= SOLID_DRAWING_MAX_DARKENING_RATIO):
            violations.append("SOLID_DRAWING_DARKENING_EXCEEDED")

    if enter_ms is not None or exit_ms is not None:
        if not (_is_finite(enter_ms) and _is_finite(exit_ms)) or float(enter_ms) <= 0.0 or float(exit_ms) <= 0.0:
            violations.append("ASYMMETRIC_EXIT_RATIO_OUT_OF_RANGE")
        else:
            ratio = float(exit_ms) / float(enter_ms)
            if not (ASYMMETRIC_EXIT_RATIO_RANGE[0] - 1e-9 <= ratio <= ASYMMETRIC_EXIT_RATIO_RANGE[1] + 1e-9):
                violations.append("ASYMMETRIC_EXIT_RATIO_OUT_OF_RANGE")

    if rtl_caption_bounce is not None:
        if not _is_finite(rtl_caption_bounce) or float(rtl_caption_bounce) < 0.0 or float(rtl_caption_bounce) > RTL_CAPTION_MAX_BOUNCE + 1e-9:
            violations.append("RTL_CAPTION_BOUNCE_EXCEEDED")

    return {
        "ok": len(violations) == 0,
        "time_s": round(time_s, 6),
        "violations": violations,
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ChaosCut Wave DMP Remotion 12-principles motion QA gate.")
    ap.add_argument("--spec-json", required=True, help="JSON object with evaluate_remotion_motion_gate arguments")
    args = ap.parse_args(argv)
    try:
        payload = json.loads(args.spec_json, parse_constant=_reject_non_finite_json)
        if not isinstance(payload, dict):
            raise ValueError("spec_json_must_be_object")
        if "stage_center_xy" in payload and isinstance(payload["stage_center_xy"], list):
            payload["stage_center_xy"] = tuple(payload["stage_center_xy"])
        if "canvas_size" in payload and isinstance(payload["canvas_size"], list):
            payload["canvas_size"] = tuple(payload["canvas_size"])
        if "palette_hexes" in payload and isinstance(payload["palette_hexes"], list):
            payload["palette_hexes"] = tuple(payload["palette_hexes"])
        res = evaluate_remotion_motion_gate(**payload)
    except (ValueError, TypeError, OverflowError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True, allow_nan=False), file=sys.stderr)
        return 2
    print(json.dumps(res, sort_keys=True, allow_nan=False))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
