#!/usr/bin/env python
# SPDX-License-Identifier: Apache-2.0
"""ASR check of rendered takes against the script text (faster-whisper, temperature 0, beam 5).

Audio is decoded by ffmpeg to 16 kHz float32 numpy (narr_common.load16) and handed to faster-whisper as an array. PyAV is NOT used
for decoding: on the GPU workstation the installed av version clashed with faster-whisper and broke file decoding (2026-12-13).

usage: asr_check.py --jobs jobs.json --set full --takes takes --out asr/round1.json --model PATH_OR_NAME
                    [--files F02_s1234.wav,F10_s2024.wav] [--device cpu|cuda] [--compute-type float32] [--threads 4] [--lexicon FILE]
Run it with the ASR venv python (NARR_ASR_PYTHON; the GPU workstation one has faster-whisper 1.2.1). Compute type: CPU float32 or GPU
int8_float16 are the repo's rule (see house key asr); CPU int8 is faster but can silently drop phrases, so treat an int8 miss as
"listen again", not as proof. ASR screens takes; the owner's ear decides (skills/tts-voice-clone-ab-tuning).
Output JSON: {take.wav: {chunk, wer, errors, words, hyp}}.
"""
import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import narr_common as nc  # noqa: E402


def chunk_of(name: str) -> str:
    """Chunk id of a take file <chunk>_s<seed>.wav (the chunk id, and so --prefix, may contain underscores)."""
    return Path(name).stem.rsplit("_s", 1)[0]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--jobs", required=True)
    ap.add_argument("--set", dest="set_name", required=True)
    ap.add_argument("--takes", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", required=True, help="faster-whisper model folder or name (the repo lock: faster-whisper-large-v3 on GPU, faster-whisper-medium on CPU)")
    ap.add_argument("--files", default="", help="comma list of take file names; default every take of the set")
    ap.add_argument("--device", default="cpu", choices=["cpu", "cuda"])
    ap.add_argument("--compute-type", default="float32")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--lexicon", default=str(nc.DEFAULT_LEXICON))
    ap.add_argument("--max-wer", type=float, default=None, help="Fail non-zero if any take WER exceeds this threshold")
    ap.add_argument("--fail-on-diff", action="store_true", help="Fail non-zero if any take has errors > 0")
    a = ap.parse_args()
    if a.max_wer is not None and (not math.isfinite(a.max_wer) or a.max_wer < 0):
        print(f"ERROR: --max-wer must be a finite number >= 0, got {a.max_wer!r}", file=sys.stderr, flush=True)
        return 2
    jobs = {j["id"]: j for j in json.loads(Path(a.jobs).read_text(encoding="utf-8"))[a.set_name]}
    lex = nc.load_lexicon(a.lexicon)
    want = {x for x in a.files.split(",") if x}
    takes = sorted(p for p in Path(a.takes).glob("*.wav") if chunk_of(p.name) in jobs and (not want or p.name in want))
    if not takes:
        raise SystemExit("no takes to check")
    decoded = []
    for p in takes:
        try:
            pcm = nc.load16(str(p))
        except Exception as exc:  # noqa: BLE001
            print(f"ERROR: failed to decode {p.name}: {exc}", file=sys.stderr, flush=True)
            return 2
        if len(pcm) == 0:
            print(f"ERROR: decoded empty PCM for {p.name}", file=sys.stderr, flush=True)
            return 2
        decoded.append((p, pcm))
    from faster_whisper import WhisperModel
    m = WhisperModel(a.model, device=a.device, compute_type=a.compute_type, cpu_threads=a.threads)
    res = {}
    raw_wers: dict[str, float] = {}
    for p, pcm in decoded:
        cid = chunk_of(p.name)
        segs, _ = m.transcribe(pcm, language="en", temperature=0.0, beam_size=5, condition_on_previous_text=False, vad_filter=False)
        hyp = " ".join(s.text.strip() for s in segs)
        ref, got = nc.norm_tokens(jobs[cid]["text"], lex), nc.norm_tokens(hyp, lex)
        e = nc.edit_distance(ref, got)
        raw_wer = e / max(1, len(ref))
        raw_wers[p.name] = raw_wer
        res[p.name] = {"chunk": cid, "wer": round(raw_wer, 3), "errors": e, "words": len(ref), "hyp": hyp}
        print(f"{p.name} WER {e}/{len(ref)} :: {hyp}", flush=True)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    failed = [
        n
        for n, r in res.items()
        if (a.fail_on_diff and r["errors"] > 0) or (a.max_wer is not None and raw_wers[n] > a.max_wer)
    ]
    print(f"ASR_DONE takes={len(res)} failed={len(failed)} -> {out}")
    if failed:
        print(f"FAIL: ASR gate rejected takes: {failed}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
