#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Step A4/V5: propose the speech-trim EDL from word timestamps + audio energy.
Usage: propose_edl.py --words data/words.source.json --audio audio/voice_clean.wav --profile shorts|longform|course|podcast
                      [--fps 30] [--deviations data/deviations.json] --out data/edl.json
--fps (video sources) snaps every cut to a frame boundary inside the pause, so picture and sound cut at the same
instant. Without --fps (audio-only) cuts snap to the energy trough, then the nearest zero crossing."""
import argparse, json, sys
from pathlib import Path
import soundfile as sf
sys.path.insert(0, str(Path(__file__).resolve().parent))
import trimlib as T

ap = argparse.ArgumentParser()
ap.add_argument("--words", required=True); ap.add_argument("--audio", required=True); ap.add_argument("--out", required=True)
ap.add_argument("--profile", default="shorts", choices=["shorts", "longform", "course", "podcast"])
ap.add_argument("--fps", type=float); ap.add_argument("--deviations")
a = ap.parse_args()
x, sr = sf.read(a.audio, always_2d=False)
devs = json.loads(Path(a.deviations).read_text(encoding="utf-8")).get("deviations", []) if a.deviations else None
edl = T.propose(T.load_words(a.words), T.to_mono(x), sr, a.profile, a.fps, devs)
edl["source"] = {"audio": a.audio, "words": a.words}
Path(a.out).write_text(json.dumps(edl, ensure_ascii=False, indent=1), encoding="utf-8")
cuts = [d for d in edl["decisions"] if T.active(d)]
by = {}
for d in cuts:
    for r in d["reasons"]:
        by[r] = by.get(r, 0) + 1
kept = sum(s["outDur"] for s in edl["segments"])
print(f"{len(cuts)} cuts {by}; {sum(1 for d in edl['decisions'] if d['status']=='suggested')} suggested; "
      f"{sum(1 for d in edl['decisions'] if d['kind']=='keep')} intentional pauses kept; {edl['duration_s']:.2f}s -> {kept:.2f}s")
