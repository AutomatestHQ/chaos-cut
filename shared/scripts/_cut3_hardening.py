# SPDX-License-Identifier: MIT
"""Shared stdlib input-hardening & security helpers for ChaosCut CUT-3 modules.

Centralizes:
- strict non-bool int / bounded bit-length checks
- strict non-bool finite float checks (rejecting NaN / Infinity)
- strict bool / bounded string validation
- trailing-newline-safe \\A...\\Z regex anchors
- duplicate / post-input FFmpeg -protocol_whitelist validation
- Unicode Cf format-char stripping + iterative fixed-point escape decoding
- dynamic loading of house loudness/limiter constants from shared/house-standards.json
"""
from __future__ import annotations

import html
import json
import math
from pathlib import Path
import re
from typing import Any, Sequence
import unicodedata
from urllib.parse import unquote

_HOUSE_STANDARDS_PATH = Path(__file__).resolve().parents[1] / "house-standards.json"

HEX_COLOR_RE = re.compile(r"\A#[0-9A-Fa-f]{6}\Z")
SHA256_HEX_RE = re.compile(r"\A[0-9a-f]{64}\Z")
LTR_TOKEN_RE = re.compile(r"\A[A-Za-z0-9_./+#:-]+\Z")
ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
_UNICODE_ESCAPE_RE = re.compile(
    r"\\u\{([0-9A-Fa-f]{1,6})\}|\\u([0-9A-Fa-f]{4})|\\x([0-9A-Fa-f]{2})"
)
_PROTOCOL_TOKEN_RE = re.compile(r"\A[a-z0-9_+-]+\Z")
_DEFAULT_ALLOWED_PROTOCOLS: frozenset[str] = frozenset({"file", "pipe"})


def compile_exact_regex(pattern: str, flags: int = 0) -> re.Pattern[str]:
    """Compile a regex anchored strictly with \\A...\\Z so trailing newlines never match."""
    return re.compile(rf"\A(?:{pattern})\Z", flags)


def require_bool(value: Any, name: str) -> bool:
    """Require an exact Python bool (never int/str truthy coercion)."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool")
    return value


def require_strict_int(
    value: Any,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
    max_bit_length: int = 64,
) -> int:
    """Require an exact non-bool int within bit_length and range bounds."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be a strict non-bool int")
    if max_bit_length <= 0 or value.bit_length() > max_bit_length:
        raise ValueError(f"{name} exceeds {max_bit_length}-bit bound")
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value}")
    return value


def require_finite_number(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_gt: float | None = None,
    strict_lt: float | None = None,
    max_int_bits: int = 512,
) -> float:
    """Require a non-bool int/float that is finite (rejecting NaN and +/-Infinity)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite non-bool number")
    if isinstance(value, int) and value.bit_length() > max_int_bits:
        raise ValueError(f"{name} exceeds {max_int_bits}-bit numeric bound")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{name} must be finite (NaN/Infinity rejected)")
    if min_value is not None and num < min_value:
        raise ValueError(f"{name} must be >= {min_value}")
    if max_value is not None and num > max_value:
        raise ValueError(f"{name} must be <= {max_value}")
    if strict_gt is not None and not (num > strict_gt):
        raise ValueError(f"{name} must be > {strict_gt}")
    if strict_lt is not None and not (num < strict_lt):
        raise ValueError(f"{name} must be < {strict_lt}")
    return num


def require_str(
    value: Any,
    name: str,
    *,
    non_empty: bool = False,
    max_len: int = 65536,
    reject_nul: bool = True,
) -> str:
    """Require a bounded string (optionally non-empty and NUL-free)."""
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a str")
    if len(value) > max_len:
        raise ValueError(f"{name} exceeds max length {max_len}")
    if reject_nul and "\x00" in value:
        raise ValueError(f"{name} must not contain NUL bytes")
    if non_empty and not value.strip():
        raise ValueError(f"{name} must be non-empty")
    return value


def require_hex_color(value: Any, name: str = "color") -> str:
    """Validate a 6-digit #RRGGBB hex literal using \\A...\\Z (rejecting trailing newline)."""
    s = require_str(value, name, non_empty=True, max_len=16)
    if HEX_COLOR_RE.fullmatch(s) is None:
        raise ValueError(f"{name} must match #RRGGBB")
    return s


def strip_cf_format_chars(text: str) -> str:
    """Remove all Unicode category 'Cf' (invisible/BiDi format) characters."""
    s = require_str(text, "text", max_len=1_000_000, reject_nul=False)
    return "".join(ch for ch in s if unicodedata.category(ch) != "Cf")


def _decode_js_css_escapes(text: str) -> str:
    def _repl(match: re.Match[str]) -> str:
        hex_digits = match.group(1) or match.group(2) or match.group(3)
        codepoint = int(hex_digits, 16)
        if 0 <= codepoint <= 0x10FFFF and not (0xD800 <= codepoint <= 0xDFFF):
            return chr(codepoint)
        return match.group(0)

    return _UNICODE_ESCAPE_RE.sub(_repl, text)


def decode_escapes_fixed_point(text: str, *, max_rounds: int = 8) -> str:
    """Iteratively strip Unicode Cf chars and decode HTML, URL, and \\u/\\x escapes to fixed point."""
    s = require_str(text, "text", max_len=1_000_000, reject_nul=False)
    rounds = require_strict_int(max_rounds, "max_rounds", min_value=1, max_value=32)
    cur = s
    for _ in range(rounds):
        nxt = strip_cf_format_chars(cur)
        nxt = html.unescape(nxt)
        nxt = unquote(nxt)
        nxt = _decode_js_css_escapes(nxt)
        nxt = strip_cf_format_chars(nxt)
        if nxt == cur:
            break
        cur = nxt
    return cur


def validate_ffmpeg_protocol_whitelist(
    args: Sequence[str],
    *,
    allowed_protocols: frozenset[str] = _DEFAULT_ALLOWED_PROTOCOLS,
    require_before_input: bool = True,
) -> list[str]:
    """Validate FFmpeg argv against missing, duplicate, unsafe, or post-input -protocol_whitelist.

    FFmpeg resets -protocol_whitelist per -i input; when require_before_input is True,
    every -i must be preceded by its own single safe -protocol_whitelist, duplicate flags
    for the same input are rejected, and trailing flags after the last -i are rejected.
    """
    if isinstance(args, (str, bytes)):
        raise ValueError("args must be a sequence of CLI tokens, not a raw string")
    tokens = [require_str(tok, f"args[{i}]", max_len=4096) for i, tok in enumerate(args)]
    seen_any_input = False
    whitelist_for_pending_input = 0

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "-i":
            if i + 1 >= len(tokens):
                raise ValueError("missing input operand after -i")
            seen_any_input = True
            if require_before_input and whitelist_for_pending_input == 0:
                raise ValueError(f"missing -protocol_whitelist before -i at index {i}")
            whitelist_for_pending_input = 0
            i += 2
            continue
        if tok == "-protocol_whitelist" or tok.startswith("-protocol_whitelist="):
            if tok == "-protocol_whitelist":
                if i + 1 >= len(tokens):
                    raise ValueError("missing value after -protocol_whitelist")
                val = tokens[i + 1]
                i += 2
            else:
                val = tok.split("=", 1)[1]
                i += 1
            if not val or val.strip() != val:
                raise ValueError("empty or padded -protocol_whitelist value")
            parts = val.split(",")
            if not parts or any(not p for p in parts):
                raise ValueError(f"malformed -protocol_whitelist: {val!r}")
            for proto in parts:
                if _PROTOCOL_TOKEN_RE.fullmatch(proto) is None or proto not in allowed_protocols:
                    raise ValueError(f"disallowed protocol in -protocol_whitelist: {proto!r}")
            whitelist_for_pending_input += 1
            if whitelist_for_pending_input > 1:
                raise ValueError("duplicate -protocol_whitelist flags for the same input are forbidden")
            continue
        i += 1

    if seen_any_input and whitelist_for_pending_input > 0:
        raise ValueError("trailing -protocol_whitelist after the last -i is forbidden")
    return tokens


def load_house_loudness_defaults() -> dict[str, Any]:
    """Load house loudness, limiter, and audio sample-rate constants dynamically from shared/house-standards.json."""
    data = json.loads(_HOUSE_STANDARDS_PATH.read_text(encoding="utf-8"))
    loud = data["loudness"]
    qa = data["qa_thresholds"]
    return {
        "integrated_lufs": require_finite_number(loud["integrated_lufs"], "loudness.integrated_lufs"),
        "true_peak_max_dbtp": require_finite_number(loud["true_peak_max_dbtp"], "loudness.true_peak_max_dbtp"),
        "alimiter_limit_linear_2dbtp": require_finite_number(
            loud["alimiter_limit_linear_2dbtp"], "loudness.alimiter_limit_linear_2dbtp", strict_gt=0.0, max_value=1.0
        ),
        "alimiter_auto_level": require_bool(loud["alimiter_auto_level"], "loudness.alimiter_auto_level"),
        "master_lufs_tol_strict": require_finite_number(
            loud["master_lufs_tol_strict"], "loudness.master_lufs_tol_strict", strict_gt=0.0
        ),
        "audio_sample_rate_hz": require_strict_int(
            qa["audio_sample_rate_hz"], "qa_thresholds.audio_sample_rate_hz", min_value=8000, max_value=192_000
        ),
    }
