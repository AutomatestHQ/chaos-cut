#!/usr/bin/env python3
"""Remap word timestamps from the SOURCE timeline to the EDITED timeline using an edit decision list, so captions follow cuts and speed-ups.
Usage: remap_timeline.py --edl edl.json --words words.source.json --out words.json
EDL (same file drives build_edit.py): {"fps":30,"segments":[{"id":"A","srcStart":0.34,"srcEnd":2.12,"speed":3.141,"outDur":0.5667}, ...]}  (segments in output order)
A time inside a segment maps to  acc + (t - srcStart)/speed ; a time inside a removed gap snaps to the start of the next kept segment.
Run it AFTER onset snapping (snap on the source timeline where the audio is untouched). Output keeps "timeline":"edited" - Remotion reads only this file."""
from __future__ import annotations

import argparse
import json


def remap_time(edl: dict, t: float) -> float:
    acc = 0.0
    for s in edl.get("segments", []):
        if s["srcStart"] - 1e-6 <= t <= s["srcEnd"] + 1e-6:
            return round(acc + (t - s["srcStart"]) / s["speed"], 3)
        acc += s["outDur"]
    acc = 0.0
    for s in edl.get("segments", []):
        if t < s["srcStart"]:
            return round(acc, 3)
        acc += s["outDur"]
    return round(acc, 3)


def remap_words_to_edl(edl: dict, words: list[dict], drop_cut_zero_dur: bool = True) -> list[dict]:
    out: list[dict] = []
    for w in words:
        s_new = remap_time(edl, float(w["start"]))
        e_new = remap_time(edl, float(w["end"]))
        if drop_cut_zero_dur and e_new <= s_new:
            continue
        out.append({**w, "start": s_new, "end": e_new})
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--edl", required=True)
    ap.add_argument("--words", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    with open(a.edl, encoding="utf-8") as fh:
        edl = json.load(fh)
    with open(a.words, encoding="utf-8") as fh:
        src = json.load(fh)
    out = remap_words_to_edl(edl, src.get("words", []), drop_cut_zero_dur=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump({**{k: v for k, v in src.items() if k != "words"}, "timeline": "edited", "words": out}, fh, ensure_ascii=False, indent=1)
    print(len(out), "tokens; last", out[-1] if out else None)


if __name__ == "__main__":
    main()
