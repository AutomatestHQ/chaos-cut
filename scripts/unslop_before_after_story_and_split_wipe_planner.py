# SPDX-License-Identifier: MIT
"""Clean-room Before/After Website Unslop Story-Video & Split-Wipe timeline planner (<10s, 30 fps)."""
from __future__ import annotations

import html
import math
import os
from pathlib import Path
import sys
from typing import Any, Mapping, Sequence

_SHARED_SCRIPTS = str(Path(__file__).resolve().parents[1] / "shared" / "scripts")
if _SHARED_SCRIPTS not in sys.path:
    sys.path.insert(0, _SHARED_SCRIPTS)
import _cut3_hardening as _h  # noqa: E402

_HOUSE_LOUDNESS = _h.load_house_loudness_defaults()

FPS = 30
MAX_DURATION_SEC = 10.0
MAX_FRAMES = 300
SUPPORTED_PROFILES: dict[str, tuple[int, int]] = {"story_1x1": (1080, 1080), "short_9x16": (1080, 1920)}
LOUDNESS_META: dict[str, float] = {
    "target_lufs": _HOUSE_LOUDNESS["integrated_lufs"],
    "true_peak_dbtp": _HOUSE_LOUDNESS["true_peak_max_dbtp"],
    "alimiter_limit_linear_2dbtp": _HOUSE_LOUDNESS["alimiter_limit_linear_2dbtp"],
    "lra_max_lu": 11.0,
}
UNSLOP_TIPS: tuple[str, ...] = tuple(f"US{i:02d}" for i in range(1, 11))


def build_chromium_launch_args(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Build container-safe headless Chromium launch config without shell execution."""
    e = dict(env) if env is not None else dict(os.environ)
    raw_binary = e.get("CHAOSCUT_CHROMIUM_BIN") or e.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH") or ""
    binary: str | None = None
    if raw_binary:
        raw_s = _h.require_str(raw_binary, "chromium_bin", max_len=1024)
        stripped_cf = _h.strip_cf_format_chars(raw_s)
        if stripped_cf != raw_s:
            raise ValueError("unsafe_chromium_binary:invisible_format_chars")
        cand = stripped_cf.strip()
        if cand:
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in cand) or cand.startswith("-"):
                raise ValueError(f"unsafe_chromium_binary:{cand!r}")
            binary = cand
    args = [
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--disable-setuid-sandbox",
        "--disable-gpu-sandbox",
        "--headless=new",
    ]
    return {"executable_path": binary, "args": args, "container_safe": True}


def format_bilingual_rtl_title(text: str) -> str:
    """Keep Arabic word shaping clusters intact and wrap isolated LTR tech tokens in <bdi dir=\"ltr\">."""
    raw = _h.strip_cf_format_chars(_h.require_str(text, "text", max_len=8192))
    tokens = raw.strip().split()
    has_rtl = bool(_h.ARABIC_CHAR_RE.search(raw))
    rendered: list[str] = []
    for tok in tokens:
        esc = html.escape(tok, quote=True)
        if has_rtl and _h.LTR_TOKEN_RE.fullmatch(tok) is not None and not _h.ARABIC_CHAR_RE.search(tok):
            rendered.append(f'<bdi dir="ltr">{esc}</bdi>')
        else:
            rendered.append(esc)
    direction = "rtl" if has_rtl else "ltr"
    return f'<span dir="{direction}" data-shaping="word-cluster">' + " ".join(rendered) + "</span>"


def story_output_confinement(output_path: str | Path, allowed_root: str | Path) -> Path:
    """Confine resolved output path strictly inside allowed_root via os.path.realpath."""
    if not isinstance(output_path, (str, os.PathLike)):
        raise ValueError("output_path must be a str or os.PathLike")
    if not isinstance(allowed_root, (str, os.PathLike)):
        raise ValueError("allowed_root must be a str or os.PathLike")
    out_s = _h.require_str(os.fspath(output_path), "output_path", non_empty=True, max_len=4096)
    root_s = _h.require_str(os.fspath(allowed_root), "allowed_root", non_empty=True, max_len=4096)
    root_real = Path(os.path.realpath(root_s))
    out_real = Path(os.path.realpath(out_s))
    if out_real == root_real:
        raise ValueError(f"output_path_equals_root:{out_real}")
    try:
        out_real.relative_to(root_real)
    except ValueError as exc:
        raise ValueError(f"output_path_escapes_root:{out_real}") from exc
    return out_real


def plan_split_wipe_beats(
    tips: Sequence[str] = UNSLOP_TIPS,
    duration_sec: float = 9.0,
    fps: int = FPS,
    tau_sec: float = 0.28,
) -> list[dict[str, Any]]:
    """Allocate log-harmonic split-wipe frame beats under the 10 s / 300-frame cap."""
    if isinstance(tips, (str, bytes)):
        raise ValueError("tips must be a sequence of tip identifiers, not a raw string")
    dur_f = _h.require_finite_number(duration_sec, "duration_sec")
    if not (0.5 <= dur_f <= MAX_DURATION_SEC):
        raise ValueError(f"duration_out_of_bounds:{duration_sec}")
    fps_i = _h.require_strict_int(fps, "fps", min_value=1, max_value=240)
    if fps_i != FPS:
        raise ValueError(f"unsupported_fps:{fps}")
    tau_f = _h.require_finite_number(tau_sec, "tau_sec", strict_gt=0.0)
    tip_list = [_h.require_str(t, f"tips[{i}]", non_empty=True, max_len=64) for i, t in enumerate(tips)]
    total_frames = min(MAX_FRAMES, int(round(dur_f * fps_i)))
    n = len(tip_list)
    if n == 0 or n > total_frames:
        raise ValueError("tips_must_be_non_empty_and_fit_within_total_frames")
    weights = [tau_f * math.log1p(k + 1) for k in range(n)]
    norm = sum(weights)
    cursor = 0
    beats: list[dict[str, Any]] = []
    for idx, (tip, w) in enumerate(zip(tip_list, weights)):
        remaining_tips = n - idx - 1
        max_span = max(1, total_frames - cursor - remaining_tips)
        span = (total_frames - cursor) if idx == n - 1 else min(max_span, max(1, int(round(total_frames * (w / norm)))))
        end_frame = min(total_frames, cursor + span)
        wipe_pct = round(((idx + 1) / n) * 100.0, 2)
        beats.append(
            {
                "tip": tip,
                "start_frame": cursor,
                "end_frame": end_frame,
                "start_sec": round(cursor / fps_i, 3),
                "end_sec": round(end_frame / fps_i, 3),
                "wipe_progress_pct": wipe_pct,
            }
        )
        cursor = end_frame
    return beats


def build_story_plan(
    title: str,
    profile: str,
    output_path: str | Path,
    allowed_root: str | Path,
    duration_sec: float = 9.0,
) -> dict[str, Any]:
    """Assemble a confined, container-safe, house-loudness-locked before/after story plan."""
    prof_s = _h.require_str(profile, "profile", non_empty=True, max_len=32)
    if prof_s not in SUPPORTED_PROFILES:
        raise ValueError(f"unsupported_profile:{profile}")
    safe_out = story_output_confinement(output_path, allowed_root)
    width, height = SUPPORTED_PROFILES[prof_s]
    beats = plan_split_wipe_beats(duration_sec=duration_sec, fps=FPS)
    dur_f = _h.require_finite_number(duration_sec, "duration_sec")
    return {
        "schema": "chaoscut.unslop_story.v1",
        "profile": prof_s,
        "width": width,
        "height": height,
        "fps": FPS,
        "duration_sec": round(dur_f, 3),
        "total_frames": min(MAX_FRAMES, int(round(dur_f * FPS))),
        "output_path": str(safe_out),
        "title_html": format_bilingual_rtl_title(title),
        "chromium": build_chromium_launch_args(),
        "loudness": dict(LOUDNESS_META),
        "beats": beats,
    }
