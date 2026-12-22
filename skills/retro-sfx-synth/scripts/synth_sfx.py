#!/usr/bin/env python3
"""Tiny 8-bit SFX kit (own work, no samples). Usage: synth_sfx.py OUTDIR [--only blip,whoosh,chime,shatter,click,fanfare,stinger] [--dry-run]
blip: dialogue tick | whoosh: filtered-noise sweep for cuts | chime: two-tone notification | shatter: noise burst + falling square | click: mute/toggle tick
fanfare: rising arpeggio (achievement) | stinger: minor-major chord hit for the end card. 48 kHz mono 16-bit, peak ~0.8. Needs numpy + soundfile."""
import argparse, os
import numpy as np, soundfile as sf
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../shared/scripts")); import house_standards  # house numbers, no literals
SR = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
ap = argparse.ArgumentParser(); ap.add_argument("outdir"); ap.add_argument("--only", default=""); ap.add_argument("--dry-run", action="store_true"); a = ap.parse_args()
def t(d): return np.arange(int(d * SR)) / SR
def sq(f, tt, duty=0.5): return np.where((tt * f) % 1.0 < duty, 1.0, -1.0)
def midi(m): return 440 * 2 ** ((m - 69) / 12)
def fade(x, a_=0.003, r=0.05): n = len(x); x = x.copy(); x[:int(a_ * SR)] *= np.linspace(0, 1, int(a_ * SR)); x[-int(r * SR):] *= np.linspace(1, 0, int(r * SR)); return x
rng = np.random.default_rng(1)
def blip(): tt = t(0.07); return fade(0.6 * sq(880, tt, 0.25), r=0.03)
def whoosh(): tt = t(0.35); n = rng.uniform(-1, 1, len(tt)); k = np.exp(-((tt - 0.17) ** 2) / 0.01); return fade(0.7 * n * k)
def chime(): return fade(np.concatenate([0.5 * sq(midi(79), t(0.09)), 0.5 * sq(midi(86), t(0.22))]), r=0.15)
def shatter(): tt = t(0.4); return fade(0.6 * rng.uniform(-1, 1, len(tt)) * np.exp(-tt * 9) + 0.3 * sq(600 * np.exp(-tt * 6) + 80, tt) * np.exp(-tt * 7), r=0.1)
def click(): tt = t(0.05); return fade(0.7 * sq(200, tt) * np.exp(-tt * 60), r=0.02)
def fanfare(): return fade(np.concatenate([0.5 * sq(midi(m), t(0.1), 0.25) for m in (72, 76, 79, 84)] + [0.5 * sq(midi(84), t(0.3), 0.25)]), r=0.2)
def stinger(): tt = t(0.9); x = sum(sq(midi(m), tt, 0.25) for m in (50, 57, 62, 66)) / 4; return fade(0.8 * x * np.exp(-tt * 2.5), r=0.3)
K = dict(blip=blip, whoosh=whoosh, chime=chime, shatter=shatter, click=click, fanfare=fanfare, stinger=stinger)
for name in (a.only.split(",") if a.only else K):
    x = K[name](); x = 0.8 * x / np.abs(x).max()
    print(name, f"{len(x)/SR:.2f}s")
    if not a.dry_run: os.makedirs(a.outdir, exist_ok=True); sf.write(os.path.join(a.outdir, f"sfx_{name}.wav"), x.astype(np.float32), SR, subtype="PCM_16")
