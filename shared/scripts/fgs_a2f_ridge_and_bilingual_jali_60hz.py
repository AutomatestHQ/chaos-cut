# SPDX-License-Identifier: MIT
"""A2F 1D ridge helper, 30->60 Hz upsampler, VOR gaze gain, and bilingual JALI classes (FGS-CUT-S1)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
import sys
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import _cut3_hardening as _h  # noqa: E402

_BIL_CHARS: frozenset[str] = frozenset("mbpمبپ")
_LAB_CHARS: frozenset[str] = frozenset("fvف")
_EMP_CHARS: frozenset[str] = frozenset("طضصظ")


def _require_sequence(value: Any, name: str) -> Sequence[Any]:
    """Require a non-string, non-bytes Sequence."""
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence (not str/bytes)")
    return value


def parse_words(ps: Sequence[Mapping[str, Any]]) -> list[tuple[str, float]]:
    """Extract (token, start_s) pairs from word-timing mappings."""
    items = _require_sequence(ps, "ps")
    out: list[tuple[str, float]] = []
    for idx, entry in enumerate(items):
        if not isinstance(entry, Mapping):
            raise ValueError(f"ps[{idx}] must be a mapping")
        for key in entry:
            _h.require_str(key, f"ps[{idx}] key")
        raw_word = (
            _h.require_str(entry["word"], f"ps[{idx}].word")
            if "word" in entry and entry["word"] is not None
            else ""
        )
        raw_text = (
            _h.require_str(entry["text"], f"ps[{idx}].text")
            if "text" in entry and entry["text"] is not None
            else ""
        )
        token = raw_word or raw_text
        if not token:
            continue
        if "start" in entry:
            raw_t = entry["start"]
        elif "start_s" in entry:
            raw_t = entry["start_s"]
        elif "t0" in entry:
            raw_t = entry["t0"]
        else:
            raw_t = 0.0
        t = _h.require_finite_number(raw_t, f"ps[{idx}].start")
        out.append((token, t))
    return out


def up60(v: Sequence[float]) -> list[float]:
    """Linearly insert midpoint samples to upsample a 30 Hz curve to 60 Hz."""
    seq = _require_sequence(v, "v")
    vals = [_h.require_finite_number(x, f"v[{i}]") for i, x in enumerate(seq)]
    if not vals:
        return []
    out: list[float] = []
    for i in range(len(vals) - 1):
        mid = _h.require_finite_number(0.5 * (vals[i] + vals[i + 1]), f"up60_mid[{i}]")
        out.append(vals[i])
        out.append(mid)
    out.append(vals[-1])
    return out


def vor(yaw: float, g: float = -0.96) -> float:
    """Compute vestibulo-ocular reflex counter-rotation rounded to 4 decimals."""
    yaw_f = _h.require_finite_number(yaw, "yaw")
    g_f = _h.require_finite_number(g, "g")
    return round(_h.require_finite_number(yaw_f * g_f, "vor"), 4)


def ridge1d(
    a: Sequence[Sequence[float]],
    y: Sequence[float],
    lam: float = 0.01,
) -> list[float]:
    """Solve independent per-column damped ridge projections for design matrix a and target y."""
    rows_raw = _require_sequence(a, "a")
    y_raw = _require_sequence(y, "y")
    lam_f = _h.require_finite_number(lam, "lam", min_value=0.0)
    if len(rows_raw) == 0:
        raise ValueError("a must be non-empty")
    if len(rows_raw) != len(y_raw):
        raise ValueError("a and y must have matching lengths")

    y_vals = [_h.require_finite_number(val, f"y[{i}]") for i, val in enumerate(y_raw)]
    rows: list[list[float]] = []
    n_cols: int | None = None
    for i, row_raw in enumerate(rows_raw):
        row_seq = _require_sequence(row_raw, f"a[{i}]")
        if len(row_seq) == 0:
            raise ValueError(f"a[{i}] must be non-empty")
        if n_cols is None:
            n_cols = len(row_seq)
        elif len(row_seq) != n_cols:
            raise ValueError("a must be rectangular")
        rows.append([_h.require_finite_number(cell, f"a[{i}][{j}]") for j, cell in enumerate(row_seq)])

    assert n_cols is not None
    out: list[float] = []
    for j in range(n_cols):
        num = _h.require_finite_number(
            sum(rows[i][j] * y_vals[i] for i in range(len(rows))),
            f"ridge1d.num[{j}]",
        )
        denom = _h.require_finite_number(
            sum(rows[i][j] * rows[i][j] for i in range(len(rows))) + lam_f,
            f"ridge1d.denom[{j}]",
            strict_gt=0.0,
        )
        out.append(_h.require_finite_number(num / denom, f"ridge1d[{j}]"))
    return out


def jali_cls(ch: str) -> str:
    """Classify an English or Arabic character into JALI viseme group (BIL/LAB/EMP/NEU)."""
    c = _h.strip_cf_format_chars(_h.require_str(ch, "ch", max_len=16)).lower()
    if c in _BIL_CHARS:
        return "BIL"
    if c in _LAB_CHARS:
        return "LAB"
    if c in _EMP_CHARS:
        return "EMP"
    return "NEU"
