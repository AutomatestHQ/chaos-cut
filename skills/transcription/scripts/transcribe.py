#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""transcribe.py AUDIO OUT.raw.json [--lang ar] [--prompt TEXT | --prompt-file F] [--device auto|cuda|cpu] [--wait SECONDS] [--dry-run]

House ASR: faster-whisper word timestamps -> words.raw.json (RAW evidence, never edited by hand; normalise with normalize_words.py).
GPU first. --device auto (default) asks gpu_gate.py (the GPU watcher when present, else the built-in check):
  run     -> house GPU profile (asr.gpu: large-v3 int8_float16)
  hold    -> waits up to --wait seconds (re-asking every retry_after_s), then exits 75 with the reason. It does NOT switch to the CPU.
  no_gpu  -> exits 3: this device has no readable NVIDIA GPU. Re-run with --device cpu to choose the slow CPU profile on purpose.
PINNED BY DEFAULT: the model must be the checksum-locked local copy from fetch_asr_models.py (size checked on every run, SHA256 on first use or with
--verify, then cached in a .verified marker next to each file), and the installed faster-whisper / ctranslate2 must equal house asr.pins. Anything else
is refused (exit 2) unless --allow-unpinned is given; that flag is recorded in the output (run.unpinned) so a reviewer sees it. A wrong hash or size is
refused even with the flag. --dry-run prints the plan and exits with the gate's code (0 run, 75 hold, 3 no_gpu).
--device cpu is the explicit CPU choice (asr.cpu_fallback: medium float32). --device cuda asks the gate too; --no-gate skips it (owner use,
recorded in the output). Forbidden combinations (asr.forbidden) are refused everywhere. --dry-run prints the plan and the gate answer only.
Output envelope: see references/output-format.md (canonical words + a `run` block with versions, device, gate answer, audio sha256, decoding)."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "shared/scripts"))
sys.path.insert(0, str(HERE))
import house_standards  # noqa: E402
import gpu_gate  # noqa: E402
import fetch_asr_models as fam  # noqa: E402
from words_schema import SCHEMA_VERSION  # noqa: E402

EXIT_HOLD, EXIT_NO_GPU, EXIT_REFUSED = gpu_gate.EXIT_HOLD, gpu_gate.EXIT_NO_GPU, 2


class Refused(Exception):
    pass


def profile(device: str, model=None, compute_type=None) -> dict:
    """Resolve a concrete profile for device 'cuda' or 'cpu' and refuse what asr.forbidden rules out."""
    asr = house_standards.get("asr")
    base = asr["gpu"] if device == "cuda" else asr["cpu_fallback"]
    out = {"model": model or base["model"], "compute_type": compute_type or base["compute_type"], "device": device}
    if device == "cuda" and out["model"] == "large-v3" and out["compute_type"] in ("float16", "float32"):
        raise Refused("large-v3 float16/float32 on the GPU is not allowed by the house file (asr.forbidden); use int8_float16")
    if device == "cpu" and out["model"].startswith("large"):
        raise Refused("large models on CPU are not allowed by the house file (asr.forbidden); use the medium fallback")
    return out


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def model_location(model: str, model_dir=None, allow_unpinned=False, deep=False, lock=None):
    """(path_or_name, source, verification). The checksum-locked local copy is required: its files are size-checked every run and SHA256-checked on
    first use (or deep=True); a missing copy, or a model that is not in the lock, is refused unless allow_unpinned (then the hub name is returned
    with source "hub-unpinned"). A copy that fails verification is always refused."""
    lock = fam.load_lock() if lock is None else lock
    name = f"whisper-{model}"
    root = fam.models_root(model_dir)
    if name not in lock:
        if allow_unpinned:
            return model, "hub-unpinned", None
        raise Refused(f"model {model!r} is not in skills/transcription/models.lock.json; add it with an A/B record, or pass --allow-unpinned for a trial")
    local = root / lock[name]["dest"]
    if not (local / "model.bin").is_file():
        if allow_unpinned:
            return model, "hub-unpinned", None
        raise Refused(f"no locked copy of {model} under {root}. Run: python3 skills/transcription/scripts/fetch_asr_models.py {name}  (or --allow-unpinned for a trial; recorded in the output)")
    try:
        info = fam.verify_locked(name, lock, root, deep)
    except fam.VerifyError as e:
        raise Refused(f"locked model {model} failed verification: {e}. Re-fetch it with fetch_asr_models.py")
    return str(local), "local-locked", info


def check_engine(engine: dict, pins=None) -> list:
    """Mismatches between the installed engine versions and house asr.pins, as readable strings ([] = match)."""
    pins = pins or house_standards.get("asr.pins")
    out = []
    for key, mod in (("faster_whisper", "faster-whisper"), ("ctranslate2", "ctranslate2")):
        have = engine.get(key)
        if have != pins[key]:
            out.append(f"{mod} {have} != pinned {pins[key]}")
    return out


def preflight(prof: dict, model_dir=None, allow_unpinned=False, deep=False, engine=None, lock=None) -> dict:
    """Everything that must be true before a model is loaded or the gate is waited on: locked+verified model, engine pins. Raises Refused."""
    loc, source, info = model_location(prof["model"], model_dir, allow_unpinned, deep, lock)
    eng = engine_versions() if engine is None else engine
    bad = check_engine(eng)
    unpinned = []
    if source == "hub-unpinned":
        unpinned.append("model: not a verified local copy")
    if bad:
        if not allow_unpinned:
            raise Refused("engine does not match asr.pins: " + "; ".join(bad) + ". Install the pinned versions (requirements-lock.txt) or pass --allow-unpinned for a trial")
        unpinned += [f"engine: {b}" for b in bad]
    return {"location": loc, "source": source, "verification": info, "unpinned": unpinned, "engine": eng}


def plan(device: str, model=None, compute_type=None, no_gate=False, vram_mib=None, gate=None) -> dict:
    """Pure decision step (testable): returns {"action": "run"|"hold"|"no_gpu", "profile": {...}|None, "gate": {...}|None}."""
    if device == "cpu":
        return {"action": "run", "profile": profile("cpu", model, compute_type), "gate": {"decision": "skipped", "reason": "--device cpu chosen explicitly (not a fallback)", "source": "none"}}
    prof = profile("cuda", model, compute_type)
    if no_gate:
        return {"action": "run", "profile": prof, "gate": {"decision": "skipped", "reason": "--no-gate (owner use)", "source": "none"}}
    g = (gate or gpu_gate.decide)(vram_mib)
    return {"action": g["decision"], "profile": prof if g["decision"] == "run" else None, "gate": g, "wanted": prof}


def decode_pcm(path: str):
    import numpy as np
    r = subprocess.run([*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-threads", "7", "-i", path, "-f", "f32le", "-acodec", "pcm_f32le", "-ac", "1", "-ar", "16000", "-"], capture_output=True, check=True, timeout=900)
    return np.frombuffer(r.stdout, dtype=np.float32).copy()


def engine_versions() -> dict:
    out = {}
    for mod in ("faster_whisper", "ctranslate2"):
        try:
            m = __import__(mod)
            out[mod] = getattr(m, "__version__", "unknown")
        except Exception:  # noqa: BLE001
            out[mod] = "not installed"
    return out


def run_asr(audio: str, prof: dict, lang="ar", prompt="", beam=None, vad=False, threads=None, model_dir=None, model_factory=None, decode=decode_pcm,
            allow_unpinned=False, deep=False, engine=None, pre=None, lock=None) -> dict:
    """Run faster-whisper and return the raw envelope. model_factory(name_or_path, device, compute_type, threads) is injectable for tests.
    pre = the result of preflight() when the caller already ran it (transcribe.py does, before waiting on the gate)."""
    dec = house_standards.get("asr.language_policy.decoding")
    pre = pre or preflight(prof, model_dir, allow_unpinned, deep, engine, lock)
    loc, source = pre["location"], pre["source"]
    if model_factory is None:
        from faster_whisper import WhisperModel

        def model_factory(name, device, compute_type, cpu_threads):  # noqa: E306
            return WhisperModel(name, device=device, compute_type=compute_type, cpu_threads=cpu_threads)
    t0 = time.time()
    pcm = decode(audio)
    model = model_factory(loc, prof["device"], prof["compute_type"], threads or max(1, (os.cpu_count() or 2) - 1))
    kw = dict(language=lang, word_timestamps=True, temperature=dec["temperature"], beam_size=dec["beam_size"] if beam is None else beam, vad_filter=bool(vad),
              condition_on_previous_text=dec["condition_on_previous_text"], initial_prompt=prompt or None)
    segs, info = model.transcribe(pcm, **kw)
    words, segments = [], []
    for s in segs:
        segments.append({"start": round(s.start, 3), "end": round(s.end, 3), "text": s.text.strip(),
                         "avg_logprob": round(getattr(s, "avg_logprob", 0.0), 3), "no_speech_prob": round(getattr(s, "no_speech_prob", 0.0), 3)})
        for w in (s.words or []):
            tok = w.word.strip()
            if tok:
                words.append({"word": tok, "start": round(w.start, 3), "end": round(w.end, 3), "prob": round(w.probability, 3)})
    return {
        "schemaVersion": SCHEMA_VERSION, "timeline": "source", "language": lang,
        "model": f"faster-whisper {prof['model']} {prof['compute_type']} ({prof['device']})",
        "words": words, "segments": segments,
        "run": {
            "engine": pre["engine"], "model_source": source, "model_location": os.path.basename(loc) if source == "local-locked" else prof["model"],
            "model_verification": pre["verification"], "unpinned": pre["unpinned"], "allow_unpinned": bool(allow_unpinned),
            "pins": house_standards.get("asr.pins"),
            "device": prof["device"], "compute_type": prof["compute_type"],
            "audio": os.path.basename(audio), "audio_sha256": sha256_file(audio) if os.path.isfile(audio) else None,
            "audio_seconds": round(len(pcm) / 16000, 3),
            "decoding": {**kw, "initial_prompt": None, "initial_prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest() if prompt else None, "vad_filter": bool(vad)},
            "detected_language": getattr(info, "language", None), "language_probability": round(getattr(info, "language_probability", 0.0) or 0.0, 3),
            "wall_seconds": round(time.time() - t0, 2),
        },
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("audio"); ap.add_argument("out")
    ap.add_argument("--lang", default=house_standards.get("asr.language_policy.decode_language"))
    ap.add_argument("--prompt", default=""); ap.add_argument("--prompt-file")
    ap.add_argument("--script", help="Drive/approved script path used to build a dialect + English-term initial_prompt")
    ap.add_argument("--model"); ap.add_argument("--compute-type")
    ap.add_argument("--device", default="auto", choices=("auto", "cuda", "cpu"))
    ap.add_argument("--no-gate", action="store_true", help="skip the GPU gate (owner use; recorded in the output)")
    ap.add_argument("--wait", type=int, default=0, help="seconds to keep asking the gate while it says hold (default: do not wait)")
    ap.add_argument("--vad", action="store_true"); ap.add_argument("--beam", type=int, help="beam size (default: house asr.language_policy.decoding.beam_size)")
    ap.add_argument("--threads", type=int); ap.add_argument("--model-dir")
    ap.add_argument("--dry-run", action="store_true", help="print the plan and exit with the gate's code (0 run, 75 hold, 3 no_gpu)")
    ap.add_argument("--allow-unpinned", action="store_true", help="trial only: allow a hub download and/or engine versions that differ from asr.pins (recorded in run.unpinned)")
    ap.add_argument("--verify", action="store_true", help="re-hash the locked model files now instead of trusting the cached .verified markers")
    a = ap.parse_args(argv)
    prompt = a.prompt
    if a.prompt_file:
        prompt = Path(a.prompt_file).read_text(encoding="utf-8-sig").strip()
    if a.script:
        script_txt = " ".join(Path(a.script).read_text(encoding="utf-8-sig").split())
        if script_txt:
            prompt = f"{script_txt} {prompt}".strip() if prompt else script_txt
    device = "cuda" if a.device in ("auto", "cuda") else "cpu"
    deadline = time.time() + max(0, a.wait)
    try:
        wanted = profile(device, a.model, a.compute_type)            # forbidden combinations are refused before anything else
        pre = None
        if not a.dry_run:
            pre = preflight(wanted, a.model_dir, a.allow_unpinned, a.verify)      # locked model + engine pins BEFORE waiting on the gate
        while True:
            pl = plan(device, a.model, a.compute_type, a.no_gate)
            if pl["action"] != "hold" or time.time() >= deadline:
                break
            time.sleep(min(int(pl["gate"].get("retry_after_s") or house_standards.get("asr.gate.default_retry_after_s")), max(1, deadline - time.time())))
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return EXIT_REFUSED
    code = {"run": 0, "hold": EXIT_HOLD}.get(pl["action"], EXIT_NO_GPU)
    if a.dry_run:
        eng = check_engine(engine_versions())
        loc = model_location_hint(wanted["model"], a.model_dir)
        print(json.dumps({**pl, "model_locked_copy": loc, "engine_mismatch": eng, "allow_unpinned": a.allow_unpinned}, ensure_ascii=False, indent=1))
        return code
    if pl["action"] == "hold":
        print(f"HOLD: {pl['gate']['reason']} (retry in about {pl['gate'].get('retry_after_s') or house_standards.get('asr.gate.default_retry_after_s')} s; the job was NOT moved to the CPU; use --wait N to keep asking)", file=sys.stderr)
        return EXIT_HOLD
    if pl["action"] == "no_gpu":
        print(f"NO GPU: {pl['gate']['reason']}. Re-run with --device cpu to use the slow CPU profile on purpose "
              f"({house_standards.get('asr.cpu_fallback.model')} {house_standards.get('asr.cpu_fallback.compute_type')}).", file=sys.stderr)
        return EXIT_NO_GPU
    env = run_asr(a.audio, pl["profile"], a.lang, prompt, a.beam, a.vad, a.threads, a.model_dir, allow_unpinned=a.allow_unpinned, deep=a.verify, pre=pre)
    env["run"]["gate"] = pl["gate"]
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(env, fh, ensure_ascii=False, indent=1)
    for s in env["segments"]:
        print(f"[{s['start']:.2f}-{s['end']:.2f}] {s['text']}")
    print(f"{len(env['words'])} raw tokens -> {a.out} ({env['model']}, {env['run']['wall_seconds']} s, {env['run']['model_source']})")
    return 0


def model_location_hint(model: str, model_dir=None) -> bool:
    """True when a locked local copy of MODEL is present (nothing is hashed; used by --dry-run)."""
    try:
        lock = fam.load_lock()
        return (fam.models_root(model_dir) / lock[f"whisper-{model}"]["dest"] / "model.bin").is_file()
    except (KeyError, OSError):
        return False


if __name__ == "__main__":
    sys.exit(main())
