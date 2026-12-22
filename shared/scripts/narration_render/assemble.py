#!/usr/bin/env python
# SPDX-License-Identifier: Apache-2.0
"""Assemble the picked chunk takes with the planned gaps into one 24 kHz mono wav (the input of finish_chain.py).

usage: assemble.py --jobs jobs.json --set full --picks picks.json --out full.24k.wav
Every chunk of the set must have a pick, and every take must be 24 kHz. Gaps come from each chunk's gap_after (seconds of digital silence;
the room-tone mix in the next step fills them). Speech is never sped up."""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--jobs", required=True)
    ap.add_argument("--set", dest="set_name", required=True)
    ap.add_argument("--picks", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    jobs = json.loads(Path(a.jobs).read_text(encoding="utf-8"))[a.set_name]
    picks = json.loads(Path(a.picks).read_text(encoding="utf-8"))
    missing = [j["id"] for j in jobs if j["id"] not in picks]
    if missing:
        sys.exit(f"no pick for chunks: {missing}")
    sr, parts = 24000, []
    for j in jobs:
        w, s = sf.read(picks[j["id"]], dtype="float32")
        if s != sr or w.ndim != 1:
            sys.exit(f"{picks[j['id']]}: expected 24 kHz mono, got {s} Hz, shape {w.shape}")
        parts.append(w)
        if j["gap_after"]:
            parts.append(np.zeros(int(j["gap_after"] * sr), np.float32))
    wav = np.concatenate(parts)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    sf.write(a.out, wav, sr)
    print(f"assembled {len(wav) / sr:.2f}s from {len(jobs)} chunks -> {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
