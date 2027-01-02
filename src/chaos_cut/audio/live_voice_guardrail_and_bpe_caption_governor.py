# SPDX-License-Identifier: Apache-2.0
"""Timestamp-locked voice guardrail and Arabic/English BPE caption governor.

ADR-CFC-CUT-002 (AutomatestHQ/chaos-cut)
Pure Python 3.11+ stdlib only; zero third-party dependencies.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import html
import json
import math
from pathlib import Path
import struct
from typing import Any

MAX_UNVERIFIED_BUFFER_MS: int = 10_000
MAX_CAPTION_QUEUE_SIZE: int = 1024
SILENCE_GATE_MS: int = 50
SILENCE_PEAK_THRESHOLD: int = 128
PRE_LIMITER_MAX_DBTP: float = -6.8
LOUDNESS_BAND_TOL_LU: float = 0.5

CANVAS_SAFE_BOXES: dict[str, tuple[int, int, int, int]] = {
    "9:16": (72, 339, 1008, 1581),
    "16:9": (96, 60, 1824, 1020),
}

SPECIAL_CONTROL_TOKENS: tuple[str, ...] = (
    "<|endoftext|>",
    "<|im_start|>",
    "<|im_end|>",
    "<|channel|>",
    "<|call|>",
    "<|return|>",
    "<|constrain|>",
)

_FSI = "\u2068"
_PDI = "\u2069"
_HOUSE_STANDARDS_PATH = Path(__file__).resolve().parents[3] / "shared" / "house-standards.json"


def _load_house_loudness_targets() -> tuple[float, float]:
    """Load integrated LUFS target and true-peak ceiling from shared/house-standards.json."""
    data = json.loads(_HOUSE_STANDARDS_PATH.read_text(encoding="utf-8"))
    loudness = data["loudness"]
    return float(loudness["integrated_lufs"]), float(loudness["true_peak_max_dbtp"])


def _is_arabic_char(ch: str) -> bool:
    code = ord(ch)
    return 0x0600 <= code <= 0x06FF or 0x0750 <= code <= 0x077F or 0x08A0 <= code <= 0x08FF


def _check_silence_tail(pcm_bytes: bytes, sample_rate_hz: int) -> tuple[bool, int]:
    """Return (is_silent_tail, max_abs_sample) over the final 50 ms of PCM16LE audio."""
    if sample_rate_hz <= 0 or len(pcm_bytes) % 2 != 0:
        return False, 32767
    samples_needed = (SILENCE_GATE_MS * sample_rate_hz) // 1000
    bytes_needed = samples_needed * 2
    if len(pcm_bytes) < bytes_needed or bytes_needed == 0:
        return False, 32767
    tail = pcm_bytes[-bytes_needed:]
    samples = struct.unpack(f"<{samples_needed}h", tail)
    max_abs = max((abs(s) for s in samples), default=0)
    return max_abs <= SILENCE_PEAK_THRESHOLD, max_abs


def evaluate_live_voice_guardrail_release(
    pcm16le_bytes: bytes,
    start_ms: int,
    end_ms: int,
    sample_rate_hz: int,
    generation_epoch: int,
    active_epoch: int,
    caption_queue_depth: int,
    usage_snapshots_seconds: Sequence[float],
    loudness_metrics: Mapping[str, float],
) -> dict[str, Any]:
    """Evaluate whether a buffered PCM16LE segment may be released under live voice guardrails."""
    violations: list[str] = []

    if generation_epoch != active_epoch:
        violations.append(f"stale_generation_epoch:{generation_epoch}!={active_epoch}")

    duration_ms = end_ms - start_ms
    if len(pcm16le_bytes) % 2 != 0:
        violations.append(f"pcm_odd_byte_length:{len(pcm16le_bytes)}")

    if duration_ms <= 0 or sample_rate_hz <= 0:
        violations.append("invalid_time_window_or_rate")
        expected_bytes = 0
    else:
        expected_bytes = (duration_ms * sample_rate_hz) // 1000 * 2
        if len(pcm16le_bytes) != expected_bytes:
            violations.append(f"pcm_byte_mismatch:{len(pcm16le_bytes)}!={expected_bytes}")
        if duration_ms > MAX_UNVERIFIED_BUFFER_MS:
            violations.append(f"unverified_buffer_cap_exceeded:{duration_ms}>{MAX_UNVERIFIED_BUFFER_MS}")

    silent_tail, tail_peak = _check_silence_tail(pcm16le_bytes, sample_rate_hz)
    if not silent_tail:
        violations.append(f"silence_gate_failed:peak={tail_peak}>{SILENCE_PEAK_THRESHOLD}")

    if caption_queue_depth < 0:
        violations.append(f"negative_caption_queue_depth:{caption_queue_depth}")
    elif caption_queue_depth > MAX_CAPTION_QUEUE_SIZE:
        violations.append(f"caption_queue_overflow:{caption_queue_depth}>{MAX_CAPTION_QUEUE_SIZE}")

    # Snapshot usage_seconds (monotonic max/last snapshot, never summed deltas).
    usage_vals = [float(v) for v in usage_snapshots_seconds]
    if any(not math.isfinite(v) for v in usage_vals):
        violations.append("non_finite_usage_snapshot")
        snapshot_usage_s = 0.0
    else:
        snapshot_usage_s = usage_vals[-1] if usage_vals else 0.0
        if any(curr < prev for prev, curr in zip(usage_vals, usage_vals[1:])):
            violations.append("non_monotonic_usage_snapshot")

    target_lufs, true_peak_max_dbtp = _load_house_loudness_targets()
    pre_limiter_dbtp = float(loudness_metrics["pre_limiter_dbtp"])
    integrated_lufs = float(loudness_metrics["integrated_lufs"])
    true_peak_dbtp = float(loudness_metrics["true_peak_dbtp"])

    if not all(math.isfinite(v) for v in (pre_limiter_dbtp, integrated_lufs, true_peak_dbtp)):
        violations.append("non_finite_loudness_metrics")
        loudness_ok = False
    else:
        if pre_limiter_dbtp > PRE_LIMITER_MAX_DBTP:
            violations.append(f"pre_limiter_too_hot:{pre_limiter_dbtp:.2f}>{PRE_LIMITER_MAX_DBTP:.2f}")
        if abs(integrated_lufs - target_lufs) > LOUDNESS_BAND_TOL_LU:
            violations.append(f"integrated_lufs_out_of_band:{integrated_lufs:.2f}")
        if true_peak_dbtp > true_peak_max_dbtp:
            violations.append(f"true_peak_exceeded:{true_peak_dbtp:.2f}>{true_peak_max_dbtp:.2f}")
        loudness_ok = (
            pre_limiter_dbtp <= PRE_LIMITER_MAX_DBTP
            and abs(integrated_lufs - target_lufs) <= LOUDNESS_BAND_TOL_LU
            and true_peak_dbtp <= true_peak_max_dbtp
        )

    return {
        "release_allowed": len(violations) == 0,
        "duration_ms": duration_ms,
        "expected_pcm_bytes": expected_bytes,
        "actual_pcm_bytes": len(pcm16le_bytes),
        "silent_tail_ok": silent_tail,
        "tail_peak_abs": tail_peak,
        "snapshot_usage_seconds": snapshot_usage_s,
        "loudness_ok": loudness_ok,
        "violations": violations,
    }


def _isolate_latin_runs(text: str) -> str:
    """Wrap ASCII/Latin technical tokens inside Arabic text with <bdi dir="ltr"> and FSI/PDI."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch.isascii() and (ch.isalnum() or ch in "_-./:#+"):
            j = i
            while j < n and text[j].isascii() and (text[j].isalnum() or text[j] in "_-./:#+"):
                j += 1
            token = html.escape(text[i:j], quote=True)
            out.append(f'{_FSI}<bdi dir="ltr">{token}</bdi>{_PDI}')
            i = j
        else:
            out.append(html.escape(ch, quote=True))
            i += 1
    return "".join(out)


def budget_bilingual_caption_line(
    text: str,
    aspect_ratio: str,
    max_lines: int = 2,
    px_per_char: float = 18.0,
) -> dict[str, Any]:
    """Compute Arabic/English BPE fertility and symmetric safe-box caption budget."""
    if aspect_ratio not in CANVAS_SAFE_BOXES:
        raise ValueError(f"unsupported aspect_ratio: {aspect_ratio}")

    matched_tokens = [tok for tok in SPECIAL_CONTROL_TOKENS if tok in text]
    if matched_tokens:
        raise ValueError(f"forbidden special control tokens (none_raise): {matched_tokens}")

    x0, y0, x1, y1 = CANVAS_SAFE_BOXES[aspect_ratio]
    safe_width_px = x1 - x0
    safe_height_px = y1 - y0
    max_chars_per_line = max(1, int(safe_width_px // max(1.0, px_per_char)))
    total_char_budget = max_chars_per_line * max(1, max_lines)

    arabic_chars = sum(1 for ch in text if _is_arabic_char(ch))
    latin_chars = sum(1 for ch in text if ch.isascii() and ch.isalnum())
    has_bidi = arabic_chars > 0 and latin_chars > 0

    fertility = round(1.0 + (arabic_chars / max(1, arabic_chars + latin_chars)) * 1.85, 4)
    formatted_html = _isolate_latin_runs(text) if has_bidi else html.escape(text, quote=True)
    within_budget = len(text) <= total_char_budget

    return {
        "aspect_ratio": aspect_ratio,
        "safe_box": [x0, y0, x1, y1],
        "safe_width_px": safe_width_px,
        "safe_height_px": safe_height_px,
        "max_chars_per_line": max_chars_per_line,
        "total_char_budget": total_char_budget,
        "raw_chars": len(text),
        "arabic_chars": arabic_chars,
        "latin_chars": latin_chars,
        "bpe_fertility_multiplier": fertility,
        "has_bidi": has_bidi,
        "formatted_caption": formatted_html,
        "within_budget": within_budget,
        "special_tokens_clean": True,
    }
