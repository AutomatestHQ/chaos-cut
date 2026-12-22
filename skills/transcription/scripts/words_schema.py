#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""words_schema.py: the ONE word-file contract of the transcription chain and converters for the legacy list schema.

CANONICAL (what onset_snap.py, remap_timeline.py, the Remotion captions and every file in this skill read and write):
  {"schemaVersion": "1.1", "timeline": "source"|"edited", "language": "ar", "words": [{"word", "start", "end", "prob"?, "lang"?, "key"?, ...}]}
LEGACY (ctc_align.py, caption_sync.py, spoken_vs_script.py): a bare list or {"words": [...]} of {"w", "s", "e", "src"?}.
Helpers load either and return canonical dicts; they never drop extra keys (emphasis key, colour, lang, prob).

CLI: words_schema.py to-canonical IN OUT | to-legacy IN OUT | check IN | merge-times IN OUT --times CTC.json   (check exits 1 when a word lacks word/start/end or has a non-finite time)."""
from __future__ import annotations

import argparse
import json
import math
import sys

SCHEMA_VERSION = "1.1"
_LEGACY = {"w": "word", "s": "start", "e": "end"}


def _items(data):
    if isinstance(data, dict):
        if "words" not in data:
            raise ValueError("word file is a dict without a 'words' list")
        return data["words"]
    if isinstance(data, list):
        return data
    raise ValueError(f"word file must be a list or an object with 'words', got {type(data).__name__}")


def to_canonical_word(x: dict) -> dict:
    """{w,s,e,...} or {word,start,end,...} -> {word,start,end,...} (extra keys kept; a legacy short key never overrides a long one)."""
    out = dict(x)
    for short, long in _LEGACY.items():
        if short in out:
            val = out.pop(short)
            out.setdefault(long, val)
    return out


def to_legacy_word(x: dict) -> dict:
    out = dict(x)
    for short, long in _LEGACY.items():
        if long in out:
            out[short] = out.pop(long)
    return out


def load_words(path_or_data) -> list[dict]:
    """Canonical word dicts from a path, a parsed list or a parsed envelope."""
    data = path_or_data
    if isinstance(path_or_data, (str, bytes)) or hasattr(path_or_data, "__fspath__"):
        with open(path_or_data, encoding="utf-8") as fh:
            data = json.load(fh)
    return [to_canonical_word(w) for w in _items(data)]


def load_envelope(path) -> dict:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, dict):
        return {**{k: v for k, v in data.items() if k != "words"}, "words": [to_canonical_word(w) for w in _items(data)]}
    return {"schemaVersion": SCHEMA_VERSION, "words": [to_canonical_word(w) for w in _items(data)]}


def apply_times(words: list[dict], timed: list[dict]) -> list[dict]:
    """Copy start/end from a timed list (ctc_align.py output, legacy or canonical) onto canonical words BY INDEX, keeping every other key.
    Lengths must match: ctc_align.py aligns exactly the words it was given."""
    if len(words) != len(timed):
        raise ValueError(f"{len(words)} words vs {len(timed)} timed entries")
    out = []
    for w, t in zip(words, timed):
        t = to_canonical_word(t)
        merged = {**w, "start": t["start"], "end": t["end"], "timing_src": t.get("src", "timed")}
        if is_finite_number(t.get("ctc_score")):
            merged["ctc_score"] = round(float(t["ctc_score"]), 4)
        out.append(merged)
    return out


def is_finite_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def missing_fields(words: list[dict]) -> list[tuple[int, str]]:
    """(index, key) for every word that lacks word/start/end, has a start or end that is not a finite number (NaN, Infinity, a string), or a prob
    that is present but not a finite number. Every NaN comparison is False, so a NaN would otherwise sail through every threshold check."""
    bad = []
    for i, w in enumerate(words):
        for k in ("word", "start", "end"):
            if k not in w or w[k] is None or (k == "word" and not str(w[k]).strip()) or (k != "word" and not is_finite_number(w[k])):
                bad.append((i, k))
        if w.get("prob") is not None and not is_finite_number(w["prob"]):
            bad.append((i, "prob"))
        if w.get("ctc_score") is not None and not is_finite_number(w["ctc_score"]):
            bad.append((i, "ctc_score"))
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("to-canonical", "to-legacy", "check", "merge-times"))
    ap.add_argument("src"); ap.add_argument("dst", nargs="?"); ap.add_argument("--times", help="merge-times: ctc_align.py output to copy start/end from")
    a = ap.parse_args(argv)
    env = load_envelope(a.src)
    if a.mode == "merge-times":
        if not (a.dst and a.times):
            ap.error("merge-times needs dst and --times")
        env["words"] = apply_times(env["words"], load_words(a.times))
        with open(a.dst, "w", encoding="utf-8") as fh:
            json.dump(env, fh, ensure_ascii=False, indent=1)
        print(f"{len(env['words'])} words re-timed -> {a.dst}")
        return 0
    if a.mode == "check":
        bad = missing_fields(env["words"])
        for i, k in bad[:20]:
            print(f"word[{i}] missing {k}")
        print(f"{len(env['words'])} words, {len(bad)} problem(s)")
        return 1 if bad else 0
    if not a.dst:
        ap.error("dst is required")
    words = env["words"] if a.mode == "to-canonical" else [to_legacy_word(w) for w in env["words"]]
    payload = {**{k: v for k, v in env.items() if k != "words"}, "words": words} if a.mode == "to-canonical" else words
    with open(a.dst, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
    print(f"{len(words)} words -> {a.dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
