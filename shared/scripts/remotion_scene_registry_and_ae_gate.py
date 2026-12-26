#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Two-tier Remotion scene & AE-equivalent compiler, Arabic RTL guard & (540,960) safe-stage gate.

Pure stdlib, zero network calls. Enforces 30->60fps normalization, Remotion <5.0.0 hold,
Drift anti-jitter, connected Arabic shaping, <bdi dir="ltr"> isolation, and vertical 9:16
safe-stage bounds sourced from shared/house-standards.json.
"""
from __future__ import annotations

import math
from pathlib import Path
import re
import sys
from typing import Any, Mapping

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402

REMOTION_MAJOR_HOLD = 5
_STAGE_CFG = house_standards.get("framing.screen_center_1080x1920")
STAGE_CENTER_9X16 = (float(_STAGE_CFG["target_cx_px"]), float(_STAGE_CFG["target_cy_px"]))
STAGE_X_BOUNDS_9X16 = (float(_STAGE_CFG["stage_x_bounds_px"][0]), float(_STAGE_CFG["stage_x_bounds_px"][1]))
BODY_Y_BOUNDS_9X16 = (float(_STAGE_CFG["body_y_bounds_px"][0]), float(_STAGE_CFG["body_y_bounds_px"][1]))
COMPANION_LEFT_MAX_X_9X16 = float(_STAGE_CFG["pixel_companion_left_content_max_x_px"])

_BAD_TS_FACTORY_RE = re.compile(r"<\s*transitionSeries\.transition\b")
_NON_DET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("BANNED_MATH_RANDOM", re.compile(r"\bMath\.random\s*\(")),
    ("BANNED_DATE_NOW", re.compile(r"\bDate\.now\s*\(")),
    ("BANNED_TIMER", re.compile(r"\b(?:setTimeout|setInterval)\s*\(")),
    ("BANNED_LAYOUT_ANIM", re.compile(r"\b(?:top|left|right|bottom)\s*:\s*(?:interpolate\s*\(|`\$\{)")),
)
_WILL_CHANGE_RE = re.compile(r"""willChange\s*:\s*["']transform["']""")
_SEEDED_RAND_RE = re.compile(r"\b(?:random|noise2D)\s*\(")
_CSS_GRADIENT_RE = re.compile(r"\b(?:linear|radial)-gradient\s*\(", re.IGNORECASE)
_AR_CHAR_CLASS = r"\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF"
_ARABIC_TEXT_RE = re.compile(rf"[{_AR_CHAR_CLASS}]")
_ARABIC_CHAR_SPLIT_RE = re.compile(rf"""[{_AR_CHAR_CLASS}][^;\n]{{0,40}}\.split\(\s*["']{{2}}\s*\)""")
_ARABIC_ARRAY_FROM_RE = re.compile(rf"""Array\.from\(\s*["'`][^"'`]*[{_AR_CHAR_CLASS}][^"'`]*["'`]""")
_LATIN_CALLOUT_RE = re.compile(r"\b[A-Z][A-Za-z0-9_+-]{2,}\b")
_BDI_LTR_RE = re.compile(r"""<bdi\s+dir=["']ltr["'][^>]*>.*?</bdi>""", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_EXACT_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.-]+)?$")


def _is_finite_real(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def check_remotion_version_hold(package_json: Mapping[str, Any]) -> dict[str, Any]:
    """Enforce exact pinned Remotion dependencies strictly below major 5.0.0."""
    findings: list[str] = []
    checked: dict[str, str] = {}
    for section in ("dependencies", "devDependencies", "peerDependencies"):
        deps = package_json.get(section)
        if not isinstance(deps, Mapping):
            continue
        for name, raw_spec in deps.items():
            if name != "remotion" and not str(name).startswith("@remotion/"):
                continue
            spec = str(raw_spec).strip()
            checked[str(name)] = spec
            m = _EXACT_SEMVER_RE.match(spec)
            if not m:
                findings.append(f"UNPINNED_REMOTION_SPEC:{name}={spec}")
                continue
            major = int(m.group(1))
            if major >= REMOTION_MAJOR_HOLD:
                findings.append(f"REMOTION_MAJOR_HOLD_VIOLATION:{name}={spec}>={REMOTION_MAJOR_HOLD}.0.0")
    return {"ok": len(findings) == 0, "hold_below_major": REMOTION_MAJOR_HOLD, "checked": checked, "findings": findings}


def clamp_box_to_safe_stage(
    box: Mapping[str, Any],
    *,
    width: int = 1080,
    height: int = 1920,
) -> dict[str, float]:
    """Clamp a 9:16 box into the symmetric (540, 960) safe stage and companion clearance."""
    if width != 1080 or height != 1920:
        raise ValueError(f"Unsupported canvas {width}x{height}; expected 1080x1920")
    x0_raw, x1_raw = box.get("x_min"), box.get("x_max")
    y0_raw, y1_raw = box.get("y_min", BODY_Y_BOUNDS_9X16[0]), box.get("y_max", BODY_Y_BOUNDS_9X16[1])
    if not all(_is_finite_real(v) for v in (x0_raw, x1_raw, y0_raw, y1_raw)):
        raise ValueError(f"Box coordinates must be finite numbers: {box!r}")
    x_hi = COMPANION_LEFT_MAX_X_9X16 if box.get("role") == "companion_lower_card" else STAGE_X_BOUNDS_9X16[1]
    x0 = max(STAGE_X_BOUNDS_9X16[0], min(x_hi, float(x0_raw)))
    x1 = max(x0, min(x_hi, float(x1_raw)))
    y0 = max(BODY_Y_BOUNDS_9X16[0], min(BODY_Y_BOUNDS_9X16[1], float(y0_raw)))
    y1 = max(y0, min(BODY_Y_BOUNDS_9X16[1], float(y1_raw)))
    return {"x_min": x0, "x_max": x1, "y_min": y0, "y_max": y1}


def validate_two_tier_component_contract(spec: Mapping[str, Any], *, fps: int = 30) -> dict[str, Any]:
    """Validate animation vs ui_primitive contracts, fps/30 scaling, and TransitionSeries factory."""
    if isinstance(fps, bool) or not isinstance(fps, int) or fps <= 0:
        raise ValueError("fps must be a positive integer")
    if not isinstance(spec, Mapping):
        raise ValueError("spec must be a mapping")
    errors: list[str] = []
    tier = str(spec.get("tier", "")).strip()
    props = spec.get("props")
    props_map = props if isinstance(props, Mapping) else {}
    tsx = str(spec.get("tsx", ""))

    if tier not in ("animation", "ui_primitive"):
        errors.append(f"INVALID_TIER:{tier}")
    elif tier == "ui_primitive" and any(str(k).lower() == "speed" for k in props_map):
        errors.append("UI_PRIMITIVE_FORBIDS_SPEED")

    scaled_frames = None
    if tier == "animation":
        ref_frames = props_map.get("duration_30fps")
        if isinstance(ref_frames, bool) or not isinstance(ref_frames, int) or ref_frames <= 0:
            errors.append("ANIMATION_MISSING_REF_DURATION_30FPS")
        else:
            scaled_frames = round(ref_frames * fps / 30.0)

    if _BAD_TS_FACTORY_RE.search(tsx):
        errors.append("TRANSITION_SERIES_LOWERCASE_FACTORY")

    return {"ok": len(errors) == 0, "tier": tier, "fps": fps, "scaled_duration_frames": scaled_frames, "errors": errors}


def audit_ae_determinism_and_drift(
    tsx_source: str,
    *,
    headless_cpu: bool = False,
    uses_webgl2_shader: bool = False,
) -> dict[str, Any]:
    """Enforce AE->Remotion determinism, single-container Drift willChange, and CPU gradient fallback."""
    findings: list[str] = []
    for code, pat in _NON_DET_PATTERNS:
        if pat.search(tsx_source):
            findings.append(code)

    wc_count = len(_WILL_CHANGE_RE.findall(tsx_source))
    if wc_count > 1:
        findings.append(f"MULTI_WILL_CHANGE_JITTER:{wc_count}")

    if headless_cpu and uses_webgl2_shader and not _CSS_GRADIENT_RE.search(tsx_source):
        findings.append("MISSING_CPU_GRADIENT_FALLBACK")

    return {
        "ok": len(findings) == 0,
        "will_change_count": wc_count,
        "uses_seeded_random": bool(_SEEDED_RAND_RE.search(tsx_source)),
        "findings": findings,
    }


def audit_arabic_rtl_and_safe_stage(
    tsx_source: str,
    boxes: list[dict[str, Any]] | None = None,
    *,
    width: int = 1080,
    height: int = 1920,
) -> dict[str, Any]:
    """Block Arabic char-level splits, enforce <bdi dir='ltr'> on Latin tokens, and check (540,960) stage."""
    findings: list[str] = []
    if width != 1080 or height != 1920:
        findings.append(f"UNSUPPORTED_CANVAS:{width}x{height}")

    if _ARABIC_CHAR_SPLIT_RE.search(tsx_source) or _ARABIC_ARRAY_FROM_RE.search(tsx_source):
        findings.append("ARABIC_CHAR_SPLIT_SHATTERS_SHAPING")

    if _ARABIC_TEXT_RE.search(tsx_source):
        stripped = _BDI_LTR_RE.sub("", tsx_source)
        for line in stripped.splitlines():
            visible = _TAG_RE.sub(" ", line)
            if _ARABIC_TEXT_RE.search(visible) and _LATIN_CALLOUT_RE.search(visible):
                findings.append("MISSING_BDI_LTR_ISOLATION")
                break

    for b in boxes or []:
        name = str(b.get("name", "box"))
        x0_raw = b.get("x_min")
        x1_raw = b.get("x_max")
        if not (_is_finite_real(x0_raw) and _is_finite_real(x1_raw)):
            findings.append(f"SAFE_STAGE_VIOLATION:{name}")
            continue
        x0, x1 = float(x0_raw), float(x1_raw)
        if x1 < x0 or x0 < STAGE_X_BOUNDS_9X16[0] or x1 > STAGE_X_BOUNDS_9X16[1]:
            findings.append(f"SAFE_STAGE_VIOLATION:{name}")
        if "y_min" in b or "y_max" in b:
            y0_raw = b.get("y_min", BODY_Y_BOUNDS_9X16[0])
            y1_raw = b.get("y_max", BODY_Y_BOUNDS_9X16[1])
            if (
                not (_is_finite_real(y0_raw) and _is_finite_real(y1_raw))
                or float(y1_raw) < float(y0_raw)
                or float(y0_raw) < BODY_Y_BOUNDS_9X16[0]
                or float(y1_raw) > BODY_Y_BOUNDS_9X16[1]
            ):
                findings.append(f"SAFE_STAGE_Y_VIOLATION:{name}")
        if b.get("role") == "companion_lower_card" and x1 > COMPANION_LEFT_MAX_X_9X16:
            findings.append(f"COMPANION_CLEARANCE_VIOLATION:{name}")

    return {"ok": len(findings) == 0, "stage_center": STAGE_CENTER_9X16, "findings": findings}
