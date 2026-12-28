#!/usr/bin/env python
# SPDX-License-Identifier: Apache-2.0
"""Step 1 of the approved English chain for a long script: Chatterbox Nano renders many chunks, one take per (chunk, seed).

Same pins, defaults, seeding and trim as shared/scripts/english_dub_chain/nano_render.py, but the model is loaded ONCE.
Run it with the Nano venv python ($ENDUB_ROOT/venv-nano/bin/python), on the GPU inside workstation_gpu_job.sh (see README.md).

usage: render_chunks.py --jobs jobs.json --set full --outdir takes --ref REF.wav [--seeds 9999] [--only F03,F05]
                        [--device auto|cpu|cuda] [--threads 4] [--lexicon pronunciation-lexicon.tsv] [--respell-on-slip F10,F12]
Output: OUTDIR/<chunk>_s<seed>.wav (24 kHz mono, trimmed), OUTDIR/render_log.jsonl (one JSON line per take). Resumable: an existing take is skipped.
Respelling (lexicon apply=always everywhere; apply=on_slip only for chunks named in --respell-on-slip; a per-chunk "tts_text" in jobs.json
overrides both) changes the TTS INPUT only. ASR, captions and the delivered script keep the original words.
The Perth watermark stays on. The reference must be the owner's real English voice (never synthetic audio or another person).
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import narr_common as nc  # noqa: E402

ROOT = Path(os.environ.get("ENDUB_ROOT") or "~/ai/voice/english-dub-chain").expanduser()
os.environ.setdefault("HF_HOME", str(ROOT / "models" / "hf"))
os.environ["HF_HUB_OFFLINE"] = "1"   # never reach the network: the pinned weights must already be in the local cache
PIN = "71ccd1d0081b430592cea481f4307e764e07bc64"   # ResembleAI/chatterbox-nano revision (MIT); never "latest"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--jobs", required=True)
    ap.add_argument("--set", dest="set_name", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--ref", required=True, help="reference clip: the owner's real English recording (24 kHz wav)")
    ap.add_argument("--seeds", default="9999", help="comma list; one take per chunk per seed (approved set: 1234,2024,3141,4096,7777,9999)")
    ap.add_argument("--only", default="", help="comma list of chunk ids")
    ap.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"])
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--lexicon", default=str(nc.DEFAULT_LEXICON))
    ap.add_argument("--respell-on-slip", default="", help="comma list of chunk ids that get the lexicon's apply=on_slip respellings")
    ap.add_argument("--dry-run", action="store_true", help="validate arguments and print the plan; load no model")
    a = ap.parse_args()

    jobs = json.loads(Path(a.jobs).read_text(encoding="utf-8"))[a.set_name]
    only = {x for x in a.only.split(",") if x}
    slip = {x for x in a.respell_on_slip.split(",") if x}
    seeds = [int(x) for x in a.seeds.split(",") if x]
    lex = nc.load_lexicon(a.lexicon)
    todo = [j for j in jobs if not only or j["id"] in only]
    if not todo or not seeds:
        raise SystemExit("nothing to render (check --only and --seeds)")
    if not Path(a.ref).is_file():
        raise SystemExit(f"reference clip missing: {a.ref}")

    def tts_text(j: dict) -> str:
        if j.get("tts_text"):
            return j["tts_text"]
        return nc.apply_lexicon(j["text"], lex, {"always", "on_slip"} if j["id"] in slip else {"always"})

    plan = [{"id": j["id"], "seeds": seeds, "respelled": tts_text(j) != j["text"]} for j in todo]
    if a.dry_run:
        print(json.dumps({"dry_run": True, "root": str(ROOT), "ref": a.ref, "device": a.device, "chunks": plan}, indent=1))
        return 0

    sys.path.insert(0, str(HERE.parent))
    import voice_weights_firewall  # noqa: E402

    voice_weights_firewall.validate_model_weights("ResembleAI/chatterbox-nano", pinned_revision=PIN)

    import numpy as np
    import soundfile as sf
    import torch
    device = a.device if a.device != "auto" else ("cuda" if torch.cuda.is_available() else "cpu")
    torch.set_num_threads(a.threads)
    from huggingface_hub import snapshot_download
    path = snapshot_download("ResembleAI/chatterbox-nano", revision=PIN, allow_patterns=["*.safetensors", "*.json", "*.txt", "*.pt", "*.model"], local_files_only=True)
    assert path.rstrip("/").endswith(PIN), path
    src = ROOT / "src" / "chatterbox" / "src"
    if src.is_dir():
        sys.path.insert(0, str(src))
    from chatterbox.tts_turbo import ChatterboxTurboTTS

    def trim(w, sr, pad=0.02):   # identical to the approved bon_render trim
        fr = int(sr * 0.01)
        n = len(w) // fr
        db = 20 * np.log10(np.sqrt((w[:n * fr].reshape(n, fr) ** 2).mean(1) + 1e-12) + 1e-12)
        idx = np.where(db > db.max() - 38)[0]
        return w[max(0, idx[0] * fr - int(pad * sr)):min(len(w), (idx[-1] + 1) * fr + int(pad * sr))]

    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    m = ChatterboxTurboTTS.from_local(path, device, nano=True)
    _nl = m.norm_loudness   # numpy 2 promotes float32*float64 to float64; cast back (same maths)
    m.norm_loudness = lambda wav, sr_, target_lufs=-27: np.asarray(_nl(wav, sr_, target_lufs), dtype=np.float32)
    m.prepare_conditionals(a.ref)
    sr = m.sr
    assert sr == 24000
    for j in todo:
        for seed in seeds:
            wav_path = out / f"{j['id']}_s{seed}.wav"
            if wav_path.exists():
                print("skip", wav_path, flush=True)
                continue
            t0 = time.time()
            text = tts_text(j)
            torch.manual_seed(seed)      # seeded immediately before every generate call
            np.random.seed(seed)
            if device == "cuda":
                torch.cuda.manual_seed_all(seed)
            w = trim(m.generate(text).squeeze(0).cpu().numpy().astype(np.float32), sr)
            sf.write(wav_path, w, sr)
            rec = {"id": j["id"], "seed": seed, "dur_s": round(len(w) / sr, 3), "gen_s": round(time.time() - t0, 1), "device": device,
                   "respelled": text != j["text"], "weights_rev": PIN, "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
            with open(out / "render_log.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
            print(f"CHUNK {j['id']} seed {seed} dur {rec['dur_s']}s gen {rec['gen_s']}s :: {text[:70]}", flush=True)
    peak = round(torch.cuda.max_memory_allocated() / 2**20) if device == "cuda" else 0
    print(f"RENDER_DONE device={device} peak_vram_alloc_mib={peak}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
