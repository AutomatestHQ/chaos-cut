#!/usr/bin/env python
"""Step 1 of the English dub chain: Chatterbox Nano voice clone (the owner's real reference) -> trimmed 24 kHz mono wav.
Pins: code ab55923c (src/chatterbox), weights ResembleAI/chatterbox-nano @ 71ccd1d0081b430592cea481f4307e764e07bc64.
Defaults kept: temperature 0.8, top_k 1000, top_p 0.95, repetition 1.2, norm_loudness on. No exaggeration/cfg (unsupported on Nano).
Perth watermark stays ON (do not strip)."""
import argparse, os, re, sys, json, time
ROOT = os.path.dirname(os.path.abspath(__file__))
INSTALL = os.environ.get("ENDUB_ROOT") or ROOT   # venvs, models and ref/ live here (default: this folder, the GPU workstation layout)
os.environ.setdefault("HF_HOME", os.path.join(INSTALL, "models", "hf"))
import numpy as np, soundfile as sf, torch
PIN = "71ccd1d0081b430592cea481f4307e764e07bc64"
ap = argparse.ArgumentParser()
ap.add_argument("--text", required=True); ap.add_argument("--ref", required=True); ap.add_argument("--out", required=True)
ap.add_argument("--seed", type=int, default=9999); ap.add_argument("--device", default="cpu", choices=["cpu", "cuda"])
ap.add_argument("--threads", type=int, default=4); ap.add_argument("--max-chars", type=int, default=400)
ap.add_argument("--chunk-gap-s", type=float, default=0.25)
a = ap.parse_args()
torch.set_num_threads(a.threads)
from huggingface_hub import snapshot_download
path = snapshot_download("ResembleAI/chatterbox-nano", revision=PIN, allow_patterns=["*.safetensors", "*.json", "*.txt", "*.pt", "*.model"])
assert path.rstrip("/").endswith(PIN), path
from chatterbox.tts_turbo import ChatterboxTurboTTS

def trim(w, sr, pad=0.02):   # identical to the approved bon_render trim
    fr = int(sr * 0.01); n = len(w) // fr
    db = 20 * np.log10(np.sqrt((w[:n * fr].reshape(n, fr) ** 2).mean(1) + 1e-12) + 1e-12)
    idx = np.where(db > db.max() - 38)[0]
    return w[max(0, idx[0] * fr - int(pad * sr)):min(len(w), (idx[-1] + 1) * fr + int(pad * sr))]

def chunks(text, limit):
    text = " ".join(text.split())
    if len(text) <= limit: return [text]
    out, cur = [], ""
    for s in re.split(r"(?<=[.!?])\s+", text):
        if cur and len(cur) + 1 + len(s) > limit: out.append(cur); cur = s
        else: cur = (cur + " " + s).strip()
    if cur: out.append(cur)
    return out

m = ChatterboxTurboTTS.from_local(path, a.device, nano=True)
_nl = m.norm_loudness   # numpy-2 promotes float32*float64 to float64; cast back (same maths)
m.norm_loudness = lambda wav, sr_, target_lufs=-27: np.asarray(_nl(wav, sr_, target_lufs), dtype=np.float32)
m.prepare_conditionals(a.ref)
sr = m.sr; assert sr == 24000
parts = []; t0 = time.time()
for i, c in enumerate(chunks(a.text, a.max_chars)):
    torch.manual_seed(a.seed); np.random.seed(a.seed)     # seeded immediately before each generate, as in the approved best-of-6
    if a.device == "cuda": torch.cuda.manual_seed_all(a.seed)
    w = trim(m.generate(c).squeeze(0).cpu().numpy().astype(np.float32), sr)
    if parts: parts.append(np.zeros(int(a.chunk_gap_s * sr), np.float32))
    parts.append(w); print(f"chunk {i}: {len(w)/sr:.2f}s :: {c[:80]}", flush=True)
wav = np.concatenate(parts); sf.write(a.out, wav, sr)
rep = {"dur_s": round(len(wav) / sr, 3), "gen_s": round(time.time() - t0, 1), "device": a.device, "seed": a.seed, "weights_rev": PIN,
       "torch": torch.__version__, "peak_vram_alloc_mib": round(torch.cuda.max_memory_allocated() / 2**20) if a.device == "cuda" else 0}
print("NANO_REPORT " + json.dumps(rep))
