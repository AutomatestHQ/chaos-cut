# SPDX-License-Identifier: MIT
"""Local triangle-frame 3DGS transform, oral socket gating, and capture rig checks (FGS-CUT-E1)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
import sys
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import _cut3_hardening as _h  # noqa: E402


def _require_vec3(value: Any, name: str) -> tuple[float, float, float]:
    """Validate a 3-element numeric sequence while rejecting raw str/bytes."""
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a 3-element sequence")
    if len(value) != 3:
        raise ValueError(f"{name} must have length 3")
    return (
        _h.require_finite_number(value[0], f"{name}[0]"),
        _h.require_finite_number(value[1], f"{name}[1]"),
        _h.require_finite_number(value[2], f"{name}[2]"),
    )


def xform(
    mu: Sequence[float],
    s: float,
    k: float,
    r: Sequence[float],
    t: Sequence[float],
) -> tuple[tuple[float, float, float], float]:
    """Apply scaled diagonal rotation and translation in a local triangle frame."""
    mu_v = _require_vec3(mu, "mu")
    r_v = _require_vec3(r, "r")
    t_v = _require_vec3(t, "t")
    s_f = _h.require_finite_number(s, "s")
    k_f = _h.require_finite_number(k, "k")
    out = (
        _h.require_finite_number(k_f * r_v[0] * mu_v[0] + t_v[0], "xform[0]"),
        _h.require_finite_number(k_f * r_v[1] * mu_v[1] + t_v[1], "xform[1]"),
        _h.require_finite_number(k_f * r_v[2] * mu_v[2] + t_v[2], "xform[2]"),
    )
    scale_out = _h.require_finite_number(k_f * s_f, "xform_scale")
    return out, scale_out


def oral_op(j: float) -> float:
    """Map effective jaw opening to oral socket opacity with deadzone at 0.10."""
    j_f = _h.require_finite_number(j, "j")
    return 0.0 if j_f <= 0.10 else min(1.0, (j_f - 0.10) / 0.25)


def check_rig(m: Mapping[str, Any]) -> dict[str, Any]:
    """Validate 4K dual-glasses capture rig metadata and return ok/issues report."""
    if not isinstance(m, Mapping):
        raise ValueError("m must be a mapping")
    for key in m:
        _h.require_str(key, "m key")

    issues: list[str] = []

    dur = _h.require_finite_number(m["dur"], "dur") if "dur" in m else 0.0
    if dur < 45:
        issues.append("DUR")

    h = _h.require_strict_int(m["h"], "h") if "h" in m else 0
    if h < 2160:
        issues.append("4K")

    goff = _h.require_bool(m["goff"], "goff") if "goff" in m else False
    gon = _h.require_bool(m["gon"], "gon") if "gon" in m else False
    if not (goff and gon):
        issues.append("GLASSES")

    ior = _h.require_finite_number(m["ior"], "ior") if "ior" in m else None
    if ior != 1.52:
        issues.append("IOR")

    recess = _h.require_finite_number(m["recess"], "recess") if "recess" in m else 0.0
    if not (24 <= recess <= 28):
        issues.append("ORAL")

    v1 = _h.require_strict_int(m["v1"], "v1") if "v1" in m else None
    fh = _h.require_strict_int(m["fh"], "fh") if "fh" in m else None
    if v1 != fh:
        issues.append("V1")

    return {"ok": not issues, "issues": issues}
