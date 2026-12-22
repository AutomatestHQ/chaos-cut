#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Write the SFX cue list for a title opener from the SAME timing the opener uses (house motion.word_stagger_ms, floor to the frame),
so each sound lands on its reveal frame (shift-left stage 'compose': the cue list is checked before any render).

  opener_cues.py lines.json --fps 30 --sounds whoosh=sfx/whoosh1.mp3,hit=sfx/hit1.wav|sfx/hit2.wav --out cues.json [--exit-frame N]

lines.json: [{"words": [{"word": "ONE", "lang": "en", "emphasis": false}, ...]}, ...]   (the opener's lines prop)
Cues: a whoosh on frame 0 (the entrance), a hit on each emphasised word's start frame, and a whoosh on the exit frame if given.
Each cue is placed house sfx_mix.first_transient after the picture event, read as frames from the house file. Exit 0.
"""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path


def house() -> dict:
    for p in Path(__file__).resolve().parents:
        f = p / "shared" / "house-standards.json"
        if f.is_file():
            return json.loads(f.read_text(encoding="utf-8"))
    raise SystemExit("house-standards.json not found")


def lead_frames(h: dict) -> int:
    m = re.match(r"(\w+) frame", str(h["sfx_mix"]["first_transient"]))
    words = {"one": 1, "two": 2, "zero": 0}
    return words.get(m.group(1), 1) if m else 1


def word_starts(lines: list[dict], fps: int, stagger_ms: float, start: int = 0) -> list[list[int]]:
    """Mirror of openerMath.wordStartFrames (tests compare both)."""
    step = max(1, math.floor(stagger_ms / 1000 * fps + 1e-6))
    n, out = 0, []
    for ln in lines:
        row = []
        for _ in ln["words"]:
            row.append(start + step * n)
            n += 1
        out.append(row)
    return out


def cues(lines: list[dict], fps: int, sounds: dict, h: dict, exit_frame: int | None = None) -> list[dict]:
    """sounds values may list variants with '|' (hit=sfx/h1.wav|sfx/h2.wav); each cue takes the first variant whose last use is at least
    house sfx_mix.same_sample_min_gap_s ago, and a cue with no free variant is dropped (printed as skipped) rather than repeating a sample."""
    missing = [k for k in ("whoosh", "hit") if not str(sounds.get(k, "")).strip("|")]
    if missing:   # an empty src reaches Remotion as a 404 on public/ at render time; stop here instead
        raise SystemExit(f"no sound file for: {', '.join(missing)}")
    rng = h["motion"]["word_stagger_ms"]
    starts = word_starts(lines, fps, (rng[0] + rng[1]) / 2)
    lead = lead_frames(h)
    gap = h["sfx_mix"]["same_sample_min_gap_s"] * fps
    last: dict[str, int] = {}
    out: list[dict] = []

    def add(event: str, ef: int, role: str, key: str) -> None:
        f = ef + lead
        for s in str(sounds[key]).split("|"):
            if s not in last or f - last[s] >= gap:
                last[s] = f
                out.append({"event": event, "event_frame": ef, "frame": f, "role": role, "sound": s})
                return
        print(f"skipped {event}: every '{key}' variant used less than the house gap ago", file=sys.stderr)

    add("entrance", 0, "whoosh", "whoosh")
    for li, ln in enumerate(lines):
        for wi, w in enumerate(ln["words"]):
            if w.get("emphasis"):
                add(f"reveal:{w['word']}", starts[li][wi], "impact", "hit")
    if exit_frame is not None:
        add("exit", exit_frame, "whoosh", "whoosh")
    return out


def main(argv: list[str]) -> int:
    opt = lambda k, d=None: argv[argv.index(k) + 1] if k in argv else d
    if not argv or argv[0].startswith("--"):
        print(__doc__)
        return 2
    lines = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    sounds = dict(kv.split("=", 1) for kv in opt("--sounds", "").split(",") if kv)
    ex = opt("--exit-frame")
    c = cues(lines, int(opt("--fps", "30")), sounds, house(), int(ex) if ex else None)
    Path(opt("--out", "cues.json")).write_text(json.dumps(c, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{len(c)} cues -> {opt('--out', 'cues.json')}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
