#!/usr/bin/env python3
"""Synthesize an ORIGINAL chiptune BGM loop from oscillators (no samples => no licence issue; log it as own work).
Usage: synth_chiptune.py OUT.wav [--bpm 112] [--bars 12] [--seconds N] [--prog 38,34,31,33] [--seed 0] [--sr HZ] [--mode minor|major] [--dry-run]
  --seconds N : pick bars so the loop covers N seconds (overrides --bars). --prog = MIDI bass roots, one per bar, cycled (default D-minor-ish dark progression).
Layers: triangle bass on 8ths (NES style), 25% pulse arpeggio (--mode minor default, major = bright) on 16ths, from bar 4: noise hats on off-beats + sine-sweep kick on beats, slow pad that follows each bar's root.
Post: tanh soft-clip, peak ~0.9, 10 ms edge fades, 4 ms Haas offset for a stereo feel. Output 16-bit stereo; loudness is set later by the mixer/ducker, not here.
Change mood by --bpm, --prog and --mode (bright, used on a shipped Short: --bpm 132 --prog 48,53,55,48 --mode major). Needs numpy + soundfile."""
import argparse, os
import numpy as np, soundfile as sf
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../shared/scripts")); import house_standards  # house numbers, no literals
ap = argparse.ArgumentParser(); ap.add_argument("out"); ap.add_argument("--bpm", type=float, default=112); ap.add_argument("--bars", type=int, default=12)
ap.add_argument("--seconds", type=float, default=0); ap.add_argument("--prog", default="38,34,31,33"); ap.add_argument("--seed", type=int, default=0)
ap.add_argument("--sr", type=int, default=int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))); ap.add_argument("--dry-run", action="store_true"); ap.add_argument("--mode", default="minor"); a = ap.parse_args()
SR, BEAT = a.sr, 60 / a.bpm
BARS = int(np.ceil(a.seconds / (4 * BEAT))) if a.seconds else a.bars
prog = [int(x) for x in a.prog.split(",")]
def sq(f, t, duty=0.5): return np.where((t * f) % 1.0 < duty, 1.0, -1.0)
def tri(f, t): return 2 * np.abs(2 * ((t * f) % 1.0) - 1) - 1
def env(n, att=0.005, rel=0.08):
    e = np.ones(n); na, nr = int(att * SR), int(rel * SR); e[:na] = np.linspace(0, 1, na); e[-nr:] *= np.linspace(1, 0, nr); return e
def midi(m): return 440 * 2 ** ((m - 69) / 12)
total = int(BARS * 4 * BEAT * SR); mix = np.zeros(total)
for bar in range(BARS):
    root = prog[bar % len(prog)]
    for step in range(8):
        st = int((bar * 4 + step * 0.5) * BEAT * SR); n = int(0.5 * BEAT * SR * 0.9); t = np.arange(n) / SR
        mix[st:st + n] += 0.45 * tri(midi(root + (12 if step % 4 == 3 else 0)), t) * env(n)
    arp = [root + 24, root + (28 if a.mode == "major" else 27), root + 31, root + 36]
    for step in range(16):
        st = int((bar * 4 + step * 0.25) * BEAT * SR); n = int(0.25 * BEAT * SR * 0.7); t = np.arange(n) / SR
        mix[st:st + n] += 0.12 * sq(midi(arp[step % 4]), t, 0.25) * env(n, rel=0.03)
    if bar >= 4:
        rng = np.random.default_rng(a.seed + bar)
        for b in range(4):
            st = int((bar * 4 + b + 0.5) * BEAT * SR); n = int(0.04 * SR)
            mix[st:st + n] += 0.10 * rng.uniform(-1, 1, n) * np.linspace(1, 0, n)
            st = int((bar * 4 + b) * BEAT * SR); n = int(0.09 * SR); t = np.arange(n) / SR
            mix[st:st + n] += 0.5 * np.sin(2 * np.pi * np.cumsum(120 * np.exp(-t * 30) + 45) / SR) * np.linspace(1, 0, n)
t = np.arange(total) / SR
barlen = 4 * BEAT
padroot = np.array([prog[int(x // barlen) % len(prog)] for x in t[::480]]).repeat(480)[:total]
mix += 0.05 * np.where((np.cumsum(midi(padroot + 12)) / SR) % 1.0 < 0.5, 1.0, -1.0) * (0.5 + 0.5 * np.sin(2 * np.pi * 0.1 * t))
mix = np.tanh(mix * 1.2); mix /= np.max(np.abs(mix)) * 1.12
fd = int(0.01 * SR); mix[:fd] *= np.linspace(0, 1, fd); mix[-fd:] *= np.linspace(1, 0, fd)
st = np.stack([mix, np.roll(mix, int(0.004 * SR)) * 0.95], axis=1)
print(f"bars={BARS} bpm={a.bpm} seconds={total/SR:.2f} peak={np.abs(st).max():.2f}")
if not a.dry_run: sf.write(a.out, st.astype(np.float32), SR, subtype="PCM_16"); print("wrote", a.out)
