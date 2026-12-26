#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room Remotion INV2/3/16 Effect-ban AST gate, mechanical kebab theme-target verifier,
4-edge container-padding bleed solver, zero-runtime light-dark() CSS compiler (<= 64 KiB),
and RTL/Arabic ligature guard for Chaos Cut (+0 B L1).

Note: `STAGE_SAFE_X_MIN..STAGE_SAFE_X_MAX` (72..1008) is the Wave AST bleed-outer clamp
around the (540, 960) vertical stage; pass `safe_bounds=(144, 339, 936, 1581)` when
enforcing the tighter inner `framing.screen_center_1080x1920.stage_x_bounds_px` safe zone.
"""
from __future__ import annotations

import math
from pathlib import Path
import re
import sys
from typing import Any, Mapping, Sequence

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402

_BODY_Y_BOUNDS = house_standards.get("framing.screen_center_1080x1920.body_y_bounds_px")
STAGE_SAFE_X_MIN = 72
STAGE_SAFE_X_MAX = 1008
STAGE_SAFE_Y_MIN = int(_BODY_Y_BOUNDS[0])
STAGE_SAFE_Y_MAX = int(_BODY_Y_BOUNDS[1])
MAX_THEME_CSS_BYTES = 65536

BANNED_REACT_EFFECTS: tuple[str, ...] = (
    "useEffect",
    "useLayoutEffect",
    "useInsertionEffect",
    "useIsomorphicLayoutEffect",
)

PLURAL_CONTAINER_MAP: dict[str, str] = {
    "TabList": "tab",
    "BreadcrumbList": "breadcrumb",
    "RadioGroup": "radio",
}
SHARED_INDICATOR_MAP: dict[str, str] = {
    "Indicator": "checkbox-indicator",
}

_ACRONYM_BOUNDARY_RE = re.compile(r"([A-Z]+)([A-Z][a-z])")
_CAMEL_BOUNDARY_RE = re.compile(r"([a-z0-9])([A-Z])")
_CSS_IDENT_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]*$")
_CSS_UNSAFE_VAL_RE = re.compile(r"[;{}\r\n\x00]|/\*|\*/")
_REACT_IMPORT_RE = re.compile(r"import\s+(?:[A-Za-z_$][\w$]*\s*,\s*)?\{([^}]*)\}\s*from\s*['\"]react['\"]")
_ALIAS_ITEM_RE = re.compile(r"\b([A-Za-z_$][\w$]*)\s+as\s+([A-Za-z_$][\w$]*)")
_PHYSICAL_PROP_RE = re.compile(
    r"\b("
    r"leftIcon|rightIcon|paddingLeft|paddingRight|marginLeft|marginRight|borderLeft|borderRight"
    r"|padding-left|padding-right|margin-left|margin-right|border-left|border-right"
    r")\b"
)
_AR_CHAR_CLASS = r"\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF"
_ARABIC_SPAN_SPLIT_RE = re.compile(
    rf"<span\b[^<>]{{0,256}}>\s*(?:\{{\s*['\"`][{_AR_CHAR_CLASS}]['\"`]\s*\}}|[{_AR_CHAR_CLASS}])\s*</span>",
    re.IGNORECASE,
)
_ARABIC_SPLIT_CALL_RE = re.compile(
    rf"(?:[{_AR_CHAR_CLASS}][^;\n]{{0,40}}\.split\(\s*(?:\"\"|''|``)\s*\)"
    rf"|Array\.from\(\s*[\"'`][^\"'`]*[{_AR_CHAR_CLASS}][^\"'`]*[\"'`]"
    rf"|\[\s*\.\.\.\s*[\"'`][^\"'`]*[{_AR_CHAR_CLASS}][^\"'`]*[\"'`]\s*\])"
)
_REGEX_PREV_CHARS = frozenset("(,=:[!&|?{};~+-*%^<>")
_REGEX_PREV_KEYWORDS = frozenset(
    {"return", "case", "throw", "in", "of", "typeof", "yield", "await", "delete", "void", "new"}
)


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


def _strip_js_comments_and_strings(src: str, *, blank_strings: bool) -> str:
    """Linear O(N) JS/TS comment (and optional string literal) stripper preserving newlines."""
    out: list[str] = []
    i = 0
    n = len(src)
    while i < n:
        ch = src[i]
        if ch == "'" and 0 < i < n - 1 and src[i - 1].isalpha() and src[i + 1].isalpha():
            out.append(ch)
            i += 1
            continue
        if ch in ("'", '"', "`"):
            q = ch
            j = i + 1
            while j < n:
                sc = src[j]
                if sc == "\\" and j + 1 < n:
                    j += 2
                    continue
                if sc == q:
                    j += 1
                    break
                j += 1
            lit = src[i:j]
            if blank_strings:
                out.append("\n" * lit.count("\n") or "''")
            else:
                out.append(lit)
            i = j
            continue
        if ch == "/" and i + 1 < n and src[i + 1] == "/":
            nl = src.find("\n", i + 2)
            i = n if nl == -1 else nl
            continue
        if ch == "/" and i + 1 < n and src[i + 1] == "*":
            end = src.find("*/", i + 2)
            chunk = src[i:] if end == -1 else src[i : end + 2]
            out.append("\n" * chunk.count("\n") or " ")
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
                        closed = True
                        j += 1
                        break
                    j += 1
                if closed:
                    out.append("\n" * src[i:j].count("\n") if blank_strings else src[i:j])
                    i = j
                    continue
        out.append(ch)
        i += 1
    return "".join(out)


def to_kebab_case(identifier: str) -> str:
    s = _ACRONYM_BOUNDARY_RE.sub(r"\1-\2", (identifier or "").strip())
    s = _CAMEL_BOUNDARY_RE.sub(r"\1-\2", s)
    return re.sub(r"[^a-zA-Z0-9]+", "-", s).strip("-").lower()


def audit_remotion_react_effects(
    tsx_source: str,
    *,
    allowlisted_reasons: Sequence[str] = (),
) -> dict[str, Any]:
    if isinstance(allowlisted_reasons, (str, bytes)):
        raise ValueError("allowlisted_reasons must be a sequence of reason strings, not a bare string")

    raw_src = tsx_source or ""
    code_with_strings = _strip_js_comments_and_strings(raw_src, blank_strings=False)
    aliased_hooks: list[tuple[str, str]] = []
    banned_set = set(BANNED_REACT_EFFECTS)
    for m_imp in _REACT_IMPORT_RE.finditer(code_with_strings):
        for m_alias in _ALIAS_ITEM_RE.finditer(m_imp.group(1)):
            orig, local = m_alias.group(1), m_alias.group(2)
            if orig in banned_set:
                aliased_hooks.append((local, orig))

    code = _strip_js_comments_and_strings(raw_src, blank_strings=True)
    hits: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    targets = [(h, h) for h in BANNED_REACT_EFFECTS] + aliased_hooks
    for ident, canonical in targets:
        pat = re.compile(rf"\b{re.escape(ident)}(?:\s*\?\.)?\s*(?:<[^;{{}}()]{{0,64}}>)?\s*\(")
        for m in pat.finditer(code):
            line_no = code.count("\n", 0, m.start()) + 1
            key = (canonical, line_no)
            if key in seen:
                continue
            seen.add(key)
            hits.append(
                {
                    "hook": canonical,
                    "line": line_no,
                    "invariant": "INV2_INV3_INV16_EFFECT_BAN",
                    "replacement": "Derive state purely from useCurrentFrame()/interpolate() or ref/event callbacks.",
                }
            )
    hits.sort(key=lambda h: (h["line"], h["hook"]))
    justified = bool(allowlisted_reasons) and all(isinstance(r, str) and r.strip() for r in allowlisted_reasons)
    return {
        "ok": len(hits) == 0 or justified,
        "justifiedException": justified and len(hits) > 0,
        "violations": [] if justified else hits,
    }


def derive_and_validate_theme_target(
    component_name: str,
    part_name: str | None = None,
    *,
    prefix: str = "caliber",
    candidate_selector: str = "",
) -> dict[str, Any]:
    pref = (prefix or "").strip()
    if not _CSS_IDENT_RE.match(pref):
        return {"ok": False, "expected": "", "candidate": candidate_selector, "code": "INVALID_THEME_PREFIX"}
    comp = (component_name or "").strip()
    if not comp:
        return {"ok": False, "expected": "", "candidate": candidate_selector, "code": "EMPTY_COMPONENT_NAME"}

    if comp in PLURAL_CONTAINER_MAP:
        base_slug = PLURAL_CONTAINER_MAP[comp]
    elif comp in SHARED_INDICATOR_MAP:
        base_slug = SHARED_INDICATOR_MAP[comp]
    else:
        base_slug = to_kebab_case(comp)

    part_raw = (part_name or "").strip()
    part_slug = to_kebab_case(part_raw) if part_raw else ""
    expected = f"{pref}-{base_slug}" + (f"-{part_slug}" if part_slug else "")
    cand = (candidate_selector or expected).strip().lstrip(".")
    run_together_comp = f"{pref}-{comp.lower()}" + (f"-{part_slug}" if part_slug else "")
    run_together_part = f"{pref}-{base_slug}-{part_raw.lower()}" if part_raw else ""
    run_together_both = f"{pref}-{comp.lower()}-{part_raw.lower()}" if part_raw else ""
    if cand != expected:
        is_run_together = (
            (cand == run_together_comp and "-" in base_slug)
            or (bool(part_slug) and cand in (run_together_part, run_together_both) and ("-" in part_slug or "-" in base_slug))
        )
        reason = "SILENT_RUN_TOGETHER_COMPOUND_TARGET" if is_run_together else "THEME_TARGET_MISMATCH"
        return {"ok": False, "expected": expected, "candidate": cand, "code": reason}
    return {"ok": True, "expected": expected, "candidate": cand, "code": "OK"}


def compile_zero_runtime_theme_css(
    theme_name: str,
    token_tuples: Mapping[str, Sequence[str]],
    *,
    layer_name: str = "caliber-base",
    max_css_bytes: int = MAX_THEME_CSS_BYTES,
) -> str:
    if not _CSS_IDENT_RE.match((theme_name or "").strip()):
        raise ValueError(f"INVALID_THEME_NAME:{theme_name!r}")
    if not _CSS_IDENT_RE.match((layer_name or "").strip()):
        raise ValueError(f"INVALID_LAYER_NAME:{layer_name!r}")
    if isinstance(max_css_bytes, bool) or not isinstance(max_css_bytes, int) or max_css_bytes <= 0:
        raise ValueError("max_css_bytes must be a positive int")
    if not token_tuples:
        raise ValueError("token_tuples cannot be empty")

    clean_theme = theme_name.strip()
    clean_layer = layer_name.strip()
    lines = [f"@layer {clean_layer} {{", f"  :root[data-theme='{clean_theme}'] {{", "    color-scheme: light dark;"]
    seen_vars: set[str] = set()
    for tok_name, pair in sorted(token_tuples.items()):
        if not isinstance(tok_name, str) or not tok_name.strip():
            raise ValueError("EMPTY_TOKEN_NAME_FORBIDDEN")
        if not isinstance(pair, Sequence) or isinstance(pair, (str, bytes)) or len(pair) != 2:
            raise ValueError(f"DARK_ONLY_OR_SINGLE_MODE_FORBIDDEN:{tok_name}")
        light_v, dark_v = str(pair[0]).strip(), str(pair[1]).strip()
        if not light_v or not dark_v:
            raise ValueError(f"EMPTY_MODE_TOKEN_FORBIDDEN:{tok_name}")
        if _CSS_UNSAFE_VAL_RE.search(light_v) or _CSS_UNSAFE_VAL_RE.search(dark_v):
            raise ValueError(f"UNSAFE_CSS_VALUE_FORBIDDEN:{tok_name}")
        slug = to_kebab_case(tok_name)
        if not slug:
            raise ValueError(f"INVALID_TOKEN_NAME:{tok_name!r}")
        css_var = f"--{slug}"
        if css_var in seen_vars:
            raise ValueError(f"DUPLICATE_CSS_TOKEN:{css_var}")
        seen_vars.add(css_var)
        lines.append(f"    {css_var}: light-dark({light_v}, {dark_v});")
    lines.extend(["  }", "}"])
    compiled = "\n".join(lines) + "\n"
    byte_len = len(compiled.encode("utf-8"))
    if byte_len > max_css_bytes:
        raise ValueError(f"THEME_CSS_BLOAT_EXCEEDED:{byte_len}>{max_css_bytes}")
    return compiled


def compute_container_edge_bleed(
    padding_inline_start: int,
    padding_inline_end: int,
    padding_block_start: int,
    padding_block_end: int,
    *,
    card_bbox_xyxy: tuple[int, int, int, int] = (96, 380, 984, 1540),
    safe_bounds: tuple[int, int, int, int] | None = None,
) -> dict[str, Any]:
    for name, val in (
        ("padding_inline_start", padding_inline_start),
        ("padding_inline_end", padding_inline_end),
        ("padding_block_start", padding_block_start),
        ("padding_block_end", padding_block_end),
    ):
        if not _is_finite_real(val) or float(val) < 0:
            raise ValueError(f"INVALID_PADDING:{name}")
    if len(card_bbox_xyxy) != 4 or not all(_is_finite_real(v) for v in card_bbox_xyxy):
        raise ValueError("INVALID_CARD_BBOX")
    x0, y0, x1, y1 = card_bbox_xyxy
    if x1 <= x0 or y1 <= y0:
        raise ValueError("INVALID_CARD_BBOX")

    bounds = safe_bounds if safe_bounds is not None else (
        STAGE_SAFE_X_MIN,
        STAGE_SAFE_Y_MIN,
        STAGE_SAFE_X_MAX,
        STAGE_SAFE_Y_MAX,
    )
    if len(bounds) != 4 or not all(_is_finite_real(v) for v in bounds):
        raise ValueError("INVALID_SAFE_BOUNDS")
    sx0, sy0, sx1, sy1 = bounds
    if sx1 <= sx0 or sy1 <= sy0:
        raise ValueError("INVALID_SAFE_BOUNDS")

    bx0 = x0 - padding_inline_start
    bx1 = x1 + padding_inline_end
    by0 = y0 - padding_block_start
    by1 = y1 + padding_block_end
    within_safe = bx0 >= sx0 and bx1 <= sx1 and by0 >= sy0 and by1 <= sy1
    return {
        "withinSafeStage": within_safe,
        "bleedBboxXyxy": (bx0, by0, bx1, by1),
        "clampedBboxXyxy": (max(bx0, sx0), max(by0, sy0), min(bx1, sx1), min(by1, sy1)),
        "cssVars": {
            "--container-padding-inline-start": f"{padding_inline_start}px",
            "--container-padding-inline-end": f"{padding_inline_end}px",
            "--container-padding-block-start": f"{padding_block_start}px",
            "--container-padding-block-end": f"{padding_block_end}px",
            "margin-inline-start": "calc(-1 * var(--container-padding-inline-start))",
            "margin-inline-end": "calc(-1 * var(--container-padding-inline-end))",
            "margin-block-start": "calc(-1 * var(--container-padding-block-start))",
            "margin-block-end": "calc(-1 * var(--container-padding-block-end))",
        },
    }


def audit_rtl_logical_props_and_arabic_spans(source_text: str) -> list[str]:
    src = _strip_js_comments_and_strings(source_text or "", blank_strings=False)
    errs: list[str] = []
    for match in _PHYSICAL_PROP_RE.finditer(src):
        errs.append(f"PHYSICAL_PROP_FORBIDDEN:{match.group(1)}")
    if _ARABIC_SPAN_SPLIT_RE.search(src):
        errs.append("ARABIC_PER_CHAR_SPAN_LIGATURE_BREAK")
    if _ARABIC_SPLIT_CALL_RE.search(src):
        errs.append("ARABIC_STRING_SPLIT_LIGATURE_BREAK")
    return errs
