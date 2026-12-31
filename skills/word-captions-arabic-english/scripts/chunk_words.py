#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clause-boundary Arabic/English caption word chunker (Issue #108 W2 / #106 §6).

Groups timed words into storyboard `groups` (`[first_idx, last_idx]`) using house
`captions.group_words_high_energy` and `captions.break_on_pause_ms`, while preventing
dangling Arabic preposition/relative orphans (`اللي`, `على`, `من`, `في`, `إن`, `عن`)
at the end of a chunk when the adjacent chunk/word sits within `neighbor_gap_s < 0.4`.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../shared/scripts"))
import house_standards  # noqa: E402

_DIA = re.compile(r"[\u064B-\u0655\u0640]")
_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي"})

# Raw display forms: اللي, على, من, في, إن, عن
NO_ORPHAN_BOUNDARY_RAW = ("اللي", "على", "من", "في", "إن", "عن")
NO_ORPHAN_BOUNDARY_FOLDED = frozenset(
    re.sub(r"[^\w']", "", _DIA.sub("", unicodedata.normalize("NFKD", w)).translate(_FOLD), flags=re.U)
    for w in NO_ORPHAN_BOUNDARY_RAW
)
SENTENCE_END = tuple(".!?؟…،,")


def _fold_token(text: str) -> str:
    w = _DIA.sub("", unicodedata.normalize("NFKD", str(text or ""))).translate(_FOLD).lower()
    return re.sub(r"[^\w']", "", w, flags=re.U)


def is_no_orphan_boundary(word_text: str) -> bool:
    """True when `word_text` is an Arabic preposition/relative that must not dangle at chunk end."""
    return _fold_token(word_text) in NO_ORPHAN_BOUNDARY_FOLDED


def build_word_groups(
    words: list[dict[str, Any]],
    *,
    max_words: int | None = None,
    pause_ms: float | None = None,
    max_chars: int = 38,
    neighbor_min_s: float = 0.4,
) -> list[list[int]]:
    """Return inclusive `[first_idx, last_idx]` word-index chunks with zero dangling boundary orphans."""
    if not words:
        return []
    if max_words is None:
        raw_gw = house_standards.get("captions.group_words_high_energy")
        if isinstance(raw_gw, (list, tuple)):
            if not raw_gw or any(isinstance(v, bool) or not isinstance(v, int) or v < 1 for v in raw_gw):
                raise ValueError(f"invalid house captions.group_words_high_energy: {raw_gw!r}")
            max_words = max(raw_gw)
        elif isinstance(raw_gw, bool) or not isinstance(raw_gw, int) or raw_gw < 1:
            raise ValueError(f"invalid house captions.group_words_high_energy: {raw_gw!r}")
        else:
            max_words = raw_gw
    elif isinstance(max_words, bool) or not isinstance(max_words, int) or max_words < 1:
        raise ValueError(f"max_words must be a positive int, got {max_words!r}")
    if pause_ms is None:
        pause_ms = float(house_standards.get("captions.break_on_pause_ms"))
    pause_s = pause_ms / 1000.0

    def _wtext(item: dict[str, Any]) -> str:
        return str(item.get("word", item.get("w", ""))).strip()

    def _wstart(item: dict[str, Any]) -> float:
        return float(item.get("start", item.get("s", 0.0)))

    def _wend(item: dict[str, Any]) -> float:
        return float(item.get("end", item.get("e", 0.0)))

    chunks: list[list[int]] = []
    cur: list[int] = []
    for idx, w in enumerate(words):
        txt = _wtext(w)
        if not cur:
            cur = [idx]
            continue
        prev = words[cur[-1]]
        gap = _wstart(w) - _wend(prev)
        cand_chars = sum(len(_wtext(words[i])) for i in cur) + len(cur) + len(txt)
        if (
            len(cur) >= max_words
            or cand_chars > max_chars
            or gap >= pause_s
            or _wtext(prev).endswith(SENTENCE_END)
        ):
            chunks.append(cur)
            cur = [idx]
        else:
            cur.append(idx)
    if cur:
        chunks.append(cur)

    # Boundary repair: eliminate dangling preposition/relative chunks when adjacent word sits within neighbor_min_s.
    # Pop all trailing orphan tokens onto nxt when c has a non-orphan prefix; if c is all-orphan, merge c into nxt.
    i = 0
    while i < len(chunks) - 1:
        c = chunks[i]
        nxt = chunks[i + 1]
        last_w = words[c[-1]]
        nxt_first = words[nxt[0]]
        gap = _wstart(nxt_first) - _wend(last_w)
        if is_no_orphan_boundary(_wtext(last_w)) and gap < neighbor_min_s:
            has_non_orphan = any(not is_no_orphan_boundary(_wtext(words[idx])) for idx in c)
            if has_non_orphan:
                moved: list[int] = []
                while c and is_no_orphan_boundary(_wtext(words[c[-1]])):
                    moved.append(c.pop())
                moved.reverse()
                nxt[:0] = moved
                if len(nxt) > max_words + 1:
                    tail = nxt[max_words:]
                    chunks[i + 1] = nxt[:max_words]
                    chunks.insert(i + 2, tail)
            else:
                # Entire chunk consists of boundary prepositions; merge forward into nxt to avoid pop/pull ping-pong.
                nxt[:0] = c
                chunks.pop(i)
                continue
        i += 1

    return [[c[0], c[-1]] for c in chunks if c]


def find_dangling_orphans(
    words: list[dict[str, Any]],
    groups: list[list[int]] | list[tuple[int, int]],
    *,
    neighbor_min_s: float = 0.4,
) -> list[dict[str, Any]]:
    """Return list of chunks ending with a dangling Arabic preposition/relative where gap < neighbor_min_s."""
    bad: list[dict[str, Any]] = []
    n_words = len(words)
    parsed: list[tuple[int, int]] = []
    for grp in groups:
        if not isinstance(grp, (list, tuple)) or len(grp) != 2:
            raise ValueError(f"invalid group shape: {grp!r}")
        a, b = grp[0], grp[1]
        if isinstance(a, bool) or isinstance(b, bool) or not isinstance(a, int) or not isinstance(b, int):
            raise ValueError(f"group indices must be ints: {grp!r}")
        if not (0 <= a <= b < n_words):
            raise ValueError(f"group indices out of bounds for {n_words} words: {(a, b)}")
        parsed.append((a, b))
    for ci in range(len(parsed) - 1):
        a, b = parsed[ci]
        na, nb = parsed[ci + 1]
        last_w = words[b]
        nxt_first = words[na]
        nxt_last = words[nb]
        txt = str(last_w.get("word", last_w.get("w", ""))).strip()
        gap = float(nxt_first.get("start", nxt_first.get("s", 0.0))) - float(last_w.get("end", last_w.get("e", 0.0)))
        nxt_dur = float(nxt_last.get("end", nxt_last.get("e", 0.0))) - float(nxt_first.get("start", nxt_first.get("s", 0.0)))
        if is_no_orphan_boundary(txt) and gap < neighbor_min_s:
            bad.append({"chunk_index": ci, "word": txt, "word_index": b, "gap_s": round(gap, 3), "neighbor_dur_s": round(nxt_dur, 3)})
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("words", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--max-words", type=int, default=None)
    ap.add_argument("--check", action="store_true", help="Exit 1 if any dangling boundary orphans exist")
    ap.add_argument("--groups-json", type=Path, help="Existing groups JSON (optional with --check)")
    a = ap.parse_args(argv)
    if a.max_words is not None and a.max_words < 1:
        ap.error("--max-words must be >= 1")

    raw = json.loads(a.words.read_text(encoding="utf-8"))
    words = raw["words"] if isinstance(raw, dict) and "words" in raw else raw
    if not isinstance(words, list):
        ap.error("words JSON must be a list or an object containing a 'words' list")
    if a.groups_json:
        raw_groups = json.loads(a.groups_json.read_text(encoding="utf-8"))
        groups = raw_groups["groups"] if isinstance(raw_groups, dict) and "groups" in raw_groups else raw_groups
    else:
        groups = build_word_groups(words, max_words=a.max_words)

    orphans = find_dangling_orphans(words, groups)
    if a.out:
        a.out.write_text(json.dumps({"groups": groups, "orphans": orphans}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"chunks": len(groups), "orphans": len(orphans)}, ensure_ascii=False))
    if a.check and orphans:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
