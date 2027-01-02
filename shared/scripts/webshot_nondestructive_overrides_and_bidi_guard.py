#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room non-destructive overrides with Arabic cursive lock, harakat clustering, and anchor drift detection."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
import re
from typing import Dict, List
import unicodedata

HARAKAT_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")
ARABIC_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]")
LATIN_RUN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+-]*")


@dataclass(frozen=True)
class OverrideEntry:
    anchor_id: str
    source_text_sha256: str
    at_s: float
    style: Dict[str, str]

    def __post_init__(self) -> None:
        if not isinstance(self.anchor_id, str) or not self.anchor_id.strip():
            raise ValueError("anchor_id must be non-empty")
        if isinstance(self.at_s, bool) or not math.isfinite(float(self.at_s)) or float(self.at_s) < 0.0:
            raise ValueError(f"at_s must be a finite non-negative number, got {self.at_s!r}")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def contains_arabic(text: str) -> bool:
    return bool(ARABIC_RE.search(text))


def split_word_clusters_preserving_harakat(text: str) -> List[str]:
    """Never split Arabic into per-code-unit inline-block spans; keep cursive words and harakat intact."""
    if not text:
        return []
    if contains_arabic(text):
        return [tok for tok in re.split(r"(\s+)", text) if tok]
    # Non-Arabic: keep combining marks attached to base grapheme
    clusters: List[str] = []
    for ch in text:
        if clusters and (HARAKAT_RE.match(ch) or unicodedata.combining(ch) > 0):
            clusters[-1] += ch
        else:
            clusters.append(ch)
    return clusters


def isolate_bidi_latin_runs(text: str) -> str:
    """Wrap embedded LTR tokens inside Arabic copy in <bdi dir="ltr">...</bdi>."""
    if not contains_arabic(text):
        return text
    return LATIN_RUN_RE.sub(lambda m: f'<bdi dir="ltr">{m.group(0)}</bdi>', text)


def validate_override_anchors(
    dom_texts_by_anchor: Dict[str, str],
    overrides: List[OverrideEntry],
) -> Dict[str, object]:
    """Detect silent drift when agents rewrite copy without updating semantic anchor hashes."""
    drifted: List[str] = []
    missing: List[str] = []
    valid: List[str] = []
    for entry in overrides:
        if entry.anchor_id not in dom_texts_by_anchor:
            missing.append(entry.anchor_id)
            continue
        actual_hash = sha256_text(dom_texts_by_anchor[entry.anchor_id])
        if actual_hash != entry.source_text_sha256:
            drifted.append(entry.anchor_id)
        else:
            valid.append(entry.anchor_id)
    return {
        "ok": len(drifted) == 0 and len(missing) == 0,
        "valid": valid,
        "drifted": drifted,
        "missing": missing,
        "cap_band_shift_px": 0,
    }
