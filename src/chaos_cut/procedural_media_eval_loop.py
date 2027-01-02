# SPDX-License-Identifier: Apache-2.0
"""Clean-room procedural code-scene, target-spec RMSE, closed-loop tuner & blind 2x2 judge for ChaosCut."""
from __future__ import annotations

from collections.abc import Sequence as AbcSequence
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import sys
from typing import Any, Mapping, Sequence

_SHARED_SCRIPTS = str(Path(__file__).resolve().parents[2] / "shared" / "scripts")
if _SHARED_SCRIPTS not in sys.path:
    sys.path.insert(0, _SHARED_SCRIPTS)
import _cut3_hardening as _h  # noqa: E402

_HOUSE_LOUDNESS = _h.load_house_loudness_defaults()
HOUSE_TARGET_LUFS: float = _HOUSE_LOUDNESS["integrated_lufs"]
HOUSE_LUFS_TOL: float = _HOUSE_LOUDNESS["master_lufs_tol_strict"]
HOUSE_TRUE_PEAK_MAX_DBTP: float = _HOUSE_LOUDNESS["true_peak_max_dbtp"]
HOUSE_CENTER_XY: tuple[float, float] = (540.0, 960.0)
FORBIDDEN_SAPPHIRE_HEX = "#" + "005596"


def _finite(val: Any, name: str) -> float:
    return _h.require_finite_number(val, name)


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


@dataclass(frozen=True)
class ProceduralSceneManifest:
    scene_sha256: str
    normalized_params: dict[str, dict[str, float]]
    center_xy: tuple[float, float]
    brand_ok: bool


def compile_code_scene_manifest(
    scene: Mapping[str, Any],
    *,
    brand_surface: str = "chaos",
) -> ProceduralSceneManifest:
    """Tip 8 ('Everything is code'): compile NaN-safe procedural fog/sun/post/camera dicts."""
    surface = _h.require_str(brand_surface, "brand_surface", non_empty=True, max_len=64).strip().lower()
    fog = scene.get("fog", {})
    sun = scene.get("sun", {})
    post = scene.get("post", {})
    cam = scene.get("camera", {})
    if not all(isinstance(x, Mapping) for x in (fog, sun, post, cam)):
        raise ValueError("fog, sun, post, and camera must be mappings")

    raw_palette = scene.get("palette_hex", ())
    if isinstance(raw_palette, (str, bytes, bytearray)) or not isinstance(raw_palette, AbcSequence):
        raise ValueError("palette_hex must be a sequence of hex color strings")

    norm = {
        "fog": {
            "gain": round(_clamp(_finite(fog.get("gain", 0.35), "fog.gain"), 0.0, 2.5), 5),
            "density": round(_clamp(_finite(fog.get("density", 0.04), "fog.density"), 0.0, 1.0), 5),
        },
        "sun": {
            "elevation_deg": round(_clamp(_finite(sun.get("elevation_deg", 24.0), "sun.elevation_deg"), -15.0, 90.0), 4),
            "intensity": round(_clamp(_finite(sun.get("intensity", 1.2), "sun.intensity"), 0.0, 10.0), 4),
        },
        "post": {
            "exposure": round(_clamp(_finite(post.get("exposure", 1.0), "post.exposure"), 0.1, 4.0), 4),
            "contrast": round(_clamp(_finite(post.get("contrast", 1.05), "post.contrast"), 0.5, 2.0), 4),
        },
        "camera": {
            "fov_deg": round(_clamp(_finite(cam.get("fov_deg", 45.0), "camera.fov_deg"), 15.0, 110.0), 4),
            "center_x": round(_finite(cam.get("center_x", HOUSE_CENTER_XY[0]), "camera.center_x"), 2),
            "center_y": round(_finite(cam.get("center_y", HOUSE_CENTER_XY[1]), "camera.center_y"), 2),
        },
    }
    palette = [
        _h.strip_cf_format_chars(_h.require_str(c, "palette_hex[]", max_len=32)).strip().upper()
        for c in raw_palette
    ]
    brand_ok = True
    if surface != "automatest" and FORBIDDEN_SAPPHIRE_HEX in palette:
        brand_ok = False
    if (norm["camera"]["center_x"], norm["camera"]["center_y"]) != HOUSE_CENTER_XY:
        brand_ok = False

    canonical = json.dumps(norm, sort_keys=True, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(canonical).hexdigest()
    return ProceduralSceneManifest(
        scene_sha256=digest,
        normalized_params=norm,
        center_xy=(norm["camera"]["center_x"], norm["camera"]["center_y"]),
        brand_ok=brand_ok,
    )


def compute_target_vector_rmse(target: Sequence[float], measured: Sequence[float]) -> float:
    """Tip 2 ('Give it a target'): compute RMSE between reference target spec/pose and render."""
    if not target or len(target) != len(measured):
        raise ValueError("target and measured vectors must be non-empty and equal length")
    acc = 0.0
    for idx, (t_val, m_val) in enumerate(zip(target, measured)):
        diff = _finite(t_val, f"target[{idx}]") - _finite(m_val, f"measured[{idx}]")
        acc += diff * diff
    return math.sqrt(acc / len(target))


def run_closed_loop_parameter_tuning(
    initial_params: Mapping[str, float],
    target_params: Mapping[str, float],
    *,
    step_gain: float = 0.65,
    max_tries: int = 5,
    tolerance_rmse: float = 0.03,
) -> dict[str, Any]:
    """Tip 3 ('Use feedback loops'): bounded Push/Angle/Curl closed-loop convergence solver."""
    keys = sorted(target_params.keys())
    if not keys or set(initial_params.keys()) != set(keys):
        raise ValueError("initial_params and target_params must share identical non-empty keys")
    gain = _clamp(_finite(step_gain, "step_gain"), 0.1, 1.0)
    tries_cap = _h.require_strict_int(max_tries, "max_tries", min_value=1, max_value=16)
    tol = _h.require_finite_number(tolerance_rmse, "tolerance_rmse", min_value=0.0)

    cur = {k: _finite(initial_params[k], k) for k in keys}
    tgt = {k: _finite(target_params[k], k) for k in keys}
    history: list[dict[str, Any]] = []

    for attempt in range(1, tries_cap + 1):
        rmse = compute_target_vector_rmse([tgt[k] for k in keys], [cur[k] for k in keys])
        history.append({"try": attempt, "rmse": round(rmse, 6), "params": {k: round(cur[k], 5) for k in keys}})
        if rmse <= tol:
            monotonic = all(history[i]["rmse"] >= history[i + 1]["rmse"] for i in range(len(history) - 1))
            return {
                "converged": True,
                "tries": attempt,
                "final_rmse": round(rmse, 6),
                "monotonic": monotonic,
                "history": history,
            }
        cur = {k: cur[k] + gain * (tgt[k] - cur[k]) for k in keys}

    final_rmse = compute_target_vector_rmse([tgt[k] for k in keys], [cur[k] for k in keys])
    monotonic = all(history[i]["rmse"] >= history[i + 1]["rmse"] for i in range(len(history) - 1))
    return {
        "converged": final_rmse <= tol,
        "tries": tries_cap,
        "final_rmse": round(final_rmse, 6),
        "monotonic": monotonic,
        "history": history,
    }


def select_blind_2x2_prototype(
    prototypes: Sequence[Mapping[str, Any]],
    *,
    seed: str = "g5t-cut-20270102",
) -> dict[str, Any]:
    """Tips 5 & 6 ('Prototype fast' + 'Judge blind') with house integrated LUFS & true-peak gate."""
    blind_seed = _h.require_str(seed, "seed", non_empty=True, max_len=256)
    if len(prototypes) != 4:
        raise ValueError("2x2 fast prototype grid requires exactly 4 candidates")

    eligible: list[tuple[str, float, str]] = []
    rejected: dict[str, str] = {}
    seen_ids: set[str] = set()
    for item in prototypes:
        cid = _h.require_str(item.get("id", ""), "prototype id", non_empty=True, max_len=256).strip()
        if cid in seen_ids:
            raise ValueError(f"duplicate prototype id: {cid}")
        seen_ids.add(cid)
        lufs = _finite(item.get("integrated_lufs", HOUSE_TARGET_LUFS), "integrated_lufs")
        tp = _finite(item.get("true_peak_dbtp", -2.0), "true_peak_dbtp")
        fwd = _finite(item.get("judge_forward", 0.0), "judge_forward")
        rev = _finite(item.get("judge_reverse", 0.0), "judge_reverse")
        if abs(lufs - HOUSE_TARGET_LUFS) > HOUSE_LUFS_TOL or tp > HOUSE_TRUE_PEAK_MAX_DBTP:
            rejected[cid] = f"audio gate failed (lufs={lufs}, tp={tp})"
            continue
        blind_slot = hashlib.sha256(f"{blind_seed}:{cid}".encode("utf-8")).hexdigest()[:6]
        eligible.append((cid, round((fwd + rev) / 2.0, 4), blind_slot))

    if not eligible:
        return {"ok": False, "winner": None, "rejected": rejected}
    eligible.sort(key=lambda row: (-row[1], row[2]))
    win_id, win_score, win_slot = eligible[0]
    return {
        "ok": True,
        "winner": win_id,
        "winner_score": win_score,
        "blind_slot": win_slot,
        "rejected": rejected,
    }
