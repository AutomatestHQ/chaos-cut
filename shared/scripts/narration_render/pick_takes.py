#!/usr/bin/env python
# SPDX-License-Identifier: Apache-2.0
"""Pick the best take per chunk from the ASR results (best-of-N, skills/tts-best-of-n-take-selection) and flag chunks that need another seed.

usage: pick_takes.py --jobs jobs.json --set full --takes takes --asr-dir asr --out picks.json
                     [--max-error-ratio 0.06] [--max-errors 2] [--seed-order 9999,1234,2024,3141,4096,7777]
Hard filters first (no clipping, no internal silence of 1.0 s or more), then fewest ASR errors, then the earlier seed in --seed-order.
Writes picks.json ({chunk: take path}) and picks.report.json (every candidate, the flagged chunks, the seeds still unused).
Exit 0 = every chunk has an acceptable take. Exit 4 = some chunks are flagged: render another seed for them (the report names the unused
seeds), re-check, run this again. A line that fails all six seeds is rewritten shorter, never sped up (atempo stays 1.0).
This only screens takes of the SAME voice. ECAPA or WER never choose a voice or model: the owner's ear does.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import narr_common as nc  # noqa: E402


def hard_filter(path: Path) -> str | None:
    import numpy as np
    import soundfile as sf
    w, sr = sf.read(str(path), dtype="float32")
    if w.ndim > 1:
        w = w.mean(1)
    if len(w) == 0 or float(np.max(np.abs(w))) >= 0.999:
        return "empty or clipped"
    fr = int(sr * 0.02)
    n = len(w) // fr
    if n:
        db = 20 * np.log10(np.sqrt((w[:n * fr].reshape(n, fr) ** 2).mean(1)) + 1e-9)
        quiet = db < db.max() - 45
        run = best = 0
        for q in quiet:
            run = run + 1 if q else 0
            best = max(best, run)
        if best * 0.02 >= 1.0:
            return f"internal silence {best * 0.02:.2f}s"
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--jobs", required=True)
    ap.add_argument("--set", dest="set_name", required=True)
    ap.add_argument("--takes", required=True)
    ap.add_argument("--asr-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-error-ratio", type=float, default=0.06)
    ap.add_argument("--max-errors", type=int, default=2)
    ap.add_argument("--seed-order", default=",".join(map(str, nc.SEEDS)))
    a = ap.parse_args()
    jobs = json.loads(Path(a.jobs).read_text(encoding="utf-8"))[a.set_name]
    order = [int(x) for x in a.seed_order.split(",") if x]
    asr: dict[str, dict] = {}
    for f in sorted(Path(a.asr_dir).glob("*.json")):
        asr.update(json.loads(f.read_text(encoding="utf-8")))     # later files (re-renders) win for the same take name
    picks, flagged, report = {}, [], {}
    for j in jobs:
        cands = []
        for name, r in asr.items():
            if r["chunk"] != j["id"] or not (Path(a.takes) / name).is_file():
                continue
            seed = int(Path(name).stem.rsplit("_s", 1)[1])
            bad = hard_filter(Path(a.takes) / name)
            cands.append({"take": name, "seed": seed, "errors": r["errors"], "wer": r["wer"], "rejected": bad, "hyp": r["hyp"]})
        ok = [c for c in cands if not c["rejected"]]
        ok.sort(key=lambda c: (c["errors"], order.index(c["seed"]) if c["seed"] in order else 99))
        best = ok[0] if ok else None
        used = {c["seed"] for c in cands}
        report[j["id"]] = {"candidates": cands, "picked": best["take"] if best else None,
                           "unused_seeds": [s for s in order if s not in used]}
        if best and best["errors"] <= a.max_errors and best["wer"] <= a.max_error_ratio:
            picks[j["id"]] = str((Path(a.takes) / best["take"]).resolve())
        else:
            flagged.append(j["id"])
            if best:
                picks[j["id"]] = str((Path(a.takes) / best["take"]).resolve())   # best so far, kept so assemble.py can preview
    Path(a.out).write_text(json.dumps(picks, indent=1) + "\n", encoding="utf-8")
    Path(a.out).with_suffix(".report.json").write_text(json.dumps({"flagged": flagged, "chunks": report}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    Path(a.out).with_suffix(".flagged.txt").write_text(",".join(flagged), encoding="utf-8")
    print(f"PICKS chunks={len(jobs)} ok={len(jobs) - len(flagged)} flagged={len(flagged)} -> {a.out}")
    for cid in flagged:
        print(f"  FLAGGED {cid}: unused seeds {report[cid]['unused_seeds']}; best so far: {(report[cid]['picked'] or 'none')}")
    return 4 if flagged else 0


if __name__ == "__main__":
    raise SystemExit(main())
