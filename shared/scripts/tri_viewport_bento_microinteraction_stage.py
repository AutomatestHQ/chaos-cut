# SPDX-License-Identifier: MIT
"""Tri-Viewport Bento Micro-Interaction Stage Compiler & Scripted Cursor Choreographer."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys
from typing import Sequence

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import _cut3_hardening as _h  # noqa: E402

_HOUSE_LOUDNESS = _h.load_house_loudness_defaults()
HOUSE_TARGET_LUFS = _HOUSE_LOUDNESS["integrated_lufs"]
HOUSE_TRUE_PEAK_MAX_DBTP = _HOUSE_LOUDNESS["true_peak_max_dbtp"]
ALIMITER_LIMIT_LINEAR_2DBTP = _HOUSE_LOUDNESS["alimiter_limit_linear_2dbtp"]

ALLOWED_AVATAR_PACKS = frozenset({"pixel-mohab-hd-v1", "pixel-mohab-chibi-v1"})
STAGE_9X16_BOUNDS = (72, 339, 1008, 1581)
STAGE_9X16_CENTER = (540.0, 960.0)
AVATAR_CLEAR_X_MAX = 772
CURSOR_VERBS = frozenset({"move", "click", "drag", "slide_confirm", "long_press", "swipe_delete"})
BANNED_COMMERCIAL_TRACKS = frozenset({"kanye_west_runaway", "commercial_reel_audio"})
EARSHOT_FOLEY_MAP = {
    "click": "earshot/ui_tick_soft_v1.wav",
    "drag": "earshot/ui_whoosh_vel_v1.wav",
    "slide_confirm": "earshot/ui_latch_confirm_v1.wav",
    "long_press": "earshot/ui_pop_menu_v1.wav",
    "swipe_delete": "earshot/ui_swipe_dismiss_v1.wav",
}


@dataclass(frozen=True)
class CursorKeyframe:
    frame: int
    verb: str
    x: int
    y: int
    cell_id: str


def compile_bento_cells(cols: int, rows: int, *, reserve_lower_right_avatar: bool = True) -> list[dict[str, int]]:
    """Compile deterministic 4x5 (20-cell) or 2x3 (6-cell) Bento coordinates inside 9:16 safe bounds."""
    cols_i = _h.require_strict_int(cols, "cols", min_value=1, max_value=16)
    rows_i = _h.require_strict_int(rows, "rows", min_value=1, max_value=16)
    reserve_b = _h.require_bool(reserve_lower_right_avatar, "reserve_lower_right_avatar")
    if (cols_i, rows_i) not in {(4, 5), (2, 3)}:
        raise ValueError("Only 4x5 (20-cell) and 2x3 (6-cell) Bento grids are supported")
    x0, y0, x1, y1 = STAGE_9X16_BOUNDS
    usable_x1 = AVATAR_CLEAR_X_MAX if reserve_b else x1
    gap = 12
    cell_w = (usable_x1 - x0 - gap * (cols_i - 1)) // cols_i
    cell_h = (y1 - y0 - gap * (rows_i - 1)) // rows_i
    cells: list[dict[str, int]] = []
    for r in range(rows_i):
        for c in range(cols_i):
            cx0 = x0 + c * (cell_w + gap)
            cy0 = y0 + r * (cell_h + gap)
            cells.append({"index": r * cols_i + c, "x0": cx0, "y0": cy0, "x1": cx0 + cell_w, "y1": cy0 + cell_h})
    return cells


def validate_short_stage_and_audio(
    *,
    avatar_pack: str,
    center_xy: tuple[float, float],
    fps: int,
    lufs: float,
    true_peak_dbtp: float,
    keyframes: Sequence[CursorKeyframe],
    bgm_track: str | None = None,
    ffmpeg_args: Sequence[str] | None = None,
) -> dict[str, object]:
    """Validate 9:16 stage symmetry, avatar allowlist, cursor choreography, and dynamic house loudness."""
    avatar_s = _h.decode_escapes_fixed_point(_h.require_str(avatar_pack, "avatar_pack", max_len=128)).strip()
    if not isinstance(center_xy, (tuple, list)) or len(center_xy) != 2:
        raise ValueError("center_xy must be a 2-element (x, y) sequence")
    cx = _h.require_finite_number(center_xy[0], "center_xy[0]")
    cy = _h.require_finite_number(center_xy[1], "center_xy[1]")
    fps_i = _h.require_strict_int(fps, "fps", min_value=1, max_value=240)
    lufs_f = _h.require_finite_number(lufs, "lufs")
    peak_f = _h.require_finite_number(true_peak_dbtp, "true_peak_dbtp")

    errors: list[str] = []
    if avatar_s == "robo_mohab" or avatar_s not in ALLOWED_AVATAR_PACKS:
        errors.append("INVALID_OR_TOMBSTONED_AVATAR_PACK")
    if (cx, cy) != STAGE_9X16_CENTER:
        errors.append("STAGE_NOT_CENTERED_540_960")
    if fps_i not in {30, 60}:
        errors.append("UNSUPPORTED_FPS")
    if abs(lufs_f - HOUSE_TARGET_LUFS) > 0.25 or peak_f > HOUSE_TRUE_PEAK_MAX_DBTP:
        errors.append("LOUDNESS_MASTER_OUT_OF_RANGE")
    if bgm_track is not None:
        bgm_norm = _h.decode_escapes_fixed_point(_h.require_str(bgm_track, "bgm_track", max_len=256)).strip().lower()
        if bgm_norm in BANNED_COMMERCIAL_TRACKS:
            errors.append("UNLICENSED_COMMERCIAL_REEL_AUDIO")
    if ffmpeg_args is not None:
        try:
            _h.validate_ffmpeg_protocol_whitelist(ffmpeg_args)
        except ValueError:
            errors.append("INVALID_FFMPEG_PROTOCOL_WHITELIST")

    foley_cues: list[tuple[int, str]] = []
    prev_frame = -1
    for idx, kf in enumerate(keyframes):
        f_i = _h.require_strict_int(kf.frame, f"keyframes[{idx}].frame", min_value=0)
        x_i = _h.require_strict_int(kf.x, f"keyframes[{idx}].x")
        y_i = _h.require_strict_int(kf.y, f"keyframes[{idx}].y")
        verb_s = _h.strip_cf_format_chars(_h.require_str(kf.verb, f"keyframes[{idx}].verb", max_len=64)).strip()
        _h.require_str(kf.cell_id, f"keyframes[{idx}].cell_id", non_empty=True, max_len=128)
        if f_i <= prev_frame:
            errors.append("NON_MONOTONIC_CURSOR_FRAME")
        if verb_s not in CURSOR_VERBS:
            errors.append(f"UNKNOWN_CURSOR_VERB:{verb_s}")
        if not (STAGE_9X16_BOUNDS[0] <= x_i <= AVATAR_CLEAR_X_MAX and STAGE_9X16_BOUNDS[1] <= y_i <= STAGE_9X16_BOUNDS[3]):
            errors.append("CURSOR_OVERLAPS_AVATAR_OR_MARGIN")
        prev_frame = f_i
        if verb_s in EARSHOT_FOLEY_MAP:
            foley_cues.append((f_i, EARSHOT_FOLEY_MAP[verb_s]))
    return {
        "ok": not errors,
        "errors": errors,
        "foley_cues": foley_cues,
        "alimiter_limit_linear_2dbtp": ALIMITER_LIMIT_LINEAR_2DBTP,
    }
