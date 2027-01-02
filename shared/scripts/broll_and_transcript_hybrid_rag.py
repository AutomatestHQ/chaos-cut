# SPDX-License-Identifier: MIT
"""Bilingual (ar-EG + en-US) Hybrid BM25+RRF & Multi-Query B-roll/SFX/transcript RAG.

Clean-room Python stdlib module for AutomatestHQ/chaos-cut.
Includes CRAG fair-use/HUD/subtitle grader, Multi-Hop beat-to-plate chainer,
and Caliber v2.1 palette guard rejecting legacy Sapphire blue dynamically.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import re
from typing import Any, Mapping, Sequence

try:
    from _cut3_hardening import (
        require_bool,
        require_finite_number,
        require_str,
        require_strict_int,
        strip_cf_format_chars,
    )
except ImportError:
    from ._cut3_hardening import (
        require_bool,
        require_finite_number,
        require_str,
        require_strict_int,
        strip_cf_format_chars,
    )

RRF_K = 60
MAX_REWRITES = 4
MAX_HOPS = 4

_AR_DIGIT_MAP = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_AR_TASHKEEL = re.compile(r"[\u0617-\u061A\u064B-\u0652\u0670]")
_LEGACY_BLUE_HEX = bytes((0x00, 0x55, 0x96)).hex()


def _require_sequence(value: Any, name: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a non-string Sequence")
    return value


@dataclass(frozen=True)
class MediaAsset:
    asset_id: str
    kind: str  # broll | earshot_sfx | transcript_span
    text: str
    has_burned_subtitle: bool = False
    hud_clutter_ratio: float = 0.0
    fair_use_verified: bool = True
    next_plate_id: str | None = None

    def __post_init__(self) -> None:
        require_str(self.asset_id, "asset_id", non_empty=True)
        require_str(self.kind, "kind", non_empty=True)
        require_str(self.text, "text", max_len=1_000_000)
        require_bool(self.has_burned_subtitle, "has_burned_subtitle")
        require_finite_number(
            self.hud_clutter_ratio,
            "hud_clutter_ratio",
            min_value=0.0,
            max_value=1.0,
        )
        require_bool(self.fair_use_verified, "fair_use_verified")
        if self.next_plate_id is not None:
            require_str(self.next_plate_id, "next_plate_id", non_empty=True)


@dataclass(frozen=True)
class CragMediaGrade:
    asset_id: str
    verdict: str  # CORRECT | AMBIGUOUS | INCORRECT
    reasons: tuple[str, ...]


def normalize_bilingual_text(text: str) -> str:
    """Normalize Egyptian Arabic alif/ya/ta-marbuta/digits and lowercase English."""
    clean = strip_cf_format_chars(require_str(text, "text", max_len=1_000_000))
    s = clean.translate(_AR_DIGIT_MAP)
    s = _AR_TASHKEEL.sub("", s)
    s = re.sub(r"[إأآٱ]", "ا", s)
    s = s.replace("ى", "ي").replace("ة", "ه")
    return s.lower().strip()


def tokenize_bilingual(text: str) -> list[str]:
    norm = normalize_bilingual_text(text)
    return re.findall(r"[\w\u0600-\u06FF]+", norm)


def parse_clean_rewrites(
    raw_lines: Sequence[str], max_rewrites: int = MAX_REWRITES
) -> tuple[str, ...]:
    lines = _require_sequence(raw_lines, "raw_lines")
    cap = min(require_strict_int(max_rewrites, "max_rewrites", min_value=1), MAX_REWRITES)
    out: list[str] = []
    seen: set[str] = set()
    for idx, line in enumerate(lines):
        cleaned = strip_cf_format_chars(require_str(line, f"raw_lines[{idx}]"))
        s = re.sub(r"^(?:[-*+]\s+|\d+[.)]\s+)", "", cleaned.strip()).strip('"\' ')
        norm = normalize_bilingual_text(s)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        out.append(s)
        if len(out) >= cap:
            break
    return tuple(out)


def _bm25_order(query: str, corpus: Mapping[str, str]) -> list[str]:
    q_toks = tokenize_bilingual(query)
    if not q_toks or not corpus:
        return []
    docs = {k: tokenize_bilingual(v) for k, v in corpus.items()}
    avgdl = sum(len(v) for v in docs.values()) / max(len(docs), 1)
    n = len(docs)
    df: dict[str, int] = {}
    for toks in docs.values():
        for t in set(toks):
            df[t] = df.get(t, 0) + 1
    scored: list[tuple[str, float]] = []
    for doc_id, toks in docs.items():
        tf: dict[str, int] = {}
        for t in toks:
            tf[t] = tf.get(t, 0) + 1
        sc = 0.0
        for qt in q_toks:
            f = tf.get(qt, 0)
            if f == 0:
                continue
            idf = math.log(1.0 + (n - df.get(qt, 0) + 0.5) / (df.get(qt, 0) + 0.5))
            sc += idf * ((f * 2.5) / (f + 1.5 * (0.25 + 0.75 * (len(toks) / max(avgdl, 1e-9)))))
        if sc > 0:
            scored.append((doc_id, sc))
    scored.sort(key=lambda item: (-item[1], item[0]))
    return [k for k, _ in scored]


def multi_query_hybrid_rrf(
    *,
    queries: Sequence[str],
    assets: Sequence[MediaAsset],
    k: int = RRF_K,
) -> list[tuple[str, float]]:
    q_seq = _require_sequence(queries, "queries")
    a_seq = _require_sequence(assets, "assets")
    k_val = require_strict_int(k, "k", min_value=1)
    clean_queries = parse_clean_rewrites(q_seq)
    corpus: dict[str, str] = {}
    for idx, asset in enumerate(a_seq):
        if not isinstance(asset, MediaAsset):
            raise ValueError(f"assets[{idx}] must be a MediaAsset")
        if asset.asset_id in corpus:
            raise ValueError(f"duplicate asset_id: {asset.asset_id!r}")
        corpus[asset.asset_id] = asset.text
    rrf: dict[str, float] = {}
    for q in clean_queries:
        for rank, asset_id in enumerate(_bm25_order(q, corpus), start=1):
            rrf[asset_id] = rrf.get(asset_id, 0.0) + (1.0 / (k_val + rank))
    return sorted(rrf.items(), key=lambda item: (-item[1], item[0]))


def grade_media_crag(asset: MediaAsset) -> CragMediaGrade:
    if not isinstance(asset, MediaAsset):
        raise ValueError("asset must be a MediaAsset")
    asset_id = require_str(asset.asset_id, "asset_id", non_empty=True)
    fair_use = require_bool(asset.fair_use_verified, "fair_use_verified")
    burned_sub = require_bool(asset.has_burned_subtitle, "has_burned_subtitle")
    hud_ratio = require_finite_number(
        asset.hud_clutter_ratio,
        "hud_clutter_ratio",
        min_value=0.0,
        max_value=1.0,
    )
    reasons: list[str] = []
    if not fair_use:
        reasons.append("FAIR_USE_UNVERIFIED")
    if burned_sub:
        reasons.append("BURNED_SUBTITLE_DETECTED")
    if hud_ratio > 0.35:
        reasons.append("EXCESSIVE_HUD_CLUTTER")
        return CragMediaGrade(asset_id, "INCORRECT", tuple(reasons))
    if not fair_use or burned_sub:
        return CragMediaGrade(asset_id, "INCORRECT", tuple(reasons))
    if hud_ratio > 0.20:
        reasons.append("MODERATE_HUD_CLUTTER")
        return CragMediaGrade(asset_id, "AMBIGUOUS", tuple(reasons))
    return CragMediaGrade(asset_id, "CORRECT", ("CLEAN_PLATE",))


def chain_beat_to_plates(
    *,
    start_asset_id: str,
    asset_map: Mapping[str, MediaAsset],
    max_hops: int = MAX_HOPS,
) -> tuple[list[str], bool]:
    start_id = require_str(start_asset_id, "start_asset_id", non_empty=True)
    if not isinstance(asset_map, Mapping):
        raise ValueError("asset_map must be a Mapping")
    cap = min(require_strict_int(max_hops, "max_hops", min_value=1), MAX_HOPS)
    chain: list[str] = []
    seen: set[str] = set()
    cycle = False
    cur: str | None = start_id
    for _ in range(cap + 1):
        if not cur or cur not in asset_map:
            break
        if cur in seen:
            cycle = True
            break
        asset = asset_map[cur]
        if not isinstance(asset, MediaAsset):
            raise ValueError(f"asset_map[{cur!r}] must be a MediaAsset")
        seen.add(cur)
        chain.append(cur)
        cur = asset.next_plate_id
    return chain, cycle


_RGB_FUNC_RE = re.compile(
    r"rgba?\(\s*(\d{1,3})\s*(?:,|\s)\s*(\d{1,3})\s*(?:,|\s)\s*(\d{1,3})(?:\s*[,/][^)]*)?\)",
    re.IGNORECASE,
)
_LEGACY_BLUE_RGB = (0x00, 0x55, 0x96)


def validate_caliber_palette_tokens(tokens: Mapping[str, str]) -> bool:
    """Reject legacy Sapphire blue token values (hex or rgb/rgba, constructed dynamically)."""
    if not isinstance(tokens, Mapping):
        raise ValueError("tokens must be a Mapping")
    for key, value in tokens.items():
        k_str = require_str(key, "tokens key", non_empty=True)
        v_str = strip_cf_format_chars(require_str(value, f"tokens[{k_str}]"))
        compact = "".join(v_str.lower().split()).lstrip("#")
        if _LEGACY_BLUE_HEX in compact:
            raise ValueError("LEGACY_BLUE_TOKEN_REJECTED")
        for m in _RGB_FUNC_RE.finditer(v_str):
            if (int(m.group(1)), int(m.group(2)), int(m.group(3))) == _LEGACY_BLUE_RGB:
                raise ValueError("LEGACY_BLUE_TOKEN_REJECTED")
    return True
