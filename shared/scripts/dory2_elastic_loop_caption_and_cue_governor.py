#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""CPU-failover & studio adaptive-delta loop-depth caption/cue refinement governor for ChaosCut."""
from __future__ import annotations

import math
from pathlib import Path
import sys
from typing import Any, Sequence

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import _cut3_hardening as _h  # noqa: E402
import house_standards  # noqa: E402

SAFE_916_STAGE = {"center_x": 540.0, "center_y": 960.0, "x_min": 72, "x_max": 1008, "y_min": 339, "y_max": 1581}
TARGET_LUFS: float = float(house_standards.get("loudness.integrated_lufs"))
MAX_TRUE_PEAK_DBTP: float = float(house_standards.get("loudness.true_peak_max_dbtp"))
HOUSE_AUDIO_BITRATE: str = house_standards.audio_bitrate()
_LEGACY_BLUE = "#" + bytes((0x00, 0x55, 0x96)).hex()


def wrap_arz_en_bdi(text: str) -> str:
    """HTML-escape caption text and wrap English tokens in <bdi dir="ltr"> when Arabic is present."""
    return _h.wrap_bidi_ltr_html(text)


def select_caption_loop_depth(*, pass_kind: str, cloud_cpu_failover: bool = False) -> dict[str, Any]:
    """Route lexical/Bidi passes to K=1 and retention/hook critique to K=2 (CPU) or K=4 (GPU)."""
    if pass_kind == "lexical_asr_bidi":
        k = 1
    elif pass_kind == "retention_hook_critique":
        k = 2 if cloud_cpu_failover else 4
    else:
        raise ValueError(f"Unsupported pass_kind: {pass_kind!r}")
    return {
        "loops": k,
        "conditioning_max_loops": 4,
        "kv_mode": "last_loop",
        "gpu_vram_mib": 0 if cloud_cpu_failover else 3418,
    }


def run_adaptive_delta_refinement(
    initial_scores: Sequence[float],
    revisions: Sequence[Sequence[float]],
    betas: Sequence[float],
    *,
    epsilon: float = 0.01,
) -> dict[str, Any]:
    """Apply s_i = s_{i-1} + beta_i * (r_i - s_{i-1}) with early-exit convergence check."""
    if not initial_scores or len(revisions) != len(betas):
        raise ValueError("Mismatched revisions and betas")
    if isinstance(epsilon, bool) or not math.isfinite(float(epsilon)) or float(epsilon) <= 0.0:
        raise ValueError("epsilon must be a finite positive number")
    state: list[float] = []
    for x in initial_scores:
        if isinstance(x, bool) or not math.isfinite(float(x)):
            raise ValueError("initial_scores must contain only finite real numbers")
        state.append(float(x))
    executed = 0
    converged = False
    for rev, beta in zip(revisions, betas):
        if len(rev) != len(state):
            raise ValueError("Invalid revision vector or beta gate outside [0, 1]")
        if isinstance(beta, bool) or not math.isfinite(float(beta)) or not (0.0 <= float(beta) <= 1.0):
            raise ValueError("Invalid revision vector or beta gate outside [0, 1]")
        rev_vals: list[float] = []
        for r in rev:
            if isinstance(r, bool) or not math.isfinite(float(r)):
                raise ValueError("revisions must contain only finite real numbers")
            rev_vals.append(float(r))
        executed += 1
        bf = float(beta)
        next_state = [s + bf * (r - s) for s, r in zip(state, rev_vals)]
        max_delta = max(abs(n - s) for n, s in zip(next_state, state))
        state = next_state
        if max_delta < float(epsilon):
            converged = True
            break
    return {"final_scores": [round(x, 4) for x in state], "loops_executed": executed, "converged": converged}


def build_safe_audio_remux_cmd(video_in: str, audio_in: str, video_out: str, accent_hex: str = "#3C8527") -> list[str]:
    """Build -c:v copy audio remux command preserving picture and enforcing alimiter level=0."""
    v_in = _h.guard_ffmpeg_operand(video_in, "video_in")
    a_in = _h.guard_ffmpeg_operand(audio_in, "audio_in")
    v_out = _h.guard_ffmpeg_operand(video_out, "video_out")
    accent_raw = _h.require_str(accent_hex, "accent_hex", non_empty=True, max_len=64)
    if _h.strip_cf_format_chars(accent_raw).strip().lower() == _LEGACY_BLUE:
        raise ValueError("Legacy blue is forbidden in Caliber v2.1 studio overlays")
    if _h.has_cf_or_ctrl_chars(accent_raw):
        raise ValueError("accent_hex must not contain control or Cf characters")
    _h.require_hex_color(accent_raw.strip(), "accent_hex")
    cmd = [
        "ffmpeg", "-y",
        "-protocol_whitelist", "file,pipe", "-i", v_in,
        "-protocol_whitelist", "file,pipe", "-i", a_in,
        "-c:v", "copy",
        "-af", f"loudnorm=I={TARGET_LUFS}:TP={MAX_TRUE_PEAK_DBTP}:LRA=11,alimiter=limit=0.84:level=0",
        "-c:a", "aac", "-b:a", HOUSE_AUDIO_BITRATE, "-map", "0:v:0", "-map", "1:a:0", v_out,
    ]
    return _h.validate_ffmpeg_protocol_whitelist(cmd)
