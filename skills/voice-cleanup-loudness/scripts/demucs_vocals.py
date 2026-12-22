#!/usr/bin/env python3
"""Demucs htdemucs vocal isolation (CPU), soundfile I/O, no torchaudio.
Usage: demucs_vocals.py IN.wav OUT.wav [--model htdemucs] [--shifts 1] [--overlap 0.25] [--device cpu]
Needs: torch, demucs, julius, soundfile, numpy (if they are vendored in <project>/tools-py, export PYTHONPATH accordingly).
Mono input is duplicated to stereo. Output keeps the input sample rate, PCM_24."""
import argparse, os, sys
import numpy as np, soundfile as sf, torch, julius
from demucs.pretrained import get_model
from demucs.apply import apply_model

ap = argparse.ArgumentParser()
ap.add_argument("src"); ap.add_argument("dst")
ap.add_argument("--model", default="htdemucs"); ap.add_argument("--shifts", type=int, default=1)
ap.add_argument("--overlap", type=float, default=0.25); ap.add_argument("--device", default="cpu")
a = ap.parse_args()
torch.set_num_threads(max(1, (os.cpu_count() or 2) - 1))   # leave one core free on a shared box
m = get_model(a.model); m.eval()
x, sr = sf.read(a.src, always_2d=True); x = x.T.astype(np.float32)
if x.shape[0] == 1: x = np.repeat(x, 2, 0)
wav = torch.from_numpy(x)
if sr != m.samplerate: wav = julius.resample_frac(wav, sr, m.samplerate)
ref = wav.mean(0); wav_n = (wav - ref.mean()) / ref.std()          # demucs expects normalised input
with torch.no_grad():
    out = apply_model(m, wav_n[None], device=a.device, shifts=a.shifts, split=True, overlap=a.overlap, progress=False)[0]
voc = out[m.sources.index("vocals")] * ref.std() + ref.mean()
if sr != m.samplerate: voc = julius.resample_frac(voc, m.samplerate, sr)
sf.write(a.dst, voc.T.numpy(), sr, subtype="PCM_24")
print("wrote", a.dst, m.sources)
