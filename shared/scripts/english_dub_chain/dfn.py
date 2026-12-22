#!/usr/bin/env python
"""Step 3: DeepFilterNet3 (deepfilternet 0.5.6) on the FINAL MIX (48 kHz mono), attenuation limit = house denoise.deepfilternet_atten_lim_db (approved).
Usage: dfn.py IN48k.wav OUT48k.wav [atten_lim_db=house denoise.deepfilternet_atten_lim_db]. Model files are read from models/DeepFilterNet3 (sha256 of model_120.ckpt.best = 23b92884...)."""
import sys, os, numpy as np, soundfile as sf, torch
from df.enhance import init_df, enhance
ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
import endub_house  # house denoise limit (shared/house-standards.json)
INSTALL = os.environ.get("ENDUB_ROOT") or ROOT
MODEL_DIR = os.environ.get("ENDUB_DFN_MODEL") or os.path.join(INSTALL, "models", "DeepFilterNet3")
inp, out = sys.argv[1], sys.argv[2]
SR = int(endub_house.get("qa_thresholds.audio_sample_rate_hz"))
atten = float(sys.argv[3]) if len(sys.argv) > 3 else float(endub_house.get("denoise.deepfilternet_atten_lim_db"))
torch.set_num_threads(4)
if not os.path.isdir(MODEL_DIR):
    sys.exit(f"pinned DeepFilterNet3 model dir missing: {MODEL_DIR} (set ENDUB_DFN_MODEL); not downloading")
m, s, _ = init_df(model_base_dir=MODEL_DIR, log_level="ERROR", log_file=None)
w, sr = sf.read(inp, dtype="float32"); assert sr == SR
y = enhance(m, s, torch.from_numpy(w)[None], atten_lim_db=atten if atten < 100 else None)[0].numpy().astype(np.float32)
y = y[:len(w)]; y = np.pad(y, (0, len(w) - len(y))); sf.write(out, y, SR)
print(f"DFN3 done atten_lim_db={atten} samples={len(y)}")
