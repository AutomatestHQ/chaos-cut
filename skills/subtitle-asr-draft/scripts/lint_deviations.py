#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Preflight lint for deviations.json / spoken Arabic word lists (Issue #108 W2 / #106 §6).

Catches:
1. Imperative hamza errors on Egyptian Arabic imperative verbs (`وأفتكر` -> `وافتكر`, `أسمع` -> `اسمع`, etc.).
2. Repeated ad-lib stems in consecutive/nearby tokens (e.g. `فاكر...فاكرها`).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

_DIA = re.compile(r"[\u064B-\u0655\u0640]")
_AR_RE = re.compile(r"[\u0600-\u06FF]")

IMPERATIVE_HAMZA_MAP: dict[str, str] = {
    "وأفتكر": "وافتكر",
    "أفتكر": "افتكر",
    "وأسمع": "واسمع",
    "أسمع": "اسمع",
    "وأعمل": "واعمل",
    "أعمل": "اعمل",
    "وأكتب": "واكتب",
    "أكتب": "اكتب",
    "وأرجع": "وارجع",
    "أرجع": "ارجع",
    "وأفهم": "وافهم",
    "أفهم": "افهم",
    "وأفتح": "وافتح",
    "أفتح": "افتح",
    "وأعرف": "واعرف",
    "أعرف": "اعرف",
}

_SUFFIX_PAT = re.compile(r"(ها|هم|هن|كم|نا|ني|ون|ين|ات|ه|ك|ي)$")


def _strip_diacritics(s: str) -> str:
    return _DIA.sub("", unicodedata.normalize("NFKC", s))


def _arabic_stem(token: str) -> str:
    w = re.sub(r"[^\w\u0600-\u06FF]", "", _strip_diacritics(token))
    w = re.sub(r"^[أإآ]", "ا", w)
    if len(w) > 4 and w[0] in ("و", "ف", "ب", "ك", "ل"):
        w = w[1:]
    if len(w) > 4 and w.startswith("ال"):
        w = w[2:]
    w = _SUFFIX_PAT.sub("", w)
    return w


def lint_tokens(tokens: list[str]) -> list[dict[str, Any]]:
    """Return list of lint issues found in ordered spoken/script tokens."""
    issues: list[dict[str, Any]] = []
    for idx, raw_tok in enumerate(tokens):
        clean = re.sub(r"[^\w\u0600-\u06FF]", "", _strip_diacritics(raw_tok))
        if clean in IMPERATIVE_HAMZA_MAP:
            issues.append({
                "kind": "imperative_hamza",
                "index": idx,
                "token": raw_tok,
                "suggestion": IMPERATIVE_HAMZA_MAP[clean],
                "message": f"Imperative hamza '{raw_tok}' -> '{IMPERATIVE_HAMZA_MAP[clean]}'",
            })
        if not _AR_RE.search(clean):
            continue
        stem = _arabic_stem(clean)
        if len(stem) >= 3:
            for prev_idx in range(max(0, idx - 3), idx):
                prev_clean = re.sub(r"[^\w\u0600-\u06FF]", "", _strip_diacritics(tokens[prev_idx]))
                if not _AR_RE.search(prev_clean):
                    continue
                prev_stem = _arabic_stem(prev_clean)
                if len(prev_stem) >= 3 and (stem == prev_stem or stem.startswith(prev_stem) or prev_stem.startswith(stem)):
                    issues.append({
                        "kind": "repeated_adlib_stem",
                        "index": idx,
                        "prev_index": prev_idx,
                        "token": raw_tok,
                        "prev_token": tokens[prev_idx],
                        "stem": stem,
                        "message": f"Repeated ad-lib stem '{tokens[prev_idx]}' ... '{raw_tok}' (stem '{stem}')",
                    })
                    break
    return issues


def lint_deviations_payload(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Lint deviations.json (`deviations: [{id, kind, script, spoken, t0, t1, ...}]`) for hamza and ad-lib stems."""
    issues: list[dict[str, Any]] = []
    devs = data.get("deviations") or []
    for dev in devs:
        spoken_tokens = str(dev.get("spoken") or "").split()
        for hit in lint_tokens(spoken_tokens):
            issues.append({**hit, "deviation_id": dev.get("id"), "t0": dev.get("t0"), "t1": dev.get("t1")})
    return issues


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input", type=Path, help="deviations.json or words.json")
    ap.add_argument("--fail-on-lint", action="store_true")
    a = ap.parse_args(argv)
    data = json.loads(a.input.read_text(encoding="utf-8"))
    if isinstance(data, dict) and "deviations" in data:
        issues = lint_deviations_payload(data)
    else:
        ws = data["words"] if isinstance(data, dict) else data
        issues = lint_tokens([str(w.get("word", w.get("w", ""))) for w in ws])
    print(json.dumps({"issues": issues, "count": len(issues)}, ensure_ascii=False, indent=2))
    return 1 if (a.fail_on_lint and issues) else 0


if __name__ == "__main__":
    raise SystemExit(main())
