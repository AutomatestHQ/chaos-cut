#!/usr/bin/env python3
"""Self-synthesised SFX + pad bed for a shot (numpy only, no third-party audio): writes a 48 kHz stereo WAV.
Usage: sfx.py --spec sfx.json --dur SEC --out sfx.wav
spec: {"events":[{"t":1.5,"kind":"impact|riser|tick|arpeggio|whoosh","gain_db":-12, "len":1.2}], "pad":{"t0":1.52,"t1":10,"gain_db":-36,"hz":[110,164.8,220]}}
"""
import argparse, json, wave
import numpy as np
ap = argparse.ArgumentParser(); ap.add_argument('--spec', required=True); ap.add_argument('--dur', type=float, required=True); ap.add_argument('--out', required=True)
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'scripts'))
import house_standards  # noqa: E402
a = ap.parse_args(); SR = int(house_standards.get('qa_thresholds.audio_sample_rate_hz')); N = int(a.dur * SR); out = np.zeros((N, 2)); rng = np.random.default_rng(7)
spec = json.load(open(a.spec))
db = lambda g: 10 ** (g / 20)
def place(sig, t, g):
    i = int(t * SR); j = min(N, i + len(sig))
    if i < N and j > max(i, 0): out[max(i, 0):j] += sig[max(0, -i):j - i] * db(g)
def lp(x, a_):
    y = np.zeros_like(x); v = 0.0; aa = np.broadcast_to(np.asarray(a_, float), x.shape)
    for k in range(len(x)): v += aa[k] * (x[k] - v); y[k] = v
    return y
for e in spec['events']:
    L = e.get('len', 1.0); n = int(L * SR); t = np.arange(n) / SR
    if e['kind'] == 'impact':
        body = np.sin(2 * np.pi * (48 + 60 * np.exp(-t * 18)) * t) * np.exp(-t * 4.5)
        click = rng.standard_normal(n) * np.exp(-t * 60) * 0.5
        s = body + lp(click, 0.25)
    elif e['kind'] == 'riser':
        f = 200 * (8 ** (t / L)); ph = 2 * np.pi * np.cumsum(f) / SR
        s = (0.5 * np.sin(ph) + 0.5 * lp(rng.standard_normal(n), 0.05 + 0.3 * t / L)) * (t / L) ** 2
        s[-int(0.01 * SR):] *= np.linspace(1, 0, int(0.01 * SR))
    elif e['kind'] == 'tick':
        s = np.sin(2 * np.pi * 1800 * t) * np.exp(-t * 90) + 0.4 * np.sin(2 * np.pi * 2700 * t) * np.exp(-t * 120)
    elif e['kind'] == 'arpeggio':
        # one rising arpeggio for a list (notes every step seconds); separate hits only on the payoff word
        notes = e.get('notes', [523.25, 659.25, 783.99, 1046.5, 1318.5, 1567.98]); step = e.get('step', 0.12)
        s = np.zeros(n)
        for k, hz in enumerate(notes):
            i0 = int(k * step * SR)
            if i0 >= n: break
            tt = np.arange(n - i0) / SR
            s[i0:] += (np.sin(2 * np.pi * hz * tt) + 0.3 * np.sin(4 * np.pi * hz * tt)) * np.exp(-tt * 14)
    elif e['kind'] == 'whoosh':
        s = lp(rng.standard_normal(n), 0.12) * np.sin(np.pi * t / L) ** 2
    s = s / (np.abs(s).max() + 1e-9)
    st = np.stack([s, s], 1); place(st, e['t'], e.get('gain_db', -12))
p = spec.get('pad')
if p:
    i0, i1 = int(p['t0'] * SR), min(N, int(p['t1'] * SR)); t = np.arange(i1 - i0) / SR
    sig = sum(np.sin(2 * np.pi * hz * t + k) for k, hz in enumerate(p['hz'])) / len(p['hz'])
    env = np.minimum(1, t / 0.8) * np.minimum(1, (t[-1] - t) / 0.5 + 1e-9)
    out[i0:i1] += np.stack([sig * env, np.roll(sig, 240) * env], 1) * db(p['gain_db'])
pk = np.abs(out).max()
if pk > 0.89: out *= 0.89 / pk
w = wave.open(a.out, 'wb'); w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR)
w.writeframes((np.clip(out, -1, 1) * 32767).astype(np.int16).tobytes()); w.close()
print('sfx', a.out, 'peak', round(float(np.abs(out).max()), 3))
