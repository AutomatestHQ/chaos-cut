#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Source lint for title-opener / kinetic-type components. Runs BEFORE any render (shift-left stage 'script'): the mistakes that
cost a whole render (broken Arabic joins, a non-brand font, a non-seek-safe animation that flickers on re-render) are visible in the
source. Exit 0 = clean, 1 = at least one finding. No dependencies beyond the standard library.

  python3 opener_lint.py templates/HandjetTitleOpener.tsx [more .ts/.tsx ...] [--brand-kit remotion/public/brand/brand-kit.json] [--json]

The font rule checks the BRAND's title font (brand-kit fonts.title.family, or fonts.arabic in older kits). Without --brand-kit the
retro example kit is used (Handjet).

Findings:
  PER_GLYPH_SPLIT   text split into single characters without a nearby 'lang === "en"' guard or an 'RTL-SAFE' comment
  LETTER_SPACING    non-zero letterSpacing without an 'RTL-SAFE' comment on the same or previous line (breaks Arabic joins)
  FONT              a fontFamily that is neither the TITLE_FONT constant nor a literal naming the brand's title family
  NOT_SEEK_SAFE     Math.random, Date, timers, requestAnimationFrame, CSS animation/transition/@keyframes
  IMPORT            an import outside remotion, react, relative files and the bidi/font helpers (record its licence first)
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ALLOWED_IMPORT = re.compile(r"^(remotion|react|react-dom|@remotion/[\w-]+)$")
RULES = [
    ("NOT_SEEK_SAFE", re.compile(r"Math\.random\s*\(|Date\.now\s*\(|new\s+Date\s*\(|\bsetTimeout\s*\(|\bsetInterval\s*\(|requestAnimationFrame\s*\(|@keyframes|\banimation\s*:|\btransition\s*:")),
]
SPLIT = re.compile(r"Array\.from\(\s*[\w.]+\s*\)|\.split\(\s*(?:\"\"|'')\s*\)|\[\.\.\.\s*[\w.]+\s*\]")
LETTER = re.compile(r"letterSpacing\s*:\s*(?=\S)(?!0(?![\d.])|[\x27\x22]0(?:px|em)?[\x27\x22]|[\x27\x22]normal)")
FONT = re.compile(r"fontFamily\s*:\s*([^,}\n]+)")
IMPORT = re.compile(r"""^\s*import\s+(?:[^'"]+\s+from\s+)?['"]([^'"]+)['"]""", re.M)


DEFAULT_KIT = Path(__file__).resolve().parents[2] / "brand-kit-manifest" / "templates" / "brand-kit.retro.example.json"


def title_family(kit_path: Path | None = None) -> str:
    kit = json.loads(Path(kit_path or DEFAULT_KIT).read_text(encoding="utf-8"))
    f = kit.get("fonts", {})
    fam = (f.get("title") or {}).get("family") or f.get("arabic")
    if not fam:
        raise SystemExit("brand kit has neither fonts.title.family nor fonts.arabic")
    return fam


def lint_text(name: str, text: str, family: str | None = None) -> list[dict]:
    family = family or title_family()
    out: list[dict] = []
    lines = text.splitlines()

    def add(kind: str, i: int, msg: str) -> None:
        out.append({"file": name, "line": i + 1, "rule": kind, "message": msg})

    for i, ln in enumerate(lines):
        code = ln.split("//", 1)[0]
        for kind, rx in RULES:
            if rx.search(code):
                add(kind, i, "not a pure function of the frame: " + code.strip()[:80])
        if SPLIT.search(code):
            ctx = "\n".join(lines[max(0, i - 6): i + 1])
            if 'lang === "en"' not in ctx and "RTL-SAFE" not in ctx:
                add("PER_GLYPH_SPLIT", i, "per-character split without a Latin-only guard: Arabic joins break (add lang === \"en\" or RTL-SAFE with a reason)")
        if LETTER.search(code) and "RTL-SAFE" not in "\n".join(lines[max(0, i - 1): i + 1]):
            add("LETTER_SPACING", i, "letterSpacing breaks cursive joins: use 0 for Arabic runs")
        m = FONT.search(code)
        if m:
            v = m.group(1).strip()
            if not (v.startswith("TITLE_FONT") or v.startswith("HANDJET") or family in v or v.startswith("props.") or v.startswith("font")):
                add("FONT", i, f"font is not the brand title font '{family}': " + v[:60])
    for m in IMPORT.finditer(text):
        mod = m.group(1)
        if mod.startswith(".") or mod.endswith(".json") or ALLOWED_IMPORT.match(mod):
            continue
        add("IMPORT", text[: m.start()].count("\n"), f"third-party import '{mod}': log its licence (asset-licences-log) and keep GPL/AGPL out")
    return out


def main(argv: list[str]) -> int:
    as_json = "--json" in argv
    kit = argv[argv.index("--brand-kit") + 1] if "--brand-kit" in argv else None
    files = [a for a in argv if not a.startswith("--") and a != kit]
    family = title_family(Path(kit) if kit else None)
    if not files:
        print(__doc__)
        return 2
    findings: list[dict] = []
    for f in files:
        findings += lint_text(f, Path(f).read_text(encoding="utf-8"), family)
    if as_json:
        print(json.dumps({"ok": not findings, "findings": findings}, indent=1))
    else:
        for x in findings:
            print(f"{x['file']}:{x['line']}: {x['rule']}: {x['message']}")
        print("opener_lint: " + ("PASS" if not findings else f"FAIL ({len(findings)} finding(s))"))
    return 0 if not findings else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
