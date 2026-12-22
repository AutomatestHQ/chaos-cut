#!/usr/bin/env python3
"""Mix placed dub lines over a synthetic room-tone bed, then light mastering. Never loops a snippet of real audio as room tone.
Bed: non-repeating band-limited pink noise (80 Hz - 7.5 kHz, fixed seed) at -58 dBFS RMS under the whole track, so pauses are never digital
silence and nothing repeats. Each line gets a 6 ms fade-in and 15 ms fade-out. Then highpass 60 Hz, DeepFilterNet3 (dfn_denoise.py), and only then the house linear master (skills/loudness-mastering/scripts/master_linear.sh: house loudness, limiter -2.0, house true-peak ceiling).
REVAMP (marked for Course Producer/Orchestrator, owner approval 2026-12-11): replaced the single-pass loudnorm I=-16 with master_linear.sh.
Usage: mix_bed.py placement.json out.wav [clip_s] [sr=24000]   (placement.json from place_lines.py; lines at another sample rate are resampled to sr)"""
import json, os, subprocess, sys, numpy as np, soundfile as sf
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '../../../shared/scripts')); import house_standards
P = json.load(open(sys.argv[1]))['table']; OUT = sys.argv[2]
CLIP = float(sys.argv[3]) if len(sys.argv) > 3 else max(r['place_end'] for r in P) + 0.5; SR = int(sys.argv[4]) if len(sys.argv) > 4 else 24000
rng = np.random.default_rng(20261206); n = int(CLIP * SR)
sp = np.fft.rfft(rng.standard_normal(n)); fq = np.fft.rfftfreq(n, 1 / SR); fq[0] = 1
sp *= 1 / np.sqrt(fq); sp[fq < 80] = 0; sp[fq > 7500] *= np.exp(-(fq[fq > 7500] - 7500) / 1500)
bed = np.fft.irfft(sp, n).astype(np.float32); bed *= 10 ** ((-58.0 - 20 * np.log10(np.sqrt((bed ** 2).mean()) + 1e-9)) / 20); m = bed.copy()
for r in P:
    w, sr = sf.read(r['wav'], dtype='float32')
    if sr != SR:   # resample to the mix rate (e.g. 48 kHz lines into the 24 kHz dub mix) instead of failing
        from math import gcd
        from scipy.signal import resample_poly
        if w.ndim > 1: w = w.mean(1)
        g = gcd(int(sr), SR); w = resample_poly(w, SR // g, int(sr) // g).astype(np.float32)
    if w.ndim > 1: w = w.mean(1)
    a = int(round(r['place_start'] * SR)); fi, fo = int(0.006 * SR), int(0.015 * SR)
    if len(w) > fi + fo: w[:fi] *= np.linspace(0, 1, fi); w[-fo:] *= np.linspace(1, 0, fo)
    m[a:a + len(w)] += w[:max(0, n - a)]
# Order (Course Producer O6): mix -> highpass -> DeepFilterNet3 -> master LAST, so the denoiser never undoes the loudness. Scratch files live in a
# temp dir removed in `finally`; nothing is left next to OUT (no OUT.master.txt). MIX_BED_DFN=0 skips DFN3 explicitly (tests, no torch).
import tempfile, shutil
HERE = os.path.dirname(os.path.abspath(__file__)); work = tempfile.mkdtemp(prefix="mix_bed_")
try:
    tmp, pre, dfn = (os.path.join(work, n) for n in ("raw.wav", "pre.wav", "dfn.wav")); sf.write(tmp, m, SR)
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', tmp, '-af', f'highpass=f=60,apad=whole_dur={CLIP},atrim=end={CLIP}',
                    '-ar', str(int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))), '-ac', '1', pre], check=True, timeout=900)
    src = pre
    if os.environ.get("MIX_BED_DFN", "1") != "0":
        subprocess.run([sys.executable, os.path.join(HERE, '..', '..', 'voice-cleanup-loudness', 'scripts', 'dfn_denoise.py'), pre, dfn], check=True, timeout=900)
        src = dfn
    MASTER = os.path.join(HERE, '..', '..', 'loudness-mastering', 'scripts', 'master_linear.sh')
    subprocess.run(['bash', MASTER, src, OUT, os.path.join(work, 'master.txt')], check=True, stdout=subprocess.DEVNULL, timeout=900)
finally:
    shutil.rmtree(work, ignore_errors=True)
print('wrote', OUT, CLIP, 's')
