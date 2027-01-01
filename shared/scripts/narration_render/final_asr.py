#!/usr/bin/env python
# SPDX-License-Identifier: Apache-2.0
"""Whole-file ASR of the delivered wav against the script: lists every difference so the owner knows what to listen for.

usage: final_asr.py --wav final.wav --jobs jobs.json --set full --model PATH_OR_NAME [--device cpu] [--compute-type float32] [--lexicon FILE]
Differences that are only ASR spelling ("clawed" for Claude, "RMRF" for rm -rf) are folded by the lexicon asr_aliases; what remains is a
short list to check by ear. Ending-drop slips ("approved"/"approve", "leaked"/"leak") are a typical remaining pair: report them, do not hide them."""
import argparse
import difflib
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import narr_common as nc  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--wav", required=True)
    ap.add_argument("--jobs", required=True)
    ap.add_argument("--set", dest="set_name", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--device", default="cpu", choices=["cpu", "cuda"])
    ap.add_argument("--compute-type", default="float32")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--lexicon", default=str(nc.DEFAULT_LEXICON))
    ap.add_argument("--out", default=None, help="write the report JSON here (default: next to the wav)")
    ap.add_argument("--max-wer", type=float, default=None, help="Fail non-zero if WER exceeds this threshold")
    ap.add_argument("--fail-on-diff", action="store_true", help="Fail non-zero if any diff remains")
    a = ap.parse_args()
    if a.max_wer is not None and (not math.isfinite(a.max_wer) or a.max_wer < 0):
        print(f"ERROR: --max-wer must be a finite number >= 0, got {a.max_wer!r}", file=sys.stderr, flush=True)
        return 2
    lex = nc.load_lexicon(a.lexicon)
    jobs = json.loads(Path(a.jobs).read_text(encoding="utf-8"))[a.set_name]
    try:
        pcm = nc.load16(a.wav)
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: failed to decode {a.wav}: {exc}", file=sys.stderr, flush=True)
        return 2
    if len(pcm) == 0:
        print(f"ERROR: decoded empty PCM for {a.wav}", file=sys.stderr, flush=True)
        return 2
    from faster_whisper import WhisperModel
    m = WhisperModel(a.model, device=a.device, compute_type=a.compute_type, cpu_threads=a.threads)
    segs, _ = m.transcribe(pcm, language="en", temperature=0.0, beam_size=5, condition_on_previous_text=False)
    hyp = " ".join(s.text.strip() for s in segs)
    ref_t, hyp_t = nc.norm_tokens(" ".join(j["text"] for j in jobs), lex), nc.norm_tokens(hyp, lex)
    diffs = [(" ".join(ref_t[i1:i2]), " ".join(hyp_t[j1:j2]))
             for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ref_t, hyp_t).get_opcodes() if tag != "equal"]
    raw_wer = nc.edit_distance(ref_t, hyp_t) / max(1, len(ref_t))
    wer = round(raw_wer, 4)
    rep = {"wav": a.wav, "ref_words": len(ref_t), "wer": wer, "diffs": diffs, "hyp": hyp}
    out = Path(a.out or Path(a.wav).with_suffix(".asr.json"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rep, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"FINAL_ASR words={len(ref_t)} wer={wer} diffs={len(diffs)}")
    for ref, got in diffs:
        print(f"  script: {ref!r:40} heard: {got!r}")
    if (a.fail_on_diff and diffs) or (a.max_wer is not None and raw_wer > a.max_wer):
        print(f"FAIL: final ASR gate rejected wer={raw_wer:.6f} diffs={len(diffs)}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
