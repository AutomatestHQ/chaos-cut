#!/usr/bin/env python3
"""reverbtail.py FILE.wav [...]: median level 20-90 ms after speech offsets vs the offset (dB, lower = drier). Supports mono/stereo 16/24/float WAVs."""
import sys
import numpy as np
import scipy.signal as s


def load_mono(p):
    try:
        import soundfile as sf
        x, sr = sf.read(p, dtype="float32")
    except Exception:
        import scipy.io.wavfile as w
        sr, raw = w.read(p)
        if np.issubdtype(raw.dtype, np.integer):
            info = np.iinfo(raw.dtype)
            x = raw.astype(np.float32) / float(max(abs(info.min), info.max))
        else:
            x = raw.astype(np.float32)
    if x.ndim > 1:
        x = x.mean(axis=1)
    return int(sr), x


for p in sys.argv[1:]:
    sr, x = load_mono(p)
    f, t, Z = s.stft(x, sr, nperseg=1024, noverlap=512)
    E = (np.abs(Z) ** 2)[(f > 300) & (f < 4000)].sum(0)
    L = 10 * np.log10(E + 1e-12)
    hi = np.percentile(L, 60)
    tails = [L[i + 2:i + 9].mean() - L[i - 1] for i in range(1, len(L) - 10) if L[i - 1] > hi and L[i - 1] - L[i + 1] > 6]
    val = round(float(np.median(tails)), 1) if tails else None
    print(p, "offsets", len(tails), "tail_db(20-90ms after offset, lower=drier)", val)
