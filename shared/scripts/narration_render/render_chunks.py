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
import re
import sys
import time
import wave
from pathlib import Path

_SAFE_CHUNK_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _validate_chunk_id(raw_id) -> str:
    cid = str(raw_id)
    if not _SAFE_CHUNK_ID_RE.fullmatch(cid) or ".." in cid:
        raise ValueError(f"invalid chunk id {raw_id!r}: must match ^[A-Za-z0-9._-]+$ and not contain '..'")
    return cid

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import heavy_build_lock  # noqa: E402
import narr_common as nc  # noqa: E402

ROOT = Path(os.environ.get("ENDUB_ROOT") or "~/ai/voice/english-dub-chain").expanduser()
os.environ.setdefault("HF_HOME", str(ROOT / "models" / "hf"))
os.environ["HF_HUB_OFFLINE"] = "1"   # never reach the network: the pinned weights must already be in the local cache
PIN = "71ccd1d0081b430592cea481f4307e764e07bc64"   # ResembleAI/chatterbox-nano revision (MIT); never "latest"


def _trim_silence(w, sr: int, pad: float = 0.02):
    """Identical to the approved bon_render trim, with a guard for all-silent takes."""
    import numpy as np
    arr = np.asarray(w, dtype=np.float32)
    fr = max(1, int(sr * 0.01))
    n = len(arr) // fr
    if n == 0:
        return arr
    db = 20 * np.log10(np.sqrt((arr[:n * fr].reshape(n, fr) ** 2).mean(1) + 1e-12) + 1e-12)
    idx = np.where(db > db.max() - 38)[0]
    if idx.size == 0:
        return arr
    return arr[max(0, idx[0] * fr - int(pad * sr)):min(len(arr), (idx[-1] + 1) * fr + int(pad * sr))]


def _extract_audio_f32(raw_audio):
    import numpy as np
    if hasattr(raw_audio, "squeeze") and hasattr(raw_audio, "cpu"):
        arr = raw_audio.squeeze(0).cpu().numpy()
    else:
        arr = np.asarray(raw_audio)
        if arr.ndim > 1:
            arr = arr.squeeze()
    return np.asarray(arr, dtype=np.float32).reshape(-1)


def _is_valid_riff_wav(path: Path) -> bool:
    """Return True iff path is a readable RIFF/WAVE file with positive frames, channels, and sample rate."""
    try:
        if not path.is_file() or path.stat().st_size < 44:
            return False
        with wave.open(str(path), "rb") as wf:
            return wf.getnframes() > 0 and wf.getnchannels() > 0 and wf.getframerate() > 0
    except (OSError, wave.Error, EOFError):
        return False


def _write_wav(wav_path: Path, w, sr: int, writer_fn=None) -> None:
    import tempfile
    import numpy as np
    arr = np.asarray(w, dtype=np.float32)
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"refusing to write non-finite (NaN/Inf) waveform to {wav_path}")
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(wav_path.parent), prefix=f".{wav_path.name}.", suffix=".part")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        if writer_fn is not None:
            writer_fn(tmp_path, arr, sr)
        else:
            try:
                import soundfile as sf
                sf.write(tmp_path, arr, sr, format="WAV")
            except ImportError:
                pcm = np.clip(np.rint(arr * 32767.0), -32768, 32767).astype("<i2")
                with wave.open(str(tmp_path), "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(int(sr))
                    wf.writeframes(pcm.tobytes())
        os.replace(tmp_path, wav_path)
    except BaseException:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def _default_seed(seed: int, device: str) -> None:
    import numpy as np
    np.random.seed(seed)
    torch = sys.modules.get("torch")
    if torch is not None:
        torch.manual_seed(seed)
        if device == "cuda":
            torch.cuda.manual_seed_all(seed)


def _resolve_tts_text(item: dict, lex: list[dict] | None, slip: set[str]) -> str:
    if item.get("tts_text"):
        return str(item["tts_text"])
    if lex is None:
        return str(item["text"])
    return nc.apply_lexicon(item["text"], lex, {"always", "on_slip"} if item["id"] in slip else {"always"})


def _append_items(out: list[dict], seen_ids: set[str], entries: list, scene_label: str | None) -> None:
    for entry in entries:
        if not isinstance(entry, dict) or "id" not in entry or "text" not in entry:
            raise ValueError(f"scene item missing required 'id'/'text': {entry!r}")
        cid = _validate_chunk_id(entry["id"])
        if cid in seen_ids:
            raise ValueError(f"duplicate chunk id across scenes: {cid!r}")
        seen_ids.add(cid)
        rec = dict(entry)
        if scene_label and "scene" not in rec:
            rec["scene"] = scene_label
        out.append(rec)


def load_items(*, jobs_path: str | Path | None = None, sets: list[str] | None = None, scenes_path: str | Path | None = None) -> tuple[list[dict], bool]:
    """Load items from --jobs (--set/--sets) or multi-scene --scenes JSON. Returns (items, is_multi_scene)."""
    out: list[dict] = []
    seen_ids: set[str] = set()
    wanted_sets = [s for s in (sets or []) if s]
    multi = False

    if scenes_path is not None:
        data = json.loads(Path(scenes_path).read_text(encoding="utf-8"))
        want_filter = set(wanted_sets)
        if isinstance(data, dict) and isinstance(data.get("scenes"), list):
            data = data["scenes"]
        if isinstance(data, dict):
            missing = want_filter - set(data.keys())
            if missing:
                raise ValueError(f"scene(s) not found in {scenes_path}: {sorted(missing)}")
            multi = len(data) > 1 or bool(want_filter)
            for name, entries in data.items():
                if want_filter and name not in want_filter:
                    continue
                if not isinstance(entries, list):
                    raise ValueError(f"scene {name!r} must map to a list of items")
                _append_items(out, seen_ids, entries, str(name))
        elif isinstance(data, list):
            if data and all(isinstance(x, dict) and any(k in x for k in ("chunks", "lines", "items")) for x in data):
                multi = len(data) > 1 or bool(want_filter)
                for idx, sc in enumerate(data):
                    sname = str(sc.get("scene") or sc.get("id") or f"scene_{idx:02d}")
                    if want_filter and sname not in want_filter:
                        continue
                    entries = sc.get("chunks") if "chunks" in sc else (sc.get("lines") if "lines" in sc else sc.get("items"))
                    if not isinstance(entries, list):
                        raise ValueError(f"scene {sname!r} entries must be a list")
                    _append_items(out, seen_ids, entries, sname)
            else:
                _append_items(out, seen_ids, data, None)
        else:
            raise ValueError("--scenes JSON must be a list of scenes/items or a dict of scene -> items")
        return out, multi

    if jobs_path is None:
        raise ValueError("either --jobs or --scenes is required")
    if not wanted_sets:
        raise ValueError("--set or --sets is required with --jobs")
    jobs_doc = json.loads(Path(jobs_path).read_text(encoding="utf-8"))
    if not isinstance(jobs_doc, dict):
        raise ValueError(f"--jobs JSON must be an object mapping set name -> list: {jobs_path}")
    multi = len(wanted_sets) > 1
    for s_name in wanted_sets:
        if s_name not in jobs_doc:
            raise ValueError(f"set {s_name!r} not found in {jobs_path}")
        if not isinstance(jobs_doc[s_name], list):
            raise ValueError(f"set {s_name!r} in {jobs_path} must be a list of items")
        _append_items(out, seen_ids, jobs_doc[s_name], s_name if multi else None)
    return out, multi


def _default_model_factory(device: str, threads: int):
    sys.path.insert(0, str(HERE.parent))
    import voice_weights_firewall  # noqa: E402

    voice_weights_firewall.validate_model_weights("ResembleAI/chatterbox-nano", pinned_revision=PIN)

    import numpy as np
    import torch
    resolved_device = device if device != "auto" else ("cuda" if torch.cuda.is_available() else "cpu")
    torch.set_num_threads(threads)
    from huggingface_hub import snapshot_download
    path = snapshot_download("ResembleAI/chatterbox-nano", revision=PIN, allow_patterns=["*.safetensors", "*.json", "*.txt", "*.pt", "*.model"], local_files_only=True)
    assert path.rstrip("/").endswith(PIN), path
    src = ROOT / "src" / "chatterbox" / "src"
    if src.is_dir():
        sys.path.insert(0, str(src))
    from chatterbox.tts_turbo import ChatterboxTurboTTS

    m = ChatterboxTurboTTS.from_local(path, resolved_device, nano=True)
    _nl = m.norm_loudness   # numpy 2 promotes float32*float64 to float64; cast back (same maths)
    m.norm_loudness = lambda wav, sr_, target_lufs=-27: np.asarray(_nl(wav, sr_, target_lufs), dtype=np.float32)
    return m, resolved_device


def render_batch(
    items: list[dict],
    seeds: list[int],
    *,
    outdir: str | Path,
    ref: str | Path,
    device: str = "auto",
    model_factory=None,
    seed_fn=None,
    log_path: str | Path | None = None,
    dry_run: bool = False,
    threads: int = 4,
    lexicon_rows: list[dict] | None = None,
    respell_on_slip: set[str] | None = None,
    writer_fn=None,
    trim_fn=None,
    teardown_fn=None,
    weights_rev: str = PIN,
) -> dict:
    """Load the TTS model once and render all (item, seed) pairs across scenes with deterministic seeding, resume, and safe teardown."""
    slip = set(respell_on_slip or ())
    if not items or not seeds:
        raise ValueError("nothing to render (items and seeds must be non-empty)")
    if not Path(ref).is_file():
        raise FileNotFoundError(f"reference clip missing: {ref}")

    plan = []
    for j in items:
        cid = _validate_chunk_id(j["id"])
        entry = {"id": cid, "seeds": list(seeds), "respelled": _resolve_tts_text(j, lexicon_rows, slip) != j["text"]}
        if j.get("scene"):
            entry["scene"] = j["scene"]
        plan.append(entry)
    if dry_run:
        return {"dry_run": True, "root": str(ROOT), "ref": str(ref), "device": device, "chunks": plan, "rendered": 0, "skipped": 0}

    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    out_root = out.resolve(strict=False)
    log_file = Path(log_path) if log_path is not None else out / "render_log.jsonl"

    pending: list[tuple[dict, int, Path]] = []
    skipped = 0
    for j in items:
        cid = _validate_chunk_id(j["id"])
        for seed in seeds:
            wav_path = out / f"{cid}_s{seed}.wav"
            if not wav_path.resolve(strict=False).is_relative_to(out_root):
                raise ValueError(f"refusing take path outside outdir: {wav_path}")
            if _is_valid_riff_wav(wav_path):
                print("skip", wav_path, flush=True)
                skipped += 1
            else:
                pending.append((j, int(seed), wav_path))

    if not pending:
        print(f"RENDER_DONE device={device} rendered=0 skipped={skipped} peak_vram_alloc_mib=0", flush=True)
        return {"dry_run": False, "device": device, "rendered": 0, "skipped": skipped, "peak_vram_alloc_mib": 0, "chunks": plan}

    rendered = 0
    resolved_device = device
    peak = 0
    model = None
    try:
        if model_factory is not None:
            model = model_factory()
            if device == "auto":
                torch_mod = sys.modules.get("torch")
                resolved_device = "cuda" if (torch_mod is not None and torch_mod.cuda.is_available()) else "cpu"
        else:
            model, resolved_device = _default_model_factory(device, threads)
        model.prepare_conditionals(str(ref))
        sr = int(model.sr)
        if sr <= 0:
            raise ValueError(f"invalid model sample rate: {sr!r}")
        for j, seed, wav_path in pending:
            t0 = time.time()
            text = _resolve_tts_text(j, lexicon_rows, slip)
            if seed_fn is not None:
                seed_fn(seed, resolved_device)
            else:
                _default_seed(seed, resolved_device)
            raw_audio = model.generate(text)
            w = _extract_audio_f32(raw_audio)
            w = trim_fn(w, sr) if trim_fn is not None else _trim_silence(w, sr)
            _write_wav(wav_path, w, sr, writer_fn=writer_fn)
            rec = {
                "id": j["id"],
                "seed": seed,
                "dur_s": round(len(w) / sr, 3),
                "gen_s": round(time.time() - t0, 1),
                "device": resolved_device,
                "respelled": text != j["text"],
                "weights_rev": weights_rev,
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            }
            if j.get("scene"):
                rec["scene"] = j["scene"]
            log_file.parent.mkdir(parents=True, exist_ok=True)
            with open(log_file, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
            rendered += 1
            print(f"CHUNK {j['id']} seed {seed} dur {rec['dur_s']}s gen {rec['gen_s']}s :: {text[:70]}", flush=True)
        torch_mod = sys.modules.get("torch")
        if resolved_device == "cuda" and torch_mod is not None:
            peak = round(torch_mod.cuda.max_memory_allocated() / 2**20)
    finally:
        if model is not None:
            try:
                if teardown_fn is not None:
                    teardown_fn(model, resolved_device)
            finally:
                del model
                model = None
                torch_mod = sys.modules.get("torch")
                if resolved_device == "cuda" and torch_mod is not None:
                    try:
                        if torch_mod.cuda.is_available():
                            torch_mod.cuda.empty_cache()
                    except Exception:  # noqa: BLE001
                        pass

    print(f"RENDER_DONE device={resolved_device} peak_vram_alloc_mib={peak}", flush=True)
    return {
        "dry_run": False,
        "device": resolved_device,
        "rendered": rendered,
        "skipped": skipped,
        "peak_vram_alloc_mib": peak,
        "chunks": plan,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--jobs", default=None)
    ap.add_argument("--set", dest="set_name", default=None)
    ap.add_argument("--sets", default="", help="comma list of sets from --jobs (or scene names to filter with --scenes)")
    ap.add_argument("--scenes", default=None, help="multi-scene JSON (list of scenes with chunks/lines/items, or dict of scene -> items)")
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--ref", required=True, help="reference clip: the owner's real English recording (24 kHz wav)")
    ap.add_argument("--seeds", default="9999", help="comma list; one take per chunk per seed (approved set: 1234,2024,3141,4096,7777,9999)")
    ap.add_argument("--only", default="", help="comma list of chunk ids")
    ap.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"])
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--lexicon", default=str(nc.DEFAULT_LEXICON))
    ap.add_argument("--respell-on-slip", default="", help="comma list of chunk ids that get the lexicon's apply=on_slip respellings")
    ap.add_argument("--dry-run", action="store_true", help="validate arguments and print the plan; load no model")
    a = ap.parse_args(argv)

    sets = [x.strip() for x in a.sets.split(",") if x.strip()]
    if a.set_name and a.set_name not in sets:
        sets.insert(0, a.set_name)
    try:
        all_items, _multi = load_items(jobs_path=a.jobs, sets=sets, scenes_path=a.scenes)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    only = {x for x in a.only.split(",") if x}
    slip = {x for x in a.respell_on_slip.split(",") if x}
    try:
        seeds = [int(x.strip()) for x in a.seeds.split(",") if x.strip()]
    except ValueError as exc:
        print(f"ERROR: invalid --seeds {a.seeds!r}: {exc}", file=sys.stderr)
        return 2
    lex = nc.load_lexicon(a.lexicon)
    todo = [j for j in all_items if not only or j["id"] in only]
    if not todo or not seeds:
        print("ERROR: nothing to render (check --only and --seeds)", file=sys.stderr)
        return 2
    try:
        if a.dry_run:
            res = render_batch(
                todo,
                seeds,
                outdir=a.outdir,
                ref=a.ref,
                device=a.device,
                dry_run=a.dry_run,
                threads=a.threads,
                lexicon_rows=lex,
                respell_on_slip=slip,
            )
        else:
            with heavy_build_lock.heavy_build_lock(apply_nice=True):
                res = render_batch(
                    todo,
                    seeds,
                    outdir=a.outdir,
                    ref=a.ref,
                    device=a.device,
                    dry_run=a.dry_run,
                    threads=a.threads,
                    lexicon_rows=lex,
                    respell_on_slip=slip,
                )
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if a.dry_run:
        print(json.dumps({k: res[k] for k in ("dry_run", "root", "ref", "device", "chunks")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
