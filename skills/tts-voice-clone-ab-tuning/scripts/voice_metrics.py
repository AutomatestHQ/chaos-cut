#!/usr/bin/env python3
"""Screening metrics for a rendered voice (they screen candidates; the owner's ear decides).
Prints per file: duration, F0 median (Hz), F0 std and p5-p95 range (semitones), energy variance (dB^2 over speech frames),
longest internal silence (s), clipped samples, and, if SpeechBrain is installed, ECAPA cosine vs the reference clips.
F0 is a simple autocorrelation tracker (numpy only): good for comparing renders, not for phonetics.
Usage: voice_metrics.py [--ref real1.wav,real2.wav] a.wav [b.wav ...]"""
import sys, json, numpy as np, soundfile as sf
args = sys.argv[1:]; refs = []
if args and args[0] == '--ref': refs = args[1].split(','); args = args[2:]
def load(p, sr=16000):
    w, s = sf.read(p, dtype='float32')
    if w.ndim > 1: w = w.mean(1)
    if s != sr: w = np.interp(np.arange(int(len(w) * sr / s)) * s / sr, np.arange(len(w)), w).astype(np.float32)
    return w, sr
def f0_track(w, sr, fmin=70, fmax=400, hop=0.01, win=0.04):
    n, h = int(win * sr), int(hop * sr); out = []
    for i in range(0, len(w) - n, h):
        x = w[i:i + n] - w[i:i + n].mean()
        if np.sqrt((x ** 2).mean()) < 0.01: out.append(np.nan); continue
        ac = np.correlate(x, x, 'full')[n - 1:]; lo, hi = int(sr / fmax), int(sr / fmin)
        k = lo + int(np.argmax(ac[lo:hi])); out.append(sr / k if ac[k] > 0.45 * ac[0] else np.nan)
    return np.array(out)
def metrics(p):
    w, sr = load(p); f0 = f0_track(w, sr); v = f0[~np.isnan(f0)]
    st = 12 * np.log2(v / np.median(v)) if len(v) else np.array([0.0])
    fr = int(0.02 * sr); e = np.array([10 * np.log10((w[i:i + fr] ** 2).mean() + 1e-10) for i in range(0, len(w) - fr, fr)])
    sp = e > e.max() - 40; raw, _ = sf.read(p, dtype='float32')
    first, last = int(np.argmax(sp)), len(sp) - int(np.argmax(sp[::-1]))   # ignore leading/trailing silence
    runs, c = [0], 0
    for s_ in ~sp[first:last]:
        c = c + 1 if s_ else 0; runs.append(c)
    inner = runs
    return {'file': p, 'dur_s': round(len(w) / sr, 3), 'f0_median_hz': round(float(np.median(v)), 1) if len(v) else None,
            'f0_std_st': round(float(st.std()), 2), 'f0_range_p5_p95_st': round(float(np.percentile(st, 95) - np.percentile(st, 5)), 2),
            'energy_var_db2': round(float(e[sp].var()), 1), 'longest_internal_silence_s': round(max(inner) * 0.02, 2),
            'clipped_samples': int((np.abs(raw) >= 0.999).sum())}
ecapa = None
if refs:
    try:
        import torch
        from speechbrain.inference.speaker import EncoderClassifier
        enc = EncoderClassifier.from_hparams('speechbrain/spkrec-ecapa-voxceleb', run_opts={'device': 'cpu'})
        emb = lambda p: torch.nn.functional.normalize(enc.encode_batch(torch.from_numpy(load(p)[0])[None]).squeeze(), dim=0)
        R = [emb(r) for r in refs]; ecapa = lambda p: float(np.mean([float((emb(p) * r).sum()) for r in R]))
    except Exception as ex:
        print('ECAPA skipped:', ex, file=sys.stderr)
for p in args:
    m = metrics(p)
    if ecapa: m['ecapa_vs_refs'] = round(ecapa(p), 3)
    print(json.dumps(m))
