#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Cross-model video prompt-skill sanitizer, watermark-row ingest guard,
honest-delivery render provenance stamp, and scheduled publish approval hold.
"""
from __future__ import annotations

import colorsys
import math
import re
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
import house_standards  # noqa: E402

SUPPORTED_MODELS: frozenset[str] = frozenset({"claude", "muse", "chatgpt", "gemini"})
BANNED_CHAOS_HEX: frozenset[str] = frozenset({"#005596"})
WATERMARK_KEYWORDS: tuple[str, ...] = (
    "tiktok watermark", "capcut watermark", "shutterstock", "getty images", "istockphoto", "unlicensed logo",
)
VALID_RENDER_BACKENDS: frozenset[str] = frozenset({"WORKSTATION_NATIVE_GPU", "CLOUD_VM_CPU_FAILOVER"})
TARGET_LUFS = float(house_standards.get("loudness.integrated_lufs"))
TARGET_LUFS_TOL = float(house_standards.get("qa_thresholds.loudness_tol_lu"))
TARGET_DBTP = float(house_standards.get("loudness.true_peak_max_dbtp"))
_COLOR_FUNC_START_RE = re.compile(r"\b(rgba?|hsla?)\(", re.I)
_RELATIVE_COLOR_RE = re.compile(r"^from\s+\S+", re.I)
_CALC_WRAP_RE = re.compile(r"^calc\((.*)\)\Z", re.I | re.S)
_CALC_NUM_UNIT_RE = re.compile(
    r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?(?:%|deg|grad|rad|turn)?(?![A-Za-z0-9_%])",
    re.I,
)
_CALC_MAX_DEPTH = 16
_CALC_MAX_LEN = 128
_HUE_UNIT_FACTORS: dict[str, float] = {"": 1.0, "deg": 1.0, "grad": 0.9, "rad": 180.0 / math.pi, "turn": 360.0}
_PLUGIN_ROOT_RE = re.compile(r"\$(?:\{CLAUDE_PLUGIN_ROOT\}|CLAUDE_PLUGIN_ROOT\b)[/\\]?")
_PATH_PREFIX_SRC = r"(?:/" + r"home/|/Users/|/root/|~+/|[A-Za-z]:[/\\])"
_USER_ROOT_SUBPATH_RE = re.compile(r"^(?:/" + r"home/[^/\s]+/|/Users/[^/\s]+/|/root/|~+/|[A-Za-z]:[/\\])")
_PATH_START_RE = re.compile(
    rf'(?P<dq>"{_PATH_PREFIX_SRC}(?:\\.|[^"\\\r\n])*")'
    rf"|(?P<sq>'{_PATH_PREFIX_SRC}(?:\\.|[^'\\\r\n])*')"
    rf"|(?P<uq>(?<![A-Za-z0-9_]){_PATH_PREFIX_SRC}[^\s\"'<>]*)"
)
_PATH_PREFIX_ONLY_RE = re.compile(rf"^{_PATH_PREFIX_SRC}")
_FILE_EXT_RE = re.compile(r"\.[A-Za-z0-9]{1,8}[.,;!?)\]]*\Z")
_ASPECT_RATIO_RE = re.compile(r"^\d+/\d+\Z")
_TITLE_OR_COPY_RE = re.compile(r"^(?:[A-Z][A-Za-z0-9_.-]*|\(\d+\))\Z")
_LOWER_PATH_WORD_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]*\Z")
_HARD_PROSE_STOPWORDS: frozenset[str] = frozenset({"from", "with", "into", "then", "please", "now", "done", "ok"})
_BRIDGE_PROSE_STOPWORDS: frozenset[str] = frozenset({"and", "or", "to", "for", "at", "on", "in", "of", "the"})
_PROSE_STOPWORDS: frozenset[str] = _HARD_PROSE_STOPWORDS | _BRIDGE_PROSE_STOPWORDS
_MAX_BRIDGE_TOKENS = 3


def _tokenize_calc(expr: str) -> list[tuple[str, str]] | None:
    tokens: list[tuple[str, str]] = []
    i = 0
    n = len(expr)
    while i < n:
        ch = expr[i]
        if ch.isspace():
            i += 1
            continue
        if ch in "+-*/()":
            tokens.append((ch, ch))
            i += 1
            continue
        if expr[i : i + 5].lower() == "calc(":
            tokens.append(("CALC", "calc("))
            i += 5
            continue
        m = _CALC_NUM_UNIT_RE.match(expr, i)
        if m:
            tokens.append(("NUM", m.group(0)))
            i = m.end()
            continue
        return None
    return tokens


def _split_num_unit(raw: str) -> tuple[float, str] | None:
    s = raw.strip().lower()
    unit = ""
    for suffix in ("grad", "turn", "deg", "rad", "%"):
        if s.endswith(suffix):
            unit = suffix
            s = s[: -len(suffix)].strip()
            break
    if not s:
        return None
    try:
        val = float(s)
    except (ValueError, OverflowError):
        return None
    if not math.isfinite(val):
        return None
    return val, unit


def _eval_calc_expr(expr: str) -> tuple[float, str] | None:
    if len(expr) > _CALC_MAX_LEN:
        return None
    tokens = _tokenize_calc(expr)
    if not tokens:
        return None
    idx = 0
    n = len(tokens)
    depth = 0

    def _parse_expr() -> tuple[float, str] | None:
        nonlocal idx
        left = _parse_term()
        if left is None:
            return None
        while idx < n and tokens[idx][0] in ("+", "-"):
            op = tokens[idx][0]
            idx += 1
            right = _parse_term()
            if right is None or left[1] != right[1]:
                return None
            val = left[0] + right[0] if op == "+" else left[0] - right[0]
            if not math.isfinite(val):
                return None
            left = (val, left[1])
        return left

    def _parse_term() -> tuple[float, str] | None:
        nonlocal idx
        left = _parse_unary()
        if left is None:
            return None
        while idx < n and tokens[idx][0] in ("*", "/"):
            op = tokens[idx][0]
            idx += 1
            right = _parse_unary()
            if right is None:
                return None
            if op == "*":
                if left[1] and right[1]:
                    return None
                val = left[0] * right[0]
                unit = left[1] or right[1]
            else:
                if right[1] or right[0] == 0.0:
                    return None
                val = left[0] / right[0]
                unit = left[1]
            if not math.isfinite(val):
                return None
            left = (val, unit)
        return left

    def _parse_unary() -> tuple[float, str] | None:
        nonlocal idx
        sign = 1.0
        while idx < n and tokens[idx][0] in ("+", "-"):
            if tokens[idx][0] == "-":
                sign = -sign
            idx += 1
        base = _parse_primary()
        if base is None:
            return None
        val = base[0] * sign
        if not math.isfinite(val):
            return None
        return val, base[1]

    def _parse_primary() -> tuple[float, str] | None:
        nonlocal idx, depth
        if idx >= n:
            return None
        kind, raw = tokens[idx]
        if kind == "NUM":
            idx += 1
            return _split_num_unit(raw)
        if kind in ("(", "CALC"):
            depth += 1
            if depth > _CALC_MAX_DEPTH:
                return None
            idx += 1
            inner = _parse_expr()
            if inner is None or idx >= n or tokens[idx][0] != ")":
                return None
            idx += 1
            depth -= 1
            return inner
        return None

    res = _parse_expr()
    if res is None or idx != n:
        return None
    return res


def _parse_color_scalar(tok: str) -> tuple[float, str] | None:
    s = tok.strip()
    if not s:
        return None
    cm = _CALC_WRAP_RE.match(s)
    if cm:
        if len(s) > _CALC_MAX_LEN:
            return None
        return _eval_calc_expr(cm.group(1))
    if "(" in s or ")" in s:
        return None
    return _split_num_unit(s)


def _parse_rgb_channel(tok: str) -> int | None:
    parsed = _parse_color_scalar(tok)
    if parsed is None:
        return None
    val, unit = parsed
    if unit == "%":
        val = val * 255.0 / 100.0
    elif unit != "":
        return None
    if not math.isfinite(val):
        return None
    return max(0, min(255, int(round(val))))


def _parse_hue_deg(tok: str) -> float | None:
    parsed = _parse_color_scalar(tok)
    if parsed is None:
        return None
    val, unit = parsed
    factor = _HUE_UNIT_FACTORS.get(unit)
    if factor is None:
        return None
    deg = val * factor
    return deg if math.isfinite(deg) else None


def _parse_percent(tok: str) -> float | None:
    parsed = _parse_color_scalar(tok)
    if parsed is None or parsed[1] != "%":
        return None
    return parsed[0] if math.isfinite(parsed[0]) else None


def _parse_alpha(tok: str) -> bool:
    parsed = _parse_color_scalar(tok)
    return parsed is not None and parsed[1] in ("", "%")


def _split_color_channels(raw: str) -> tuple[list[str], str | None] | None:
    depth = 0
    slash_idx = -1
    for i, ch in enumerate(raw):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return None
        elif ch == "/" and depth == 0:
            slash_idx = i
            break
    if depth != 0:
        return None
    body = (raw[:slash_idx] if slash_idx != -1 else raw).strip()
    alpha = raw[slash_idx + 1 :].strip() if slash_idx != -1 else None
    if not body:
        return None
    depth = 0
    comma_positions: list[int] = []
    for i, ch in enumerate(body):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return None
        elif ch == "," and depth == 0:
            comma_positions.append(i)
    if depth != 0:
        return None
    if comma_positions:
        parts: list[str] = []
        prev = 0
        for idx in comma_positions:
            parts.append(body[prev:idx].strip())
            prev = idx + 1
        parts.append(body[prev:].strip())
        if len(parts) not in (3, 4):
            return None
        if len(parts) == 4:
            if alpha is not None:
                return None
            alpha = parts[3]
        return parts[:3], alpha
    parts = []
    tok_start = -1
    depth = 0
    for i, ch in enumerate(body):
        if ch == "(":
            if tok_start == -1:
                tok_start = i
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return None
        elif ch.isspace() and depth == 0:
            if tok_start != -1:
                parts.append(body[tok_start:i])
                tok_start = -1
        elif tok_start == -1:
            tok_start = i
    if tok_start != -1:
        parts.append(body[tok_start:])
    return (parts, alpha) if len(parts) == 3 else None


def _strip_css_comments_simple(raw: str) -> tuple[str, bool]:
    out: list[str] = []
    i = 0
    n = len(raw)
    while i < n:
        idx = raw.find("/*", i)
        if idx == -1:
            out.append(raw[i:])
            break
        out.append(raw[i:idx])
        end = raw.find("*/", idx + 2)
        if end == -1:
            return "", False
        out.append(" ")
        i = end + 2
    return "".join(out), True


def _iter_color_func_calls(prompt: str):
    n = len(prompt)
    for m in _COLOR_FUNC_START_RE.finditer(prompt):
        name = m.group(1).lower()
        start = m.end()
        i = start
        depth = 1
        has_nested = False
        unclosed_comment = False
        while i < n and depth > 0:
            ch = prompt[i]
            if ch == "/" and i + 1 < n and prompt[i + 1] == "*":
                cmt_end = prompt.find("*/", i + 2)
                if cmt_end == -1:
                    unclosed_comment = True
                    break
                i = cmt_end + 2
                continue
            if ch == "(":
                has_nested = True
                depth += 1
            elif ch == ")":
                depth -= 1
            i += 1
        if unclosed_comment:
            yield name, "", False, has_nested, True
        elif depth == 0:
            yield name, prompt[start : i - 1], True, has_nested, False
        else:
            yield name, "", False, has_nested, False


def _has_banned_chaos_rgb_or_hsl(prompt: str) -> bool:
    for name, inner, closed, has_nested, unclosed_comment in _iter_color_func_calls(prompt):
        if unclosed_comment or not closed:
            if unclosed_comment or has_nested:
                return True
            continue
        clean_inner, cmt_ok = _strip_css_comments_simple(inner)
        if not cmt_ok:
            return True
        if _RELATIVE_COLOR_RE.match(clean_inner.lstrip()):
            return True
        parsed = _split_color_channels(clean_inner)
        if not parsed:
            if has_nested:
                return True
            continue
        ch, alpha = parsed
        if alpha is not None and "(" in alpha and not _parse_alpha(alpha):
            return True
        if name.startswith("rgb"):
            rgb = tuple(_parse_rgb_channel(c) for c in ch)
            if any(c is None for c in rgb):
                if has_nested:
                    return True
                continue
            if rgb == (0, 85, 150):
                return True
        else:
            h = _parse_hue_deg(ch[0])
            s_val = _parse_percent(ch[1])
            l_val = _parse_percent(ch[2])
            if h is None or s_val is None or l_val is None:
                if has_nested:
                    return True
                continue
            s_clamped = max(0.0, min(100.0, s_val)) / 100.0
            l_clamped = max(0.0, min(100.0, l_val)) / 100.0
            r, g, b = colorsys.hls_to_rgb((h % 360.0) / 360.0, l_clamped, s_clamped)
            if (int(round(r * 255.0)), int(round(g * 255.0)), int(round(b * 255.0))) == (0, 85, 150):
                return True
    return False


def _segment_starts_lower(tok: str) -> bool:
    last_seg = tok.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    return bool(last_seg) and last_seg[0].islower()


def _redact_home_paths(text: str) -> str:
    out: list[str] = []
    pos = 0
    n = len(text)
    while pos < n:
        m = _PATH_START_RE.search(text, pos)
        if not m:
            out.append(text[pos:])
            break
        out.append(text[pos : m.start()])
        end = m.end()
        if m.group("uq") is not None:
            tok0 = m.group("uq")
            if not _FILE_EXT_RE.search(tok0):
                if tok0.endswith((",", ";", "!", "?", ".")):
                    stripped = tok0.rstrip(".,;!?")
                    if stripped and _PATH_PREFIX_ONLY_RE.match(stripped):
                        end = m.start() + len(stripped)
                    out.append("<REDACTED_PATH>")
                    pos = end
                    continue
                line_end = n
                for stop_ch in ("\r", "\n", '"', "'", "<", ">"):
                    idx = text.find(stop_ch, end, line_end)
                    if idx != -1:
                        line_end = idx
                scan = end
                best_end = end
                title_end = end
                lower_end = end
                title_active = True
                past_user_root = bool(_USER_ROOT_SUBPATH_RE.match(tok0))
                lower_active = past_user_root and _segment_starts_lower(tok0)
                bridging = False
                bridge_count = 0
                while scan < line_end:
                    if text[scan] != " ":
                        break
                    t_start = scan + 1
                    while t_start < line_end and text[t_start] == " ":
                        t_start += 1
                    if t_start >= line_end:
                        break
                    t_end = t_start
                    while t_end < line_end and text[t_end] not in (" ", "\t"):
                        t_end += 1
                    tok = text[t_start:t_end]
                    if _PATH_PREFIX_ONLY_RE.match(tok):
                        break
                    tok_low = tok.lower()
                    has_ext = bool(_FILE_EXT_RE.search(tok))
                    has_sep = ("/" in tok or "\\" in tok) and not _ASPECT_RATIO_RE.match(tok)
                    if has_ext:
                        best_end = t_end
                        break
                    if has_sep:
                        best_end = t_end
                        title_end = t_end
                        lower_end = t_end
                        title_active = True
                        past_user_root = True
                        lower_active = past_user_root and _segment_starts_lower(tok)
                        bridging = False
                        bridge_count = 0
                    elif tok_low in _HARD_PROSE_STOPWORDS:
                        break
                    elif bridging:
                        if _ASPECT_RATIO_RE.match(tok) or any(ch in tok for ch in ",;!?") or tok.endswith("."):
                            break
                        bridge_count += 1
                        if bridge_count > _MAX_BRIDGE_TOKENS:
                            break
                    elif lower_active:
                        if tok.endswith((",", ";", "!", "?", ".")):
                            core = tok.rstrip(".,;!?")
                            if (
                                core
                                and core.lower() not in _PROSE_STOPWORDS
                                and not _ASPECT_RATIO_RE.match(core)
                                and (_LOWER_PATH_WORD_RE.match(core) or _TITLE_OR_COPY_RE.match(core))
                            ):
                                lower_end = t_start + len(core)
                            break
                        if tok_low in _BRIDGE_PROSE_STOPWORDS:
                            title_active = False
                            lower_active = False
                            bridging = True
                            bridge_count = 1
                        elif _ASPECT_RATIO_RE.match(tok):
                            title_active = False
                            lower_active = False
                        elif _LOWER_PATH_WORD_RE.match(tok) or _TITLE_OR_COPY_RE.match(tok):
                            lower_end = t_end
                            if title_active and _TITLE_OR_COPY_RE.match(tok):
                                title_end = t_end
                        elif any(ch in tok for ch in ",;!?"):
                            break
                        else:
                            title_active = False
                            lower_active = False
                    elif tok_low in _BRIDGE_PROSE_STOPWORDS:
                        title_active = False
                        lower_active = False
                        bridging = True
                        bridge_count = 1
                    elif title_active and tok.endswith((",", ";", "!", "?", ".")):
                        core = tok.rstrip(".,;!?")
                        if core and core.lower() not in _PROSE_STOPWORDS and _TITLE_OR_COPY_RE.match(core):
                            title_end = t_start + len(core)
                        break
                    elif title_active and _TITLE_OR_COPY_RE.match(tok):
                        title_end = t_end
                    elif any(ch in tok for ch in ",;!?"):
                        break
                    else:
                        title_active = False
                    scan = t_end
                if best_end > end or title_end > end or lower_end > end:
                    end = max(best_end, title_end, lower_end)
        out.append("<REDACTED_PATH>")
        pos = end
    return "".join(out)


def _is_finite_real(v: object) -> bool:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        return math.isfinite(v)
    except OverflowError:
        return False


def sanitize_cross_model_video_prompt(model: str, prompt: str, *, brand: str = "chaos-cut") -> dict[str, Any]:
    norm_model = model.strip().lower()
    if norm_model not in SUPPORTED_MODELS:
        return {"ok": False, "code": "UNSUPPORTED_MODEL", "model": norm_model}
    if "\u2014" in prompt or "\u2014" in brand:
        return {"ok": False, "code": "HB5_EM_DASH_FORBIDDEN", "model": norm_model}
    if brand.strip().lower().startswith("chaos"):
        for hx in BANNED_CHAOS_HEX:
            if hx.lower() in prompt.lower():
                return {"ok": False, "code": "CALIBER_DUO_HEX_FORBIDDEN_ON_CHAOS", "hex": hx}
        if _has_banned_chaos_rgb_or_hsl(prompt):
            return {"ok": False, "code": "CALIBER_DUO_HEX_FORBIDDEN_ON_CHAOS", "hex": "#005596"}
    cleaned = _PLUGIN_ROOT_RE.sub("", prompt)
    cleaned = _redact_home_paths(cleaned)
    return {"ok": True, "model": norm_model, "brand": brand, "sanitized_prompt": cleaned.strip()}


def check_watermark_row_ingest(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Validate clip ingest rows for third-party watermarks and static pan filler.

    ``has_third_party_watermark`` and ``is_static_pan_filler`` must be ``bool``
    or ``None`` (omitted). Non-bool non-``None`` values fail closed with
    ``INVALID_WATERMARK_FLAG`` or ``INVALID_STATIC_PAN_FLAG``.
    """
    rejected: list[dict[str, str]] = []
    accepted: list[str] = []
    for row in rows:
        clip_id = str(row.get("clip_id") or "")
        wm_flag = row.get("has_third_party_watermark")
        if wm_flag is not None and not isinstance(wm_flag, bool):
            rejected.append({"clip_id": clip_id, "reason": "INVALID_WATERMARK_FLAG"})
            continue
        pan_flag = row.get("is_static_pan_filler")
        if pan_flag is not None and not isinstance(pan_flag, bool):
            rejected.append({"clip_id": clip_id, "reason": "INVALID_STATIC_PAN_FLAG"})
            continue
        notes = " ".join(str(row.get("notes") or "").lower().split())
        if wm_flag is True or any(k in notes for k in WATERMARK_KEYWORDS):
            rejected.append({"clip_id": clip_id, "reason": "THIRD_PARTY_WATERMARK_REJECTED"})
        elif pan_flag is True:
            rejected.append({"clip_id": clip_id, "reason": "STATIC_PAN_FILLER_REJECTED"})
        else:
            accepted.append(clip_id)
    return {"accepted": accepted, "rejected": rejected, "all_clean": len(rejected) == 0}


def build_honest_delivery_stamp(
    *,
    render_backend: str,
    measured_lufs: float,
    measured_dbtp: float,
    dereverb_applied: bool,
) -> dict[str, Any]:
    if render_backend not in VALID_RENDER_BACKENDS:
        return {"ok": False, "code": "UNKNOWN_RENDER_BACKEND"}
    if not (_is_finite_real(measured_lufs) and _is_finite_real(measured_dbtp)):
        return {"ok": False, "code": "INVALID_LOUDNESS_METRICS", "honest_delivery_verified": False}
    lufs_ok = abs(measured_lufs - TARGET_LUFS) <= TARGET_LUFS_TOL
    dbtp_ok = measured_dbtp <= TARGET_DBTP
    return {
        "ok": lufs_ok and dbtp_ok,
        "render_backend": render_backend,
        "measured_lufs": round(measured_lufs, 2),
        "target_lufs": TARGET_LUFS,
        "measured_dbtp": round(measured_dbtp, 2),
        "target_dbtp_max": TARGET_DBTP,
        "dereverb_applied": dereverb_applied is True,
        "honest_delivery_verified": lufs_ok and dbtp_ok,
    }


def hold_scheduled_publish(
    *,
    job_id: str,
    scheduled_iso: str,
    owner_approved: bool,
) -> dict[str, Any]:
    if owner_approved is not True:
        return {
            "job_id": job_id,
            "scheduled_iso": scheduled_iso,
            "status": "AWAITING_OWNER_APPROVAL",
            "publish_allowed": False,
        }
    return {
        "job_id": job_id,
        "scheduled_iso": scheduled_iso,
        "status": "APPROVED_FOR_PUBLISH",
        "publish_allowed": True,
    }
