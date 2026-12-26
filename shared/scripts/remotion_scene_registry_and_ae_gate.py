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
    ("BANNED_MATH_RANDOM", re.compile(r"\bMath\.random\b")),
    ("BANNED_DATE_NOW", re.compile(r"\bDate\.now\b")),
    ("BANNED_TIMER", re.compile(r"\b(?:setTimeout|setInterval)\s*\(")),
    ("BANNED_LAYOUT_ANIM", re.compile(r"\b(?:top|left|right|bottom)\s*:\s*(?:interpolate\s*\(|`\$\{)")),
)
_WILL_CHANGE_RE = re.compile(r"""willChange\s*:\s*["'][^"']*\btransform\b[^"']*["']""")
_SEEDED_RAND_RE = re.compile(r"\b(?:random|noise2D)\s*\(")
_CSS_GRADIENT_RE = re.compile(r"\b(?:linear|radial)-gradient\s*\(", re.IGNORECASE)
_AR_CHAR_CLASS = r"\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF"
_ARABIC_TEXT_RE = re.compile(rf"[{_AR_CHAR_CLASS}]")
_ARABIC_CHAR_SPLIT_RE = re.compile(rf"""[{_AR_CHAR_CLASS}][^;\n]{{0,40}}\s*\.split\(\s*(?:""|''|``)\s*\)""")
_ARABIC_ARRAY_FROM_RE = re.compile(rf"""Array\.from\(\s*["'`][^"'`]*[{_AR_CHAR_CLASS}][^"'`]*["'`]""")
_ARABIC_SPREAD_RE = re.compile(rf"""\[\s*\.\.\.\s*["'`][^"'`]*[{_AR_CHAR_CLASS}][^"'`]*["'`]\s*\]""")
_ARABIC_VAR_BIND_RE = re.compile(rf"""\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*["'`][^"'`]*[{_AR_CHAR_CLASS}][^"'`]*["'`]""")
_LATIN_CALLOUT_RE = re.compile(r"\b(?:[A-Z]{2,}|[A-Za-z][A-Za-z0-9_+-]{2,})\b")
_BDI_OPEN_RE = re.compile(r"""<bdi\b([^>]*)>""", re.IGNORECASE)
_BDI_CLOSE_RE = re.compile(r"""</bdi\s*>""", re.IGNORECASE)
_DIR_ATTR_RE = re.compile(r"""(?:^|\s)dir\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s/>]+))""", re.IGNORECASE)
_EXACT_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.-]+)?$")
_NPM_ALIAS_RE = re.compile(r"^npm:(.+?)@(.+)$", re.IGNORECASE)
_REGEX_PREV_CHARS = frozenset("(,=:[!&|?{};~+-*%^<>")
_REGEX_PREV_KEYWORDS = frozenset({"return", "case", "throw", "in", "of", "typeof", "yield", "await", "delete", "void", "new"})
_PKG_TAIL_RE = re.compile(r"^(?:(?:[^@/][^/]*|\*\*)/)*(@[^/@>]+/[^/@>]+|[^/@>]+)(?:@.*)?$")


def _is_finite_real(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _prev_sig_token(out: list[str]) -> tuple[str, str]:
    idx = len(out) - 1
    while idx >= 0 and out[idx].isspace():
        idx -= 1
    if idx < 0:
        return "", ""
    ch = out[idx]
    if ch.isalnum() or ch in "_$":
        end = idx + 1
        while idx >= 0 and (out[idx].isalnum() or out[idx] in "_$"):
            idx -= 1
        return ch, "".join(out[idx + 1 : end])
    return ch, ""


def _strip_js_comments(src: str) -> str:
    """Strip // and /* */ comments while preserving strings, contractions, and regex literals."""
    out: list[str] = []
    i = 0
    n = len(src)
    quote: str | None = None
    while i < n:
        ch = src[i]
        if quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(src[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch == "'" and 0 < i < n - 1 and src[i - 1].isalpha() and src[i + 1].isalpha():
            out.append(ch)
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and src[i + 1] == "/":
            nl = src.find("\n", i + 2)
            i = n if nl == -1 else nl
            continue
        if ch == "/" and i + 1 < n and src[i + 1] == "*":
            end = src.find("*/", i + 2)
            out.append(" ")
            i = n if end == -1 else end + 2
            continue
        if ch == "/" and i + 1 < n:
            prev_ch, prev_kw = _prev_sig_token(out)
            if prev_ch == "" or prev_ch in _REGEX_PREV_CHARS or prev_kw in _REGEX_PREV_KEYWORDS:
                j = i + 1
                in_class = False
                closed = False
                while j < n and src[j] != "\n":
                    rc = src[j]
                    if rc == "\\" and j + 1 < n:
                        j += 2
                        continue
                    if rc == "[":
                        in_class = True
                    elif rc == "]":
                        in_class = False
                    elif rc == "/" and not in_class:
                        j += 1
                        closed = True
                        break
                    j += 1
                if closed:
                    out.append(src[i:j])
                    i = j
                    continue
        out.append(ch)
        i += 1
    return "".join(out)


def _extract_selector_pkg_name(raw_key: str, parent_pkg: str | None) -> str:
    if raw_key == "." and parent_pkg:
        return parent_pkg
    seg = raw_key.rsplit(">", 1)[-1].strip()
    m = _PKG_TAIL_RE.match(seg)
    return (m.group(1) if m else seg).strip()


def _check_remotion_dep_entry(
    name: str,
    raw_spec: Any,
    checked: dict[str, str],
    findings: list[str],
    section: str,
    *,
    parent_pkg: str | None = None,
) -> None:
    resolved_name = _extract_selector_pkg_name(name, parent_pkg)
    if isinstance(raw_spec, Mapping):
        for k, v in raw_spec.items():
            _check_remotion_dep_entry(str(k), v, checked, findings, section, parent_pkg=resolved_name)
        return
    spec = str(raw_spec).strip()
    alias_m = _NPM_ALIAS_RE.match(spec)
    target_name = (alias_m.group(1) if alias_m else resolved_name).strip().lower()
    ver_spec = (alias_m.group(2) if alias_m else spec).strip()
    if target_name != "remotion" and not target_name.startswith("@remotion/"):
        return
    label = f"{section}:{resolved_name}" if (alias_m or section != "dependencies") else resolved_name
    checked[label] = spec
    m = _EXACT_SEMVER_RE.match(ver_spec)
    if not m:
        findings.append(f"UNPINNED_REMOTION_SPEC:{label}={spec}")
        return
    major = int(m.group(1))
    if major >= REMOTION_MAJOR_HOLD:
        findings.append(f"REMOTION_MAJOR_HOLD_VIOLATION:{label}={spec}>={REMOTION_MAJOR_HOLD}.0.0")


def check_remotion_version_hold(package_json: Mapping[str, Any]) -> dict[str, Any]:
    """Enforce exact pinned Remotion dependencies strictly below major 5.0.0 across all lock sections."""
    findings: list[str] = []
    checked: dict[str, str] = {}
    for section in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies", "overrides", "resolutions"):
        deps = package_json.get(section)
        if not isinstance(deps, Mapping):
            continue
        for name, raw_spec in deps.items():
            _check_remotion_dep_entry(str(name), raw_spec, checked, findings, section)
    pnpm_cfg = package_json.get("pnpm")
    if isinstance(pnpm_cfg, Mapping) and isinstance(pnpm_cfg.get("overrides"), Mapping):
        for name, raw_spec in pnpm_cfg["overrides"].items():
            _check_remotion_dep_entry(str(name), raw_spec, checked, findings, "pnpm.overrides")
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
    if props is not None and not isinstance(props, Mapping):
        errors.append("INVALID_PROPS_TYPE")
        props_map: Mapping[str, Any] = {}
    else:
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
            scaled_frames = max(1, round(ref_frames * fps / 30.0))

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
    code = _strip_js_comments(tsx_source)
    findings: list[str] = []
    for err_code, pat in _NON_DET_PATTERNS:
        if pat.search(code):
            findings.append(err_code)

    wc_count = len(_WILL_CHANGE_RE.findall(code))
    if wc_count > 1:
        findings.append(f"MULTI_WILL_CHANGE_JITTER:{wc_count}")

    if headless_cpu and uses_webgl2_shader and not _CSS_GRADIENT_RE.search(code):
        findings.append("MISSING_CPU_GRADIENT_FALLBACK")

    return {
        "ok": len(findings) == 0,
        "will_change_count": wc_count,
        "uses_seeded_random": bool(_SEEDED_RAND_RE.search(code)),
        "findings": findings,
    }


def _strip_jsx_tags(line: str) -> str:
    """Linear O(N) JSX/HTML tag stripper supporting nested braces without swallowing JS comparisons."""
    out: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        if line[i] == "<" and i + 1 < n and (line[i + 1].isalpha() or line[i + 1] == "/"):
            j = i + 1
            if line[j] == "/":
                j += 1
            if j < n and line[j].isalpha():
                while j < n and (line[j].isalnum() or line[j] in "_.-"):
                    j += 1
                if j < n and line[j] in " \t\r\n/>":
                    quote: str | None = None
                    brace = 0
                    valid = True
                    while j < n:
                        c = line[j]
                        if quote:
                            if c == "\\" and j + 1 < n:
                                j += 2
                                continue
                            if c == quote:
                                quote = None
                            j += 1
                            continue
                        if c in ('"', "'"):
                            quote = c
                            j += 1
                            continue
                        if c == "{":
                            brace += 1
                            j += 1
                            continue
                        if c == "}":
                            if brace == 0:
                                valid = False
                                break
                            brace -= 1
                            j += 1
                            continue
                        if brace == 0 and c in ("<", "&", "|", "?", ";"):
                            valid = False
                            break
                        if brace == 0 and c == ">":
                            j += 1
                            break
                        j += 1
                    else:
                        out.append(line[i:])
                        break
                    if valid and quote is None and brace == 0:
                        out.append(" ")
                        i = j
                        continue
        out.append(line[i])
        i += 1
    return "".join(out)


def _strip_strict_bdi_ltr_spans(line: str) -> str:
    """Remove only single-line, closed, non-nested, non-Arabic, single-dir='ltr' <bdi> spans."""
    tokens: list[tuple[int, int, str, str]] = []
    for m in _BDI_OPEN_RE.finditer(line):
        if m.group(1).rstrip().endswith("/"):
            continue
        tokens.append((m.start(), m.end(), "open", m.group(1)))
    for m in _BDI_CLOSE_RE.finditer(line):
        tokens.append((m.start(), m.end(), "close", ""))
    tokens.sort(key=lambda t: t[0])

    remove_ranges: list[tuple[int, int]] = []
    stack: list[list[Any]] = []
    for start, end, kind, attrs in tokens:
        if kind == "open":
            if stack:
                stack[-1][3] = True
            dir_vals = [next(g for g in dm.groups() if g is not None).strip().lower() for dm in _DIR_ATTR_RE.finditer(attrs)]
            is_valid_ltr = (len(dir_vals) == 1 and dir_vals[0] == "ltr")
            stack.append([start, end, is_valid_ltr, False])
        elif stack:
            open_start, open_end, is_valid_ltr, had_nested = stack.pop()
            if is_valid_ltr and not had_nested and not stack and not _ARABIC_TEXT_RE.search(line[open_end:start]):
                remove_ranges.append((open_start, end))

    if not remove_ranges:
        return line
    out: list[str] = []
    cursor = 0
    for r0, r1 in sorted(remove_ranges):
        if r0 < cursor:
            continue
        out.append(line[cursor:r0])
        cursor = r1
    out.append(line[cursor:])
    return "".join(out)


def _has_arabic_char_split(code: str) -> bool:
    if _ARABIC_CHAR_SPLIT_RE.search(code) or _ARABIC_ARRAY_FROM_RE.search(code) or _ARABIC_SPREAD_RE.search(code):
        return True
    for var_name in _ARABIC_VAR_BIND_RE.findall(code):
        esc = re.escape(var_name)
        if re.search(rf"""\b{esc}\s*\.split\(\s*(?:""|''|``)\s*\)|Array\.from\(\s*{esc}\s*\)|\[\s*\.\.\.\s*{esc}\s*\]""", code):
            return True
    return False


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

    code = _strip_js_comments(tsx_source)
    if _has_arabic_char_split(code):
        findings.append("ARABIC_CHAR_SPLIT_SHATTERS_SHAPING")

    if _ARABIC_TEXT_RE.search(code):
        for line in code.splitlines():
            if not _ARABIC_TEXT_RE.search(line):
                continue
            unisolated = _strip_strict_bdi_ltr_spans(line)
            visible = _strip_jsx_tags(unisolated)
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
