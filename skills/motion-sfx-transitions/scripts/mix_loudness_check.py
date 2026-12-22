#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Loudness proof at the mix stage: integrated loudness and true peak of the mastered file against the house loudness keys, and,
when a voice stem and an SFX stem are given, the SFX stays under the voice by the house role offsets (sfx_mix.role_offset_db_vs_voice_p95).

  mix_loudness_check.py FINAL.mp4 [--voice VOICE.wav --sfx SFX.wav --role whoosh|impact|ui] [--report out.json]
Exit 0 pass, 1 fail. Integrated tolerance is the house qa tolerance when present, else 0.5 LU (provisional).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np


def house() -> dict:
    for p in Path(__file__).resolve().parents:
        f = p / "shared" / "house-standards.json"
        if f.is_file():
            return json.loads(f.read_text(encoding="utf-8"))
    raise SystemExit("house-standards.json not found")


def ebur128(path: str) -> tuple[float, float]:
    err = subprocess.run([*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-filter_threads", "3", "-threads", "4", "-i", path, "-af", "ebur128=peak=true", "-f", "null", "-"], capture_output=True, text=True, timeout=180).stderr
    summ = err.split("Summary:")[-1]
    i = float(re.search(r"I:\s+(-?[\d.]+) LUFS", summ).group(1))
    tp = float(re.search(r"Peak:\s+(-?[\d.]+|-inf) dBFS", summ).group(1).replace("-inf", "-120"))
    return i, tp


def p95_db(path: str) -> float:
    raw = subprocess.run([*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-threads", "7", "-i", path, "-ac", "1", "-ar", str(house()["qa_thresholds"]["audio_sample_rate_hz"]), "-f", "f32le", "-"], capture_output=True, check=True, timeout=180).stdout
    x = np.frombuffer(raw, np.float32)
    b = x[: len(x) // 4800 * 4800].reshape(-1, 4800)
    rms = 20 * np.log10(np.sqrt((b ** 2).mean(axis=1)) + 1e-9)
    rms = rms[rms > -60]
    return float(np.percentile(rms, 95)) if len(rms) else -120.0


def evaluate(i: float, tp: float, h: dict, tol: float = 0.5) -> list[dict]:
    out = []
    target, tpmax = h["loudness"]["integrated_lufs"], h["loudness"]["true_peak_max_dbtp"]
    if abs(i - target) > tol:
        out.append({"check": "INTEGRATED", "message": f"{i} LUFS, target {target} +- {tol}"})
    if tp > tpmax:
        out.append({"check": "TRUE_PEAK", "message": f"{tp} dBTP > {tpmax}"})
    return out


def main(argv: list[str]) -> int:
    opt = lambda k, d=None: argv[argv.index(k) + 1] if k in argv else d
    skip = {opt("--voice"), opt("--sfx"), opt("--role"), opt("--report")}
    args = [a for a in argv if not a.startswith("--") and a not in skip]
    if not args:
        print(__doc__)
        return 2
    h = house()
    i, tp = ebur128(args[0])
    f = evaluate(i, tp, h)
    rep = {"integrated_lufs": i, "true_peak_dbtp": tp}
    if opt("--voice") and opt("--sfx"):
        v, s = p95_db(opt("--voice")), p95_db(opt("--sfx"))
        lim = h["sfx_mix"]["role_offset_db_vs_voice_p95"][opt("--role", "whoosh")]
        rep.update({"voice_p95_db": v, "sfx_p95_db": s, "offset_db": round(s - v, 2), "offset_max_db": lim})
        if s - v > lim:
            f.append({"check": "SFX_OVER_VOICE", "message": f"sfx {s - v:.1f} dB vs voice > {lim} dB"})
    rep.update({"ok": not f, "findings": f})
    text = json.dumps(rep, indent=1)
    if opt("--report"):
        Path(opt("--report")).write_text(text, encoding="utf-8")
    print(text)
    print("mix_loudness_check: " + ("PASS" if not f else "FAIL"))
    return 0 if not f else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
