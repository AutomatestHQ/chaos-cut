# SPDX-License-Identifier: MIT
"""Frame-pure (useCurrentFrame / FFmpeg) ChaosCut 36 kinetic text planner & audio provenance gate."""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import sys
from typing import Sequence

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import _cut3_hardening as _h  # noqa: E402

_HOUSE_LOUDNESS = _h.load_house_loudness_defaults()

BPM_DEFAULT = 120
VERTICAL_SAFE = (72, 1008, 339, 1581)  # symmetric around (540.0, 960.0)
LOWER_ROW_MAX_X = 772
SOCIAL_RAIL_MAX_X = 948
WORD_WHEEL_CYCLE = ("BUILD", "TEST", "SHIP")
VOICE_BAR_COUNT = 29
BANNED_WALLCLOCK_LIBS = frozenset({"gsap", "typed.js", "animejs", "typeit"})
BANNED_REEL_TRACKS = frozenset({"tkandz_not_done_yet", "commercial_reel_audio"})
HOUSE_TARGET_LUFS = _HOUSE_LOUDNESS["integrated_lufs"]
HOUSE_TRUE_PEAK_MAX_DBTP = _HOUSE_LOUDNESS["true_peak_max_dbtp"]
ALIMITER_LIMIT_LINEAR_2DBTP = _HOUSE_LOUDNESS["alimiter_limit_linear_2dbtp"]


@dataclass(frozen=True)
class KineticFrameState:
    effect_id: str
    frame: int
    fps: int
    progress: float
    glyph_shift_px: float
    label: str
    bar_snapped_frame: int
    render_mode: str


def assert_remotion_deterministic_and_audio_clean(
    runtime_libs: Sequence[str] = (),
    bgm_source: str = "automatest_zen_120bpm",
    integrated_lufs: float = HOUSE_TARGET_LUFS,
    true_peak_dbtp: float = HOUSE_TRUE_PEAK_MAX_DBTP,
) -> bool:
    """Enforce deterministic clock libraries, clean BGM provenance, and dynamic house loudness."""
    if isinstance(runtime_libs, (str, bytes)):
        raise ValueError("runtime_libs must be a sequence of library names")
    norm_libs = {
        _h.decode_escapes_fixed_point(_h.require_str(x, "runtime_lib", max_len=128)).strip().lower()
        for x in runtime_libs
    }
    bad_libs = sorted(norm_libs & BANNED_WALLCLOCK_LIBS)
    if bad_libs:
        raise ValueError(f"NON_DETERMINISTIC_CLOCK_LIB:{bad_libs[0]}")
    bgm_norm = _h.decode_escapes_fixed_point(_h.require_str(bgm_source, "bgm_source", non_empty=True, max_len=256)).strip().lower()
    if bgm_norm in BANNED_REEL_TRACKS:
        raise ValueError(f"UNLICENSED_REEL_AUDIO:{bgm_source}")
    lufs_f = _h.require_finite_number(integrated_lufs, "integrated_lufs")
    peak_f = _h.require_finite_number(true_peak_dbtp, "true_peak_dbtp")
    if abs(lufs_f - HOUSE_TARGET_LUFS) > 1.0 or peak_f > HOUSE_TRUE_PEAK_MAX_DBTP:
        raise ValueError("HOUSE_LOUDNESS_OUT_OF_RANGE")
    return True


def snap_to_bar(frame: int, fps: int = 30, bpm: int = BPM_DEFAULT) -> int:
    """Snap a frame index to the nearest 4/4 bar boundary."""
    frame_i = _h.require_strict_int(frame, "frame")
    fps_i = _h.require_strict_int(fps, "fps", min_value=1, max_value=240)
    bpm_i = _h.require_strict_int(bpm, "bpm", min_value=20, max_value=400)
    frames_per_bar = max(1, round((fps_i * 60.0 / bpm_i) * 4.0))
    return (max(0, frame_i) // frames_per_bar) * frames_per_bar


def clamp_safe_box(x: float, y: float, aspect: str = "9:16", lower_row: bool = False) -> tuple[float, float]:
    """Clamp coordinates inside symmetric 9:16 or 16:9 safe zones with lower-row avatar clearance."""
    x_f = _h.require_finite_number(x, "x")
    y_f = _h.require_finite_number(y, "y")
    aspect_s = _h.require_str(aspect, "aspect", non_empty=True, max_len=16).strip()
    lower_b = _h.require_bool(lower_row, "lower_row")
    if aspect_s == "16:9":
        return (min(max(x_f, 96.0), 1824.0), min(max(y_f, 122.0), 976.0))
    if aspect_s != "9:16":
        raise ValueError(f"UNSUPPORTED_ASPECT:{aspect}")
    x_min, x_max, y_min, y_max = VERTICAL_SAFE
    limit_x = min(x_max, LOWER_ROW_MAX_X if lower_b else SOCIAL_RAIL_MAX_X)
    return (min(max(x_f, float(x_min)), float(limit_x)), min(max(y_f, float(y_min)), float(y_max)))


def plan_tx36_scroll_fill(text: str, frame: int, fps: int = 30, total_frames: int = 90) -> KineticFrameState:
    """Plan stationary 0.0 px cap-band scroll-fill karaoke progress."""
    label = _h.require_str(text, "text", max_len=4096)
    frame_i = _h.require_strict_int(frame, "frame", min_value=0)
    fps_i = _h.require_strict_int(fps, "fps", min_value=1, max_value=240)
    total_i = _h.require_strict_int(total_frames, "total_frames", min_value=1)
    t = max(0.0, min(1.0, frame_i / total_i))
    return KineticFrameState("TX36", frame_i, fps_i, round(t, 4), 0.0, label, snap_to_bar(frame_i, fps_i), "cap_band_clip")


def plan_tx05_word_wheel(frame: int, fps: int = 30, hold_frames: int = 30) -> KineticFrameState:
    """Plan fixed-width inline-grid word wheel cycle (BUILD / TEST / SHIP)."""
    frame_i = _h.require_strict_int(frame, "frame", min_value=0)
    fps_i = _h.require_strict_int(fps, "fps", min_value=1, max_value=240)
    hold_i = _h.require_strict_int(hold_frames, "hold_frames", min_value=1)
    idx = (frame_i // hold_i) % len(WORD_WHEEL_CYCLE)
    local_t = (frame_i % hold_i) / hold_i
    return KineticFrameState(
        "TX05", frame_i, fps_i, round(local_t, 4), 0.0, WORD_WHEEL_CYCLE[idx], snap_to_bar(frame_i, fps_i), "inline_grid_drum"
    )


def plan_tx12_circle_stroke(frame: int, duration_frames: int = 24) -> float:
    """Return pathLength=1 stroke-dashoffset for TX12 Circle It (1.0 -> 0.0)."""
    frame_i = _h.require_strict_int(frame, "frame", min_value=0)
    dur_i = _h.require_strict_int(duration_frames, "duration_frames", min_value=1)
    t = max(0.0, min(1.0, frame_i / dur_i))
    return round(1.0 - (1.0 - (1.0 - t) ** 3), 4)


def plan_tx22_compare_split(text: str, frame: int, total_frames: int = 60) -> tuple[float, str]:
    """Use clip-path tone-pair instead of -webkit-text-stroke when Arabic glyphs are present (W3C alreq-gap)."""
    raw_text = _h.require_str(text, "text", max_len=4096)
    frame_i = _h.require_strict_int(frame, "frame", min_value=0)
    total_i = _h.require_strict_int(total_frames, "total_frames", min_value=1)
    has_ar = bool(_h.ARABIC_CHAR_RE.search(_h.decode_escapes_fixed_point(raw_text)))
    t = max(0.0, min(1.0, frame_i / total_i))
    pos = round(0.5 + 0.5 * math.sin(t * math.pi - math.pi / 2.0), 4)
    return (pos, "dual_fill_clip" if has_ar else "solid_vs_stroke_clip")


def plan_tx23_clause_rack_focus(clauses: Sequence[str], active_index: int) -> list[dict[str, object]]:
    """Return opacity/blur rack-focus schedule across spoken clauses."""
    idx_i = _h.require_strict_int(active_index, "active_index", min_value=0)
    validated = [_h.require_str(c, f"clauses[{i}]", max_len=2048) for i, c in enumerate(clauses)]
    if validated and idx_i >= len(validated):
        raise ValueError("ACTIVE_INDEX_OUT_OF_RANGE")
    return [
        {
            "text": c,
            "opacity": 1.0 if i == idx_i else 0.38,
            "blur_px": 0.0 if i == idx_i else 2.0,
            "active": i == idx_i,
        }
        for i, c in enumerate(validated)
    ]


def plan_tx29_voice_bars(pcm_samples: Sequence[float], bar_count: int = VOICE_BAR_COUNT) -> list[float]:
    """Compute bounded RMS bar heights from normalized PCM samples."""
    bars_n = _h.require_strict_int(bar_count, "bar_count", min_value=1, max_value=4096)
    if not pcm_samples:
        return [0.0] * bars_n
    samples = [_h.require_finite_number(s, f"pcm_samples[{i}]") for i, s in enumerate(pcm_samples)]
    chunk = max(1, math.ceil(len(samples) / bars_n))
    bars: list[float] = []
    for i in range(bars_n):
        seg = samples[i * chunk : (i + 1) * chunk]
        rms = math.sqrt(sum(s * s for s in seg) / len(seg)) if seg else 0.0
        bars.append(round(min(1.0, rms), 4))
    return bars
