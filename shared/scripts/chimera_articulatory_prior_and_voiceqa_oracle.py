#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room Chimera 9-DOF articulatory prior, LivePortrait 5-DOF IK & JND voice QA oracle."""
from __future__ import annotations

import math
from pathlib import Path
import sys
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import _cut3_hardening as _h  # noqa: E402
import house_standards  # noqa: E402

HOUSE_VRAM_GUARD_MIB: int = int(house_standards.vram_limits()["guard_mib"])
HOUSE_TARGET_LUFS: float = float(house_standards.get("loudness.integrated_lufs"))
HOUSE_TRUE_PEAK_MAX_DBTP: float = float(house_standards.get("loudness.true_peak_max_dbtp"))

DOF_NAMES = (
    "LA",
    "LP",
    "JA",
    "PH_pharyngeal",
    "EM_emphatic",
    "ID_interdental",
    "GEM_shadda_hold",
    "BR_breath_intake",
    "VEL_velum",
)

# Natural frequencies (rad/s): w0_jaw < w0_lip < w0_tongue
W0_BY_DOF = (18.0, 18.0, 12.0, 22.0, 22.0, 26.0, 20.0, 10.0, 16.0)


def _require_finite(val: float, name: str) -> float:
    if isinstance(val, bool) or not math.isfinite(float(val)):
        raise ValueError(f"{name} must be a finite real number, got {val!r}")
    return float(val)


def _cosine_ramp(dt: float, ramp: float) -> float:
    if dt <= 0.0:
        return 0.0
    if dt >= ramp:
        return 1.0
    return 0.5 * (1.0 - math.cos(math.pi * dt / ramp))


def solve_chimera_articulatory_prior(
    events: list[dict[str, Any]],
    *,
    duration_s: float,
    fps: int = 30,
    bilabial_lead_ms: float = 80.0,
    rounding_lead_ms: float = 120.0,
) -> dict[str, Any]:
    """CPU-only (0 MiB VRAM) critically damped 2nd-order task-dynamic integrator."""
    if isinstance(fps, bool) or fps not in (25, 30, 60):
        raise ValueError("fps must be one of 25, 30, 60")
    dur = _require_finite(duration_s, "duration_s")
    if dur <= 0.0:
        raise ValueError("duration_s must be positive")
    bi_lead = _require_finite(bilabial_lead_ms, "bilabial_lead_ms")
    rd_lead = _require_finite(rounding_lead_ms, "rounding_lead_ms")
    if bi_lead < 0.0 or rd_lead < 0.0:
        raise ValueError("lead times must be non-negative")

    validated_events: list[tuple[float, float, str]] = []
    for ev in events:
        start_ms = _require_finite(ev["start_ms"], "event.start_ms")
        end_ms = _require_finite(ev["end_ms"], "event.end_ms")
        if end_ms < start_ms:
            raise ValueError(f"event end_ms ({end_ms}) must be >= start_ms ({start_ms})")
        validated_events.append((start_ms, end_ms, str(ev.get("kind", ""))))

    n_frames = max(1, int(round(dur * fps)))
    dt = 1.0 / fps
    x = [0.0] * len(DOF_NAMES)
    v = [0.0] * len(DOF_NAMES)
    frames: list[list[float]] = []

    for frame_idx in range(n_frames):
        t_ms = frame_idx * dt * 1000.0
        target = [0.0] * len(DOF_NAMES)
        for start_ms, end_ms, kind in validated_events:
            lead_ms = 0.0
            if kind == "bilabial":
                lead_ms = bi_lead
            elif kind == "rounding":
                lead_ms = rd_lead
            eff_start = start_ms - lead_ms
            if eff_start <= t_ms <= end_ms:
                act = _cosine_ramp(t_ms - eff_start, 25.0)
                if kind == "bilabial":
                    target[0] = max(target[0], act)
                elif kind == "rounding":
                    target[1] = max(target[1], act)
                elif kind == "jaw_open":
                    target[2] = max(target[2], act)
                elif kind == "pharyngeal":
                    target[3] = max(target[3], act)
                elif kind == "emphatic":
                    target[4] = max(target[4], act)
                elif kind == "interdental":
                    target[5] = max(target[5], act)
                elif kind == "shadda":
                    target[6] = max(target[6], act)
                    target[0] = max(target[0], act)
                elif kind == "breath":
                    target[7] = max(target[7], act)
                elif kind == "nasal":
                    target[8] = max(target[8], act)

        # Critically damped integration (zeta = 1.0)
        for i in range(len(DOF_NAMES)):
            w0 = W0_BY_DOF[i]
            x_dd = -2.0 * 1.0 * w0 * v[i] - (w0 * w0) * (x[i] - target[i])
            v[i] += x_dd * dt
            x[i] += v[i] * dt
            x[i] = max(0.0, min(1.0, x[i]))
        frames.append([round(val, 5) for val in x])

    return {
        "vram_mib": 0,
        "fps": fps,
        "dof_names": list(DOF_NAMES),
        "frames": frames,
        "bilabial_lead_ms": bi_lead,
        "rounding_lead_ms": rd_lead,
    }


def project_prior_to_liveportrait_5dof(
    prior_frame: list[float],
    *,
    silence_ms: float = 0.0,
    peak_vram_mib: int = 3840,
    musetalk_enabled: bool = False,
    insightface_excluded: bool = True,
) -> dict[str, Any]:
    """Map 9-DOF prior into ArticulatorNet v5.1 5-DOF Jacobian IK with Arabic locks."""
    if musetalk_enabled:
        raise ValueError("MuseTalk is banned and must not be enabled for Digital Twin pipeline")
    if not insightface_excluded:
        raise ValueError("insightface must remain excluded for clean-room pipeline")
    if isinstance(peak_vram_mib, bool) or not isinstance(peak_vram_mib, int) or peak_vram_mib < 0:
        raise ValueError("peak_vram_mib must be a non-negative integer")
    if peak_vram_mib > HOUSE_VRAM_GUARD_MIB:
        raise ValueError(f"peak_vram_mib {peak_vram_mib} exceeds {HOUSE_VRAM_GUARD_MIB} MiB ceiling")
    sil = _require_finite(silence_ms, "silence_ms")
    if sil < 0.0:
        raise ValueError("silence_ms must be non-negative")
    if len(prior_frame) != len(DOF_NAMES):
        raise ValueError(f"prior_frame must have {len(DOF_NAMES)} values")
    vals = [_require_finite(v, f"prior_frame[{idx}]") for idx, v in enumerate(prior_frame)]

    la, lp, ja, ph, em, _id, gem, br, _vel = vals
    du_y = -2.5 * la + 1.8 * ja
    dl_y = 2.5 * la - 2.2 * ja
    # Suppress dw_x lip-puckering when emphatic > 0.5
    dw_x = 0.0 if em > 0.5 else -5.5 * lp
    # Lock -4.3 px neutral executive curl on pharyngeals
    ds_smile = -4.3 if ph > 0.4 else 0.0
    du_verm = 0.8 + 1.4 * br if sil >= 400.0 else 0.0
    bilabial_gap_px = 1.2 if gem > 0.5 else max(0.0, 4.0 * (1.0 - la))

    return {
        "du_y": round(du_y, 3),
        "dl_y": round(dl_y, 3),
        "dw_x": round(dw_x, 3),
        "ds_smile": round(ds_smile, 3),
        "du_verm": round(du_verm, 3),
        "bilabial_gap_px": round(bilabial_gap_px, 3),
        "emphatic_pucker_suppressed": em > 0.5,
        "musetalk_enabled": False,
        "insightface_excluded": True,
        "peak_vram_mib": peak_vram_mib,
    }


def _jnd_term(take_val: float, ref_val: float, spread: float) -> float:
    return max(0.0, abs(take_val - ref_val) / max(spread, 1e-6) - 1.0)


def score_voice_take_jnd_formant_oracle(
    take: dict[str, float],
    ref: dict[str, float],
    *,
    segment_ms: float = 20.0,
    is_emphatic: bool = False,
) -> dict[str, Any]:
    """Chimera diagnose/compare middle-half JND-normalized cost for Best-of-N Voice P selection."""
    seg = _require_finite(segment_ms, "segment_ms")
    if seg < 10.0:
        raise ValueError("Middle-half JND window requires segment_ms >= 10.0")
    costs = []
    for fk in ("f1_hz", "f2_hz", "f3_hz", "f4_hz"):
        rv = _require_finite(ref[fk], f"ref[{fk}]")
        tv = _require_finite(take[fk], f"take[{fk}]")
        if rv <= 0.0 or tv <= 0.0:
            raise ValueError(f"{fk} must be positive")
        costs.append(_jnd_term(tv, rv, rv * 0.05))
    costs.append(
        _jnd_term(
            _require_finite(take["presence_1_4khz_db"], "take[presence_1_4khz_db]"),
            _require_finite(ref["presence_1_4khz_db"], "ref[presence_1_4khz_db]"),
            1.0,
        )
    )
    costs.append(
        _jnd_term(
            _require_finite(take["h1_h2_db"], "take[h1_h2_db]"),
            _require_finite(ref["h1_h2_db"], "ref[h1_h2_db]"),
            1.0,
        )
    )
    nasal = _require_finite(take.get("oral_stop_nasal_leak", 0.0), "take[oral_stop_nasal_leak]")
    take_f2 = _require_finite(take["f2_hz"], "take[f2_hz]")
    nasal_penalty = max(0.0, nasal - 0.08) * 5.0
    emph_penalty = 0.0
    if is_emphatic and take_f2 > 1250.0:
        emph_penalty = (take_f2 - 1250.0) / 250.0
    mean_cost = sum(costs) / len(costs) + nasal_penalty + emph_penalty
    return {
        "jnd_cost": round(mean_cost, 4),
        "accepted": mean_cost <= 0.35,
        "emphatic_f2_ok": (not is_emphatic) or take_f2 <= 1250.0,
        "nasal_leak_ok": nasal <= 0.08,
    }


def build_remux_alimiter_cmd(
    video_in: str,
    audio_in: str,
    out_mp4: str,
    target_lufs: float | None = None,
) -> list[str]:
    """Build safe local-only ffmpeg remux command with alimiter=level=0 using house loudness targets."""
    v_in = _h.guard_ffmpeg_operand(video_in, "video_in")
    a_in = _h.guard_ffmpeg_operand(audio_in, "audio_in")
    out_p = _h.guard_ffmpeg_operand(out_mp4, "out_mp4")
    lufs = HOUSE_TARGET_LUFS if target_lufs is None else _require_finite(target_lufs, "target_lufs")
    cmd = [
        "ffmpeg", "-y",
        "-protocol_whitelist", "file,pipe", "-i", v_in,
        "-protocol_whitelist", "file,pipe", "-i", a_in,
        "-c:v", "copy",
        "-af", f"loudnorm=I={lufs:.1f}:TP={HOUSE_TRUE_PEAK_MAX_DBTP:.1f}:LRA=11,alimiter=limit=0.8414:level=0",
        "-map", "0:v:0",
        "-map", "1:a:0",
        out_p,
    ]
    return _h.validate_ffmpeg_protocol_whitelist(cmd)
