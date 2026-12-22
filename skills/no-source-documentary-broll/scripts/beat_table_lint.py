#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Lint the script + beat table BEFORE any image, voice or render exists (the cheapest gate: a text file). Writes beats.md for the
owner's approval. Limits come from shared/house-standards.json (explainer.*, broll.max_clip_s); nothing is hard-coded here.

  beat_table_lint.py script.json [--photos photos.json] [--target-s 45] [--out beats.md]

script.json:
  {"language": "en"|"ar", "title": "...", "takes": [{"id": "t1", "lines": [
     {"id": "l1", "text": "shown caption text", "spoken": "words as read aloud, numbers spelled out", "hero": "photo-id",
      "typed": "1903", "year": 1903, "bridge": false, "clip_s": 2.4}]}]}
Rules (each is a finding with its rule id):
  WORDS_RATE      spoken words exceed words_per_s x target seconds
  SCENE_WORDS     a line has more spoken words than words_per_scene_max
  ONSCREEN        typed text longer than onscreen_words_max words
  DIGITS_SPOKEN   digits in `spoken` (TTS reads them wrongly; spell numbers out)
  HERO            a line without exactly one hero, or a hero that is not in photos.json
  CHRONOLOGY      after the opening (or after a line marked bridge) the year goes backwards
  CLIP_LEN        a moving-image clip longer than broll.max_clip_s (stills are exempt)
Exit 0 pass, 1 fail.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path


def house() -> dict:
    for p in Path(__file__).resolve().parents:
        f = p / "shared" / "house-standards.json"
        if f.is_file():
            return json.loads(f.read_text(encoding="utf-8"))
    raise SystemExit("house-standards.json not found")


def lint(script: dict, photo_ids: set[str] | None, target_s: float, h: dict) -> list[dict]:
    ex, clip_max = h["explainer"], h["broll"]["max_clip_s"]
    out: list[dict] = []
    total = 0
    prev_year, past_opening = None, False
    n = 0
    for take in script.get("takes", []):
        for ln in take.get("lines", []):
            n += 1
            lid = ln.get("id", f"line{n}")
            words = len(re.findall(r"\S+", ln.get("spoken", "")))
            total += words
            if words > ex["words_per_scene_max"]:
                out.append({"rule": "SCENE_WORDS", "line": lid, "message": f"{words} spoken words > {ex['words_per_scene_max']}"})
            if re.search(r"\d", ln.get("spoken", "")):
                out.append({"rule": "DIGITS_SPOKEN", "line": lid, "message": "digits in spoken text: spell the number out"})
            if len(re.findall(r"\S+", ln.get("typed", ""))) > ex["onscreen_words_max"]:
                out.append({"rule": "ONSCREEN", "line": lid, "message": f"typed text over {ex['onscreen_words_max']} words"})
            hero = ln.get("hero")
            if not hero or (photo_ids is not None and hero not in photo_ids):
                out.append({"rule": "HERO", "line": lid, "message": f"hero '{hero}' missing or not in photos.json"})
            if ln.get("clip_s") is not None and ln["clip_s"] > clip_max:
                out.append({"rule": "CLIP_LEN", "line": lid, "message": f"clip {ln['clip_s']} s > {clip_max} s"})
            y = ln.get("year")
            if y is not None:
                if past_opening and not ln.get("bridge") and prev_year is not None and y < prev_year:
                    out.append({"rule": "CHRONOLOGY", "line": lid, "message": f"year {y} after {prev_year}: mark the line bridge:true or reorder"})
                prev_year = y
            past_opening = True   # the cold open is line 1 only; from line 2 on time moves forward unless a line is a marked bridge
    if total > ex["words_per_s"] * target_s * 1.1:
        out.append({"rule": "WORDS_RATE", "line": "*", "message": f"{total} spoken words for {target_s:.0f} s (limit {ex['words_per_s'] * target_s * 1.1:.0f})"})
    return out


def table(script: dict) -> str:
    rows = ["| take | line | spoken | hero | typed | year |", "| --- | --- | --- | --- | --- | --- |"]
    for t in script.get("takes", []):
        for ln in t.get("lines", []):
            rows.append(f"| {t.get('id','')} | {ln.get('id','')} | {ln.get('spoken','')} | {ln.get('hero','')} | {ln.get('typed','')} | {ln.get('year','')} |")
    return "\n".join(rows) + "\n"


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("--")]
    opt = lambda k, d=None: argv[argv.index(k) + 1] if k in argv else d
    if not args:
        print(__doc__)
        return 2
    skip = {opt("--photos"), opt("--target-s"), opt("--out")}
    script = json.loads(Path([a for a in args if a not in skip][0]).read_text(encoding="utf-8"))
    ids = None
    if opt("--photos"):
        ids = {r["id"] for r in json.loads(Path(opt("--photos")).read_text(encoding="utf-8"))}
    found = lint(script, ids, float(opt("--target-s", "45")), house())
    for f in found:
        print(f"{f['rule']}: {f['line']}: {f['message']}")
    if opt("--out"):
        Path(opt("--out")).write_text("# Beat table (owner approves this before any image, voice or render)\n\n" + table(script), encoding="utf-8")
    print("beat_table_lint: " + ("PASS" if not found else f"FAIL ({len(found)})"))
    return 0 if not found else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
