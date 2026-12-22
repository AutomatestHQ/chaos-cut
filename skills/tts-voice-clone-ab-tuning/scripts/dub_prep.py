#!/usr/bin/env python3
"""Course-dub prep helpers: pronunciation lexicon application and natural-speed slot fitting.

Ported from course-dub/scripts/lex.py and bon_pick.py slot-fit checks.
Usage:
  dub_prep.py lexicon LEXICON.tsv "Text to speak"
  dub_prep.py max-dur --start S --slot-end E [--prev-end P]
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

EARLY_LEAD_S = 0.50
SLOT_END_MARGIN_S = 0.10
MIN_INTER_LINE_GAP_S = 0.12


def load_lexicon(tsv_path: str | Path) -> list[tuple[str, str]]:
    """Load (term, spoken) pairs from a TSV file with header columns term, spoken."""
    rows: list[tuple[str, str]] = []
    with Path(tsv_path).open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        for row in reader:
            term = (row.get("term") or "").strip()
            spoken = (row.get("spoken") or "").strip()
            if term and spoken:
                rows.append((term, spoken))
    return rows


def apply_lexicon(text: str, entries: list[tuple[str, str]]) -> str:
    """Apply single-pass lexicon substitutions on whole-token boundaries without cascading."""
    repl = {term: spoken for term, spoken in entries if term != spoken}
    if not repl:
        return text
    ordered = sorted(repl, key=len, reverse=True)
    pat = re.compile(rf"(?<![A-Za-z0-9_])(?:{'|'.join(re.escape(k) for k in ordered)})(?![A-Za-z0-9_])")
    return pat.sub(lambda m: repl[m.group(0)], text)


def slot_max_dur_s(
    start_s: float,
    slot_end_s: float,
    *,
    early_s: float = EARLY_LEAD_S,
    margin_s: float = SLOT_END_MARGIN_S,
    prev_end_s: float | None = None,
    gap_s: float = MIN_INTER_LINE_GAP_S,
) -> float:
    """Longest take duration (seconds) that fits a slot at natural speed (atempo 1.0)."""
    earliest = max(0.0, float(start_s) - float(early_s))
    if prev_end_s is not None:
        earliest = max(earliest, float(prev_end_s) + float(gap_s))
    latest = float(slot_end_s) - float(margin_s)
    return round(max(0.0, latest - earliest), 3)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Dub prep helpers (lexicon and natural-speed slot fit).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_lex = sub.add_parser("lexicon")
    p_lex.add_argument("tsv")
    p_lex.add_argument("text")
    p_dur = sub.add_parser("max-dur")
    p_dur.add_argument("--start", type=float, required=True)
    p_dur.add_argument("--slot-end", type=float, required=True)
    p_dur.add_argument("--prev-end", type=float, default=None)
    args = ap.parse_args(argv)
    if args.cmd == "lexicon":
        print(apply_lexicon(args.text, load_lexicon(args.tsv)))
        return 0
    print(slot_max_dur_s(args.start, args.slot_end, prev_end_s=args.prev_end))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
