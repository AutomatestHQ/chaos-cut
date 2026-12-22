#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Pre-render lint for non-deterministic clocks, Arabic split letters, and slide-deck fades."""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

BANNED = (
    (re.compile(r"Math\.random\s*\("), "unseeded Math.random()"),
    (re.compile(r"Date\.now\s*\("), "Date.now()"),
    (re.compile(r"performance\.now\s*\("), "performance.now()"),
    (re.compile(r"requestAnimationFrame\s*\("), "requestAnimationFrame outside the virtual clock"),
)
ARABIC_RE = re.compile(r"[\u0600-\u06FF]")
SPLIT_RE = re.compile(r"""(?:\.split\(\s*['\"]{2}\s*\)|Array\.from\([^)]*\)\.map)""")
FADE_RE = re.compile(r"opacity\s*:\s*interpolate", re.I)
FONT_RE = re.compile(r"fontSize\s*:\s*(\d+)")


def lint_text(text: str, *, path: str = "<src>") -> list[str]:
    fails = []
    for cre, label in BANNED:
        if cre.search(text):
            fails.append(f"{path}: {label}")
    if ARABIC_RE.search(text):
        if "dir=\"rtl\"" not in text and "dir='rtl'" not in text and "direction: rtl" not in text:
            fails.append(f"{path}: Arabic string without dir=rtl")
        if SPLIT_RE.search(text) and "<bdi" not in text:
            fails.append(f"{path}: Arabic split into per-character spans without bdi isolation")
        if re.search(r"[A-Za-z]{2,}", text) and "<bdi" not in text and "unicode-bidi" not in text:
            fails.append(f"{path}: inline Latin inside Arabic without bdi isolation")
    fades = len(FADE_RE.findall(text))
    if fades >= 3 and "camera" not in text.lower() and "translate" not in text.lower():
        fails.append(f"{path}: {fades} opacity-only section fades without camera or world continuity")
    for match in FONT_RE.finditer(text):
        if int(match.group(1)) < 30:
            fails.append(f"{path}: text {match.group(1)} px is under the 30 px mobile floor")
    return fails


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+", type=Path)
    args = ap.parse_args(argv)
    fails = []
    for path in args.paths:
        fails.extend(lint_text(path.read_text(encoding="utf-8"), path=str(path)))
    for line in fails:
        print(line)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
