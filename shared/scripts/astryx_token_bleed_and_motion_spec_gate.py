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
_CSS_UNSAFE_VAL_RE = re.compile(r"[\x00-\x1f\x7f\u2028\u2029;{}\\\'\"`<>]|/\*|\*/|\burl\s*\(", re.IGNORECASE)
_REACT_NAMED_IMPORT_RE = re.compile(
    r"import\s+(?:([A-Za-z_$][\w$]*)\s*,\s*)?\{([^}]*)\}\s*from\s*['\"]react['\"]"
)
_REACT_DEFAULT_OR_NS_IMPORT_RE = re.compile(
    r"import\s+(?:\*\s+as\s+)?([A-Za-z_$][\w$]*)\s*(?:,\s*\{[^}]*\})?\s*from\s*['\"]react['\"]"
)
_REACT_REQUIRE_NS_RE = re.compile(
    r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*require\s*\(\s*['\"]react['\"]\s*\)"
)
_REACT_REQUIRE_DESTRUCT_RE = re.compile(
    r"\b(?:const|let|var)\s*\{([^}]*)\}\s*=\s*require\s*\(\s*['\"]react['\"]\s*\)"
)
_DESTRUCT_ITEM_RE = re.compile(r"\b([A-Za-z_$][\w$]*)(?:\s*:\s*([A-Za-z_$][\w$]*))?")
_ALIAS_ITEM_RE = re.compile(r"\b([A-Za-z_$][\w$]*)\s+as\s+([A-Za-z_$][\w$]*)")
_JS_EXPR_KW_BEFORE_QUOTE = frozenset(
    {
        "return",
        "case",
        "throw",
        "in",
        "of",
        "typeof",
        "yield",
        "await",
        "delete",
        "void",
        "new",
        "from",
        "import",
        "export",
    }
)
_PHYSICAL_PROP_RE = re.compile(
    r"\b("
    r"leftIcon|rightIcon|paddingLeft|paddingRight|marginLeft|marginRight|borderLeft|borderRight"
    r"|borderLeftColor|borderRightColor|borderLeftWidth|borderRightWidth|borderLeftStyle|borderRightStyle"
    r"|borderTopLeftRadius|borderTopRightRadius|borderBottomLeftRadius|borderBottomRightRadius"
    r"|padding-left|padding-right|margin-left|margin-right|border-left|border-right"
    r"|border-left-color|border-right-color|border-left-width|border-right-width"
    r"|border-left-style|border-right-style"
    r"|border-top-left-radius|border-top-right-radius|border-bottom-left-radius|border-bottom-right-radius"
    r")\b"
)
_DIRECTIONAL_VALUE_PROP_RE = re.compile(
    r"""\b(float|clear|textAlign|text-align)\s*(?:=|:)\s*(?:\{\s*)?['"`]?(left|right)['"`]?\b""",
    re.IGNORECASE,
)
_AR_CHAR_CLASS = r"\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF"
_AR_BASE_CLASS = r"\u0621-\u063A\u0641-\u064A\u066E-\u06D5\u06EE-\u06EF\u06FA-\u06FC\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF"
_AR_MARK_CLASS = r"\u0640\u064B-\u065F\u0670\u06D6-\u06ED"
_ARABIC_SINGLE_CHAR_INNER_RE = re.compile(
    rf"^\s*(?:\{{\s*['\"`][{_AR_BASE_CLASS}][{_AR_MARK_CLASS}]*['\"`]\s*\}}|[{_AR_BASE_CLASS}][{_AR_MARK_CLASS}]*)\s*$"
)
_ARABIC_SPLIT_CALL_RE = re.compile(
    rf"(?:[{_AR_CHAR_CLASS}][^;\n]{{0,40}}\.split\(\s*(?:\"\"|''|``)\s*\)"
    rf"|Array\.from\(\s*[\"'`][^\"'`{_AR_CHAR_CLASS}]*[{_AR_CHAR_CLASS}][^\"'`]*[\"'`]"
    rf"|\[\s*\.\.\.\s*[\"'`][^\"'`{_AR_CHAR_CLASS}]*[{_AR_CHAR_CLASS}][^\"'`]*[\"'`]\s*\])"
)
_REGEX_PREV_CHARS = frozenset("(,=:[!&|?{;~+-*%^")
_REGEX_PREV_KEYWORDS = frozenset(
    {"return", "case", "throw", "in", "of", "typeof", "yield", "await", "delete", "void", "new"}
)


def _is_finite_real(val: Any) -> bool:
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        return False
    try:
        return math.isfinite(float(val))
    except (OverflowError, TypeError, ValueError):
        return False


def _css_value_is_safe(val: str) -> bool:
    if not val or _CSS_UNSAFE_VAL_RE.search(val):
        return False
    depth = 0
    for ch in val:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return False
        elif ch == "," and depth == 0:
            return False
    return depth == 0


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
    """Linear O(N) JS/TS comment (and optional string literal) stripper preserving template `${...}` code."""
    out: list[str] = []
    i = 0
    n = len(src)
    tpl_stack: list[int] = []
    while i < n:
        ch = src[i]
        if ch == "'" and i > 0 and src[i - 1].isalpha():
            _, prev_kw = _prev_sig_token(out)
            if prev_kw not in _JS_EXPR_KW_BEFORE_QUOTE:
                out.append(ch)
                i += 1
                continue
        if ch in ("'", '"'):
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
            out.append(("\n" * lit.count("\n") or "''") if blank_strings else lit)
            i = j
            continue
        if ch == "`":
            out.append(" " if blank_strings else "`")
            i += 1
            while i < n:
                tc = src[i]
                if tc == "\\" and i + 1 < n:
                    if not blank_strings:
                        out.append(src[i : i + 2])
                    i += 2
                    continue
                if tc == "$" and i + 1 < n and src[i + 1] == "{":
                    out.append("${")
                    tpl_stack.append(0)
                    i += 2
                    break
                if tc == "`":
                    out.append(" " if blank_strings else "`")
                    i += 1
                    break
                if not blank_strings or tc == "\n":
                    out.append(tc)
                i += 1
            continue
        if tpl_stack:
            if ch == "{":
                tpl_stack[-1] += 1
                out.append(ch)
                i += 1
                continue
            if ch == "}":
                if tpl_stack[-1] == 0:
                    tpl_stack.pop()
                    out.append("}")
                    i += 1
                    while i < n:
                        tc = src[i]
                        if tc == "\\" and i + 1 < n:
                            if not blank_strings:
                                out.append(src[i : i + 2])
                            i += 2
                            continue
                        if tc == "$" and i + 1 < n and src[i + 1] == "{":
                            out.append("${")
                            tpl_stack.append(0)
                            i += 2
                            break
                        if tc == "`":
                            out.append(" " if blank_strings else "`")
                            i += 1
                            break
                        if not blank_strings or tc == "\n":
                            out.append(tc)
                        i += 1
                    continue
                tpl_stack[-1] -= 1
                out.append(ch)
                i += 1
                continue
        if ch == "/" and i + 1 < n and src[i + 1] == "/":
            if i > 0 and src[i - 1] == ":":
                out.append("//")
                i += 2
                continue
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


def _skip_ws_and_generics(code: str, pos: int) -> int:
    n = len(code)
    while pos < n and code[pos].isspace():
        pos += 1
    if pos < n and code[pos] == "<":
        depth = 0
        j = pos
        while j < n and j - pos <= 256:
            c = code[j]
            if c == "<":
                depth += 1
            elif c == ">":
                if j > pos and code[j - 1] == "=":
                    j += 1
                    continue
                depth -= 1
                if depth == 0:
                    j += 1
                    while j < n and code[j].isspace():
                        j += 1
                    return j
            elif c in ";{}":
                break
            j += 1
    return pos


def _consume_effect_call_suffix(code: str, pos: int) -> bool:
    """Return True when code[pos:] invokes the preceding callable (handles !, ?., .call/apply/bind, generics)."""
    n = len(code)
    while pos < n and code[pos].isspace():
        pos += 1
    if pos < n and code[pos] == "!":
        pos += 1
        while pos < n and code[pos].isspace():
            pos += 1
    if code[pos : pos + 2] == "?.":
        pos += 2
        while pos < n and code[pos].isspace():
            pos += 1
    m_meta = re.match(r"\.?(?:call|apply|bind)\b", code[pos:])
    if m_meta:
        pos += m_meta.end()
    pos = _skip_ws_and_generics(code, pos)
    return pos < n and code[pos] == "("


def _skip_balanced_paren_after_open(code: str, open_pos: int) -> int | None:
    """Given index of '(', return index right after its matching ')' (bounded linear scan)."""
    n = len(code)
    depth = 0
    j = open_pos
    while j < n and j - open_pos <= 512:
        c = code[j]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return j + 1
        elif c in ";{}":
            return None
        j += 1
    return None


def _mask_non_syntax_strings(code_with_strings: str) -> str:
    """Blank string literals unless preceded by `from`, `require(`, or `[` so string text cannot spoof AST scans."""
    out: list[str] = []
    i = 0
    n = len(code_with_strings)
    while i < n:
        ch = code_with_strings[i]
        if ch in ("'", '"', "`"):
            prev_ch, prev_kw = _prev_sig_token(out)
            keep = prev_kw == "from" or prev_ch == "[" or (
                prev_ch == "(" and "".join(out[-12:]).rstrip().endswith("require(")
            )
            q = ch
            j = i + 1
            while j < n:
                sc = code_with_strings[j]
                if sc == "\\" and j + 1 < n:
                    j += 2
                    continue
                if sc == q:
                    j += 1
                    break
                j += 1
            lit = code_with_strings[i:j]
            out.append(lit if keep else ("\n" * lit.count("\n") or "''"))
            i = j
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _find_ident_effect_call_lines(code: str, ident: str) -> list[int]:
    """Return 1-indexed line numbers where `ident` is invoked directly, parenthesized, cast, comma-op, or via call/apply."""
    lines: list[int] = []
    n = len(code)
    pat = re.compile(rf"\b{re.escape(ident)}\b")
    for m in pat.finditer(code):
        start = m.start()
        pos = m.end()
        while pos < n and code[pos].isspace():
            pos += 1
        # Check parenthesized wrappers: (ident)(), (0, ident)(), (ident as (...) => void)().
        left = start - 1
        while left >= 0 and code[left].isspace():
            left -= 1
        wrapped = False
        if left >= 0 and code[left] == "(":
            wrapped = True
            open_pos = left
        elif left >= 0 and code[left] == ",":
            scan = left - 1
            depth = 0
            while scan >= 0 and left - scan <= 128:
                sc = code[scan]
                if sc == ")":
                    depth += 1
                elif sc == "(":
                    if depth == 0:
                        wrapped = True
                        open_pos = scan
                        break
                    depth -= 1
                elif sc in ";{}":
                    break
                scan -= 1
        if wrapped:
            after_close = _skip_balanced_paren_after_open(code, open_pos)
            if after_close is not None and _consume_effect_call_suffix(code, after_close):
                lines.append(code.count("\n", 0, start) + 1)
                continue
        if _consume_effect_call_suffix(code, pos):
            lines.append(code.count("\n", 0, start) + 1)
    return lines


def _has_arabic_single_char_span(src: str) -> bool:
    """Linear brace-aware scanner catching <span> wrapping a single Arabic character (with optional marks)."""
    low = src.lower()
    n = len(src)
    i = 0
    while i < n:
        low_idx = low.find("<span", i)
        if low_idx == -1:
            break
        after = low_idx + 5
        if after < n and (src[after].isalnum() or src[after] in "_-"):
            i = after
            continue
        j = after
        brace_depth = 0
        quote: str | None = None
        while j < n:
            ch = src[j]
            if quote:
                if ch == "\\" and j + 1 < n:
                    j += 2
                    continue
                if ch == quote:
                    quote = None
                j += 1
                continue
            if ch in ("'", '"', "`"):
                quote = ch
            elif ch == "{":
                brace_depth += 1
            elif ch == "}" and brace_depth > 0:
                brace_depth -= 1
            elif ch == ">" and brace_depth == 0:
                if j > after and src[j - 1] == "/":
                    j += 1
                    break
                close_idx = low.find("</span", j + 1)
                if close_idx != -1:
                    c_after = close_idx + 6
                    if c_after < n and (src[c_after].isspace() or src[c_after] == ">"):
                        inner = src[j + 1 : close_idx]
                        if _ARABIC_SINGLE_CHAR_INNER_RE.match(inner):
                            return True
                j += 1
                break
            j += 1
        i = j
    return False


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
    syntax_view = _mask_non_syntax_strings(code_with_strings)
    aliased_hooks: list[tuple[str, str]] = []
    react_namespaces: set[str] = set()
    banned_set = set(BANNED_REACT_EFFECTS)

    for m_imp in _REACT_NAMED_IMPORT_RE.finditer(syntax_view):
        if m_imp.group(1):
            react_namespaces.add(m_imp.group(1))
        for m_alias in _ALIAS_ITEM_RE.finditer(m_imp.group(2)):
            orig, local = m_alias.group(1), m_alias.group(2)
            if orig in banned_set:
                aliased_hooks.append((local, orig))
    for m_ns in _REACT_DEFAULT_OR_NS_IMPORT_RE.finditer(syntax_view):
        react_namespaces.add(m_ns.group(1))
    for m_req in _REACT_REQUIRE_NS_RE.finditer(syntax_view):
        react_namespaces.add(m_req.group(1))
    for m_rd in _REACT_REQUIRE_DESTRUCT_RE.finditer(syntax_view):
        for m_item in _DESTRUCT_ITEM_RE.finditer(m_rd.group(1)):
            orig, local = m_item.group(1), m_item.group(2) or m_item.group(1)
            if orig in banned_set:
                aliased_hooks.append((local, orig))
    for ns in react_namespaces:
        ns_destruct_re = re.compile(rf"\b(?:const|let|var)\s*\{{([^}}]*)\}}\s*=\s*{re.escape(ns)}\b")
        for m_nd in ns_destruct_re.finditer(syntax_view):
            for m_item in _DESTRUCT_ITEM_RE.finditer(m_nd.group(1)):
                orig, local = m_item.group(1), m_item.group(2) or m_item.group(1)
                if orig in banned_set:
                    aliased_hooks.append((local, orig))

    code = _strip_js_comments_and_strings(raw_src, blank_strings=True)
    hits: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()

    def _add_hit(canonical: str, line_no: int) -> None:
        key = (canonical, line_no)
        if key not in seen:
            seen.add(key)
            hits.append(
                {
                    "hook": canonical,
                    "line": line_no,
                    "invariant": "INV2_INV3_INV16_EFFECT_BAN",
                    "replacement": "Derive state purely from useCurrentFrame()/interpolate() or ref/event callbacks.",
                }
            )

    for ident, canonical in [(h, h) for h in BANNED_REACT_EFFECTS] + aliased_hooks:
        for line_no in _find_ident_effect_call_lines(code, ident):
            _add_hit(canonical, line_no)

    for ns in react_namespaces:
        bracket_pat = re.compile(
            rf"\b{re.escape(ns)}\s*\[\s*['\"`]({'|'.join(re.escape(h) for h in BANNED_REACT_EFFECTS)})['\"`]\s*\]"
        )
        for m_br in bracket_pat.finditer(syntax_view):
            if _consume_effect_call_suffix(syntax_view, m_br.end()):
                _add_hit(m_br.group(1), syntax_view.count("\n", 0, m_br.start()) + 1)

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
    pref = prefix.strip() if isinstance(prefix, str) else ""
    if not _CSS_IDENT_RE.match(pref):
        return {"ok": False, "expected": "", "candidate": str(candidate_selector), "code": "INVALID_THEME_PREFIX"}
    comp = component_name.strip() if isinstance(component_name, str) else ""
    if not comp:
        return {"ok": False, "expected": "", "candidate": str(candidate_selector), "code": "EMPTY_COMPONENT_NAME"}

    if comp in PLURAL_CONTAINER_MAP:
        base_slug = PLURAL_CONTAINER_MAP[comp]
    elif comp in SHARED_INDICATOR_MAP:
        base_slug = SHARED_INDICATOR_MAP[comp]
    else:
        base_slug = to_kebab_case(comp)
    if not base_slug:
        return {"ok": False, "expected": "", "candidate": candidate_selector, "code": "EMPTY_COMPONENT_NAME"}

    part_raw = (part_name or "").strip()
    part_slug = to_kebab_case(part_raw) if part_raw else ""
    expected = f"{pref}-{base_slug}" + (f"-{part_slug}" if part_slug else "")
    raw_cand = (candidate_selector or expected).strip()
    cand = raw_cand[1:] if raw_cand.startswith(".") else raw_cand
    run_together_comp = f"{pref}-{comp.lower()}" + (f"-{part_slug}" if part_slug else "")
    run_together_part = f"{pref}-{base_slug}-{part_raw.lower()}" if part_raw else ""
    run_together_both = f"{pref}-{comp.lower()}-{part_raw.lower()}" if part_raw else ""
    if cand != expected:
        is_plural_run_together = comp in PLURAL_CONTAINER_MAP and cand == run_together_comp
        is_run_together = (
            is_plural_run_together
            or (cand == run_together_comp and "-" in base_slug)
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
    if not isinstance(theme_name, str) or not _CSS_IDENT_RE.match(theme_name.strip()):
        raise ValueError(f"INVALID_THEME_NAME:{theme_name!r}")
    if not isinstance(layer_name, str) or not _CSS_IDENT_RE.match(layer_name.strip()):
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
        if not isinstance(pair[0], str) or not isinstance(pair[1], str):
            raise ValueError(f"NON_STR_MODE_TOKEN_FORBIDDEN:{tok_name}")
        light_v, dark_v = pair[0].strip(), pair[1].strip()
        if not light_v or not dark_v:
            raise ValueError(f"EMPTY_MODE_TOKEN_FORBIDDEN:{tok_name}")
        if not _css_value_is_safe(light_v) or not _css_value_is_safe(dark_v):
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
    cx0, cy0, cx1, cy1 = max(bx0, sx0), max(by0, sy0), min(bx1, sx1), min(by1, sy1)
    clamped = (cx0, cy0, cx1, cy1) if (cx1 > cx0 and cy1 > cy0) else None
    return {
        "withinSafeStage": within_safe,
        "bleedBboxXyxy": (bx0, by0, bx1, by1),
        "clampedBboxXyxy": clamped,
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
    for match in _DIRECTIONAL_VALUE_PROP_RE.finditer(src):
        errs.append(f"PHYSICAL_PROP_FORBIDDEN:{match.group(1)}:{match.group(2).lower()}")
    if _has_arabic_single_char_span(src):
        errs.append("ARABIC_PER_CHAR_SPAN_LIGATURE_BREAK")
    if _ARABIC_SPLIT_CALL_RE.search(src):
        errs.append("ARABIC_STRING_SPLIT_LIGATURE_BREAK")
    return errs
