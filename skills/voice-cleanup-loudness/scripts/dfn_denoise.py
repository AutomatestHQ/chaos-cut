#!/usr/bin/env python3
"""Gentle DeepFilterNet3 denoise of a 48 kHz mono wav (CPU). MIT / Apache-2.0.
Usage: dfn_denoise.py in.wav out.wav [atten_lim_db=house denoise.deepfilternet_atten_lim_db] [--model-base-dir DIR]
Model: --model-base-dir DIR (or env DFN_MODEL_BASE_DIR) is a pinned local DeepFilterNet3 folder passed to init_df as model_base_dir,
so nothing is downloaded into ~/.cache/DeepFilterNet. Without it, init_df keeps its default (download/cache) behaviour.
The approved English dub chain keeps its model at $ENDUB_ROOT/models/DeepFilterNet3 (shared/scripts/english_dub_chain/).
atten_lim_db caps how much noise is removed (the house Shorts/presenter limit leaves a faint bed; 100 = unlimited and can sound dead).
Environment (separate venv): python 3.12, torch==2.2.2+cpu, torchaudio==2.2.2+cpu, numpy<2, deepfilternet==0.5.6, deepfilterlib==0.5.6, loguru, appdirs, soundfile.
Re-level to the house loudness afterwards with the loudness-mastering scripts; keep true peak at or below the house true-peak ceiling."""
import argparse
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'shared/scripts'))
import house_standards  # noqa: E402
import numpy as np
import soundfile as sf
import torch
from df.enhance import enhance, init_df

def parse_args(argv):
    ap = argparse.ArgumentParser(description="Gentle DeepFilterNet3 denoise of a 48 kHz mono wav (CPU).")
    ap.add_argument("src"); ap.add_argument("dst")
    ap.add_argument("atten", nargs="?", type=float, default=None, help="attenuation limit in dB (default: house denoise.deepfilternet_atten_lim_db)")
    ap.add_argument("--model-base-dir", default=os.environ.get("DFN_MODEL_BASE_DIR") or None,
                    help="pinned local DeepFilterNet3 model folder (default: env DFN_MODEL_BASE_DIR; unset = init_df default)")
    return ap.parse_args(argv)


def model_kwargs(model_base_dir):
    if not model_base_dir:
        return {}
    d = Path(model_base_dir).expanduser()
    if not d.is_dir():
        raise SystemExit(f"pinned DeepFilterNet3 model dir missing: {d}")
    return {"model_base_dir": str(d)}


def main(argv=None):
    a = parse_args(sys.argv[1:] if argv is None else argv)
    src, dst = a.src, a.dst
    atten = a.atten if a.atten is not None else float(house_standards.get('denoise.deepfilternet_atten_lim_db'))
    kw = model_kwargs(a.model_base_dir)
    torch.set_num_threads(4)
    model, df_state, _ = init_df(log_level="ERROR", **kw)
    wav, sr = sf.read(src, dtype="float32")
    if wav.ndim > 1:
        wav = wav.mean(axis=1)
    if sr != int(house_standards.get("qa_thresholds.audio_sample_rate_hz")):
        raise SystemExit("input must be 48 kHz; resample first (ffmpeg -ar <house sample rate> -ac 1)")
    out = enhance(model, df_state, torch.from_numpy(wav)[None], atten_lim_db=None if atten >= 100 else atten)[0].numpy().astype(np.float32)
    out = np.pad(out[: len(wav)], (0, max(0, len(wav) - len(out))))
    sf.write(dst, out, int(house_standards.get("qa_thresholds.audio_sample_rate_hz")))
    print("wrote", dst, "atten_lim_db", atten, "model_base_dir", kw.get("model_base_dir", "init_df default"))


if __name__ == "__main__":
    main()
