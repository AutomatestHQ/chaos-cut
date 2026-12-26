#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Frame-deterministic 30/60fps 4-Act + 3-Layer choreographer, caption hold lock, and Lottie preflight.

Provenance: Clean-room Chaos Cut Formula v9.3 reconciliation of 4-Act narrative motion
against 30/60fps passive video readability, canonical (540.0, 960.0) stage geometry from
shared/house-standards.json, and static dotLottie/Lottie export constraints. Zero copied upstream lines.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
import sys
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402

_STAGE_CFG = house_standards.get("framing.screen_center_1080x1920")
STAGE_CENTER: tuple[float, float] = (
    float(_STAGE_CFG["target_cx_px"]),
    float(_STAGE_CFG["target_cy_px"]),
)
SAFE_X_BOUNDS: tuple[float, float] = (
    float(_STAGE_CFG["stage_x_bounds_px"][0]),
    float(_STAGE_CFG["stage_x_bounds_px"][1]),
)
SAFE_Y_BOUNDS: tuple[float, float] = (
    float(_STAGE_CFG["body_y_bounds_px"][0]),
    float(_STAGE_CFG["body_y_bounds_px"][1]),
)
COMPANION_CLEARANCE_MAX_X: float = float(_STAGE_CFG["pixel_companion_left_content_max_x_px"])
MAX_ONE_THIRD_STAGE_DX: float = (SAFE_X_BOUNDS[1] - SAFE_X_BOUNDS[0]) / 3.0
MAX_ONE_THIRD_STAGE_DY: float = (SAFE_Y_BOUNDS[1] - SAFE_Y_BOUNDS[0]) / 3.0
MIN_CLAUSE_HOLD_SECONDS = 0.40
MAX_ACTIVE_NON_AMBIENT = 3


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_finite_real(val: Any) -> bool:
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        return False
    try:
        return math.isfinite(float(val))
    except OverflowError:
        return False


@dataclass(frozen=True)
class FourActSchedule:
    fps: int
    start_frame: int
    total_frames: int
    anticipation_frames: int
    action_frames: int
    reaction_frames: int
    resolution_frames: int
    secondary_offset_frames: int
    ambient_counter_ratio: float


def compile_4act_beat_schedule(
    *,
    start_frame: int,
    total_frames: int,
    fps: int = 30,
) -> FourActSchedule:
    """Compile frame-exact 4-Act timing with automatic <150ms anticipation skip and frame conservation."""
    if not _is_strict_int(fps) or fps not in (24, 30, 60):
        raise ValueError(f"Unsupported composition fps: {fps}")
    if not _is_strict_int(start_frame) or not _is_strict_int(total_frames) or start_frame < 0 or total_frames < 2:
        raise ValueError("start_frame must be int >= 0 and total_frames must be int >= 2")

    if (total_frames / float(fps)) < 0.15:
        act1 = 0
        act2 = max(1, int(round(total_frames * 0.50)))
        act3 = int(round(total_frames * 0.20))
        act4 = total_frames - act2 - act3
    else:
        act1 = max(1, int(round(total_frames * 0.15)))
        act2 = max(1, int(round(total_frames * 0.40)))
        act3 = max(1, int(round(total_frames * 0.15)))
        act4 = total_frames - act1 - act2 - act3

    if act4 < 0:
        act3 = max(0, act3 + act4)
        act4 = total_frames - act1 - act2 - act3
    secondary_offset = max(1, int(round(0.07 * fps)))

    return FourActSchedule(
        fps=fps,
        start_frame=start_frame,
        total_frames=total_frames,
        anticipation_frames=act1,
        action_frames=act2,
        reaction_frames=act3,
        resolution_frames=act4,
        secondary_offset_frames=secondary_offset,
        ambient_counter_ratio=-0.25,
    )


_COMMENT_OR_STR_RE = re.compile(
    r"""("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)|/\*.*?\*/|//[^\n]*""",
    re.S,
)


def _strip_js_comments(src: str) -> str:
    return _COMMENT_OR_STR_RE.sub(lambda m: m.group(1) if m.group(1) is not None else " ", src)


_BANNED_REMOTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"\bMath\s*(?:\?\.\s*|\.\s*)random\s*(?:\?\.\s*)?\("
            r"|\bMath\s*\[\s*['\"`]random['\"`]\s*\]\s*(?:\?\.\s*)?\("
        ),
        "NONDETERMINISTIC_MATH_RANDOM",
    ),
    (
        re.compile(
            r"\bDate\s*(?:\?\.\s*|\.\s*)now\s*(?:\?\.\s*)?\("
            r"|\bDate\s*\[\s*['\"`]now['\"`]\s*\]\s*(?:\?\.\s*)?\("
            r"|\bnew\s+Date\b|(?<![.\w])Date\s*(?:\?\.\s*)?\("
            r"|\bperformance\s*(?:\?\.\s*|\.\s*)now\s*(?:\?\.\s*)?\("
        ),
        "NONDETERMINISTIC_WALL_CLOCK",
    ),
    (re.compile(r"\brequestAnimationFrame\s*(?:\?\.\s*)?\("), "NONDETERMINISTIC_RAF_LOOP"),
    (
        re.compile(
            r"(?:['\"`]?)\b(?:transitionDuration|transitionProperty|WebkitTransition|transition-duration|transition-property)\b(?:['\"`]?)\s*:"
            r"|\.style\.transition\s*="
        ),
        "CSS_TRANSITION_FLICKER_IN_REMOTION",
    ),
)
_CSS_TRANSITION_PROP_RE = re.compile(r"(?:['\"`]?)\btransition\b(?:['\"`]?)\s*:\s*([^,;}\n]+)")


def validate_video_vs_ui_reconciliation(
    *,
    fps: int,
    clause_hold_frames: int,
    caption_jitter_px_during_hold: float,
    card_bbox: tuple[float, float, float, float],
    travel_dx: float,
    travel_dy: float,
    active_non_ambient_count: int,
    companion_present: bool = True,
    component_source: str = "",
) -> list[str]:
    """Validate passive-video readability holds, [144, 936] x [339, 1581] clamp, and full-column x<=772 companion clearance."""
    if not isinstance(component_source, str):
        raise ValueError("component_source must be a string")
    if not _is_strict_int(fps) or fps not in (24, 30, 60):
        raise ValueError(f"Unsupported composition fps: {fps}")
    if not _is_strict_int(clause_hold_frames) or clause_hold_frames < 0:
        raise ValueError("clause_hold_frames must be a non-negative int")
    if not _is_strict_int(active_non_ambient_count) or active_non_ambient_count < 0:
        raise ValueError("active_non_ambient_count must be a non-negative int")
    if not all(_is_finite_real(v) for v in (caption_jitter_px_during_hold, travel_dx, travel_dy)):
        raise ValueError("caption_jitter_px_during_hold, travel_dx, and travel_dy must be finite numbers")

    violations: list[str] = []
    min_hold = int(round(MIN_CLAUSE_HOLD_SECONDS * fps))
    if clause_hold_frames < min_hold:
        violations.append("INSUFFICIENT_READABLE_CLAUSE_HOLD")
    if abs(caption_jitter_px_during_hold) > 0.0:
        violations.append("CAPTION_HOLD_TRANSLATION_FORBIDDEN")

    if not isinstance(card_bbox, (tuple, list)) or len(card_bbox) != 4 or not all(_is_finite_real(v) for v in card_bbox):
        violations.append("INVALID_CARD_BBOX")
    else:
        x0, y0, x1, y1 = (float(v) for v in card_bbox)
        if x1 <= x0 or y1 <= y0:
            violations.append("INVALID_CARD_BBOX")
        elif x0 < SAFE_X_BOUNDS[0] or x1 > SAFE_X_BOUNDS[1] or y0 < SAFE_Y_BOUNDS[0] or y1 > SAFE_Y_BOUNDS[1]:
            violations.append("SAFE_STAGE_MARGIN_BREACH")
        # Deliberate full-column x <= 772 lock when companion is active (Wave LMD contract).
        if companion_present and x1 > COMPANION_CLEARANCE_MAX_X:
            violations.append("COMPANION_SAFE_BOX_COLLISION")

    if abs(travel_dx) > MAX_ONE_THIRD_STAGE_DX or abs(travel_dy) > MAX_ONE_THIRD_STAGE_DY:
        violations.append("ONE_THIRD_STAGE_TRAVEL_EXCEEDED")
    if active_non_ambient_count > MAX_ACTIVE_NON_AMBIENT:
        violations.append("ATTENTION_BUDGET_EXCEEDED")

    cleaned_src = _strip_js_comments(component_source)
    seen: set[str] = set(violations)
    for pat, code in _BANNED_REMOTION_PATTERNS:
        if code not in seen and pat.search(cleaned_src):
            violations.append(code)
            seen.add(code)
    if "CSS_TRANSITION_FLICKER_IN_REMOTION" not in seen:
        for m in _CSS_TRANSITION_PROP_RE.finditer(cleaned_src):
            val = re.sub(r"\s*!important\s*$", "", m.group(1).strip().strip("'\"`").strip(), flags=re.I)
            if val.lower() not in ("none", "undefined"):
                violations.append("CSS_TRANSITION_FLICKER_IN_REMOTION")
                break
    return violations


def _scan_lottie_payload(node: Any) -> tuple[bool, bool, bool]:
    """Iteratively inspect Lottie JSON for CWE-95 expressions ('x'/'$bm_rt'), merge paths ('ty':'mm'), and invalid JSON."""
    has_expr = False
    has_merge = False
    if isinstance(node, (bytes, bytearray)):
        node = node.decode("utf-8", errors="replace")
    if isinstance(node, str):
        if "$bm_rt" in node:
            has_expr = True
        try:
            node = json.loads(node)
        except json.JSONDecodeError:
            return (has_expr, False, True)
    visited: set[int] = set()
    stack: list[Any] = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, Mapping):
            cid = id(cur)
            if cid in visited:
                continue
            visited.add(cid)
            if cur.get("ty") == "mm":
                has_merge = True
            for k, v in cur.items():
                if k == "x" and isinstance(v, str) and v.strip():
                    has_expr = True
                elif isinstance(v, str) and "$bm_rt" in v:
                    has_expr = True
                elif isinstance(v, (Mapping, list, tuple)):
                    stack.append(v)
        elif isinstance(cur, (list, tuple)):
            cid = id(cur)
            if cid in visited:
                continue
            visited.add(cid)
            for item in cur:
                if isinstance(item, str) and "$bm_rt" in item:
                    has_expr = True
                elif isinstance(item, (Mapping, list, tuple)):
                    stack.append(item)
        if has_expr and has_merge:
            break
    return (has_expr, has_merge, False)


def preflight_vector_lottie_export(scene_spec: Mapping[str, Any]) -> list[str]:
    """Detect SVG/Creator/CWE-95 constructs known to break Lottie JSON and dotLottie v2 exports."""
    if not isinstance(scene_spec, Mapping):
        raise ValueError(f"scene_spec must be a mapping, got {type(scene_spec).__name__}")
    blockers: list[str] = []
    flag_map = (
        ("repeating_gradient", "LOTTIE_REPEATING_GRADIENT_UNSUPPORTED"),
        ("transformed_svg_gradient", "LOTTIE_TRANSFORMED_SVG_GRADIENT_UNSUPPORTED"),
        ("animated_alpha_color", "LOTTIE_ANIMATED_TRANSPARENT_COLOR_UNSUPPORTED"),
        ("boolean_path_op", "LOTTIE_BOOLEAN_PATH_OP_UNSUPPORTED"),
        ("woff_font", "LOTTIE_WOFF_FONT_UNSUPPORTED"),
        ("nested_layer_mask", "LOTTIE_NON_COMPOSITION_MASK_UNSUPPORTED"),
        ("unbaked_expression", "LOTTIE_UNBAKED_EXPRESSION_FORBIDDEN"),
    )
    for key, code in flag_map:
        if key in scene_spec:
            val = scene_spec[key]
            if not isinstance(val, bool):
                raise ValueError(f"{key} must be a bool, got {type(val).__name__}")
            if val:
                blockers.append(code)
    for key in ("run_expressions", "has_expression"):
        if key in scene_spec and not isinstance(scene_spec[key], bool):
            raise ValueError(f"{key} must be a bool, got {type(scene_spec[key]).__name__}")
    has_expr, has_merge, invalid_json = _scan_lottie_payload(scene_spec.get("lottie_json"))
    if invalid_json:
        blockers.append("LOTTIE_INVALID_JSON")
    if has_merge and "LOTTIE_BOOLEAN_PATH_OP_UNSUPPORTED" not in blockers:
        blockers.append("LOTTIE_BOOLEAN_PATH_OP_UNSUPPORTED")
    if bool(scene_spec.get("run_expressions")) or bool(scene_spec.get("has_expression")) or has_expr:
        blockers.append("LOTTIE_EXPRESSION_CWE95_FORBIDDEN")
    return blockers
