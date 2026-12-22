#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""asr_qa.py WORDS.json [--audio VOICE.wav] [--stage raw|source] [--script SCRIPT.txt] [--deviations DEV.json] [--require-decisions] [--report OUT.json]

Mechanical gate for a word file (raw or normalised). Thresholds come from house asr.qa (all of them are first guesses: asr.qa.unmeasured lists them).
Exit 0 = pass or warn, 1 = fail, 2 = unreadable.
Checks: contract (word/start/end), non-empty, monotonic starts and ends <= next start, collapsed/zero-length words, smeared words,
repeat loops (hallucination: the same token, compared on folded forms, or the same 2-4 word phrase, repeated back to back), speech rate,
low-confidence words (listed with times for a human listen), translation suspect (a clip decoded as Arabic that came out mostly Latin),
language tags present (stage source), and with --audio: words sitting on silence and words ending past the audio.
--script SCRIPT.txt: WER and CER of the ASR words against the approved script (folded forms; run it on the RAW file, a normalised file is
spelled from the script and would look better than the ASR was). --deviations DEV.json (normalize_words.py --deviations-out): deviation rate =
words involved in deviations / script words. --require-decisions: fail while any deviation has no explicit human decision (decided=false).
A pass is NOT proof of correct words: read the text and listen to the flagged words (card captions-ar-en)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "shared/scripts"))
sys.path.insert(0, str(HERE))
import house_standards  # noqa: E402
from words_schema import load_envelope, missing_fields  # noqa: E402
from normalize_words import fold  # noqa: E402

RANK = {"pass": 0, "warn": 1, "fail": 2}
THRESHOLDS_NOTE = "unmeasured first guesses (house asr.qa.unmeasured)"


def _chk(cid, status, detail, **extra):
    return {"id": cid, "status": status, "detail": detail, **extra}


def edit_distance(a, b) -> int:
    """Levenshtein distance between two sequences (two-row DP)."""
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def _distance(ref, hyp, exact_limit=6000):
    """Edit distance; exact up to exact_limit items, above that difflib blocks are aligned first and only the unequal blocks are measured (an upper bound)."""
    if max(len(ref), len(hyp)) <= exact_limit:
        return edit_distance(ref, hyp), True
    import difflib
    d = 0
    for tag, i0, i1, j0, j1 in difflib.SequenceMatcher(a=ref, b=hyp, autojunk=False).get_opcodes():
        if tag != "equal":
            d += edit_distance(ref[i0:i1], hyp[j0:j1])
    return d, False


def wer_cer(script_words, asr_words):
    """(wer, cer, ref_words, ref_chars, exact) of the ASR words against the script words on folded forms."""
    ref = [f for f in (fold(w) for w in script_words) if f]
    hyp = [f for f in (fold(w) for w in asr_words) if f]
    wd, wex = _distance(ref, hyp)
    rc, hc = " ".join(ref), " ".join(hyp)
    cd, cex = _distance(rc, hc)
    return wd / max(1, len(ref)), cd / max(1, len(rc)), len(ref), len(rc), wex and cex


def repeat_loops(words, unigram_max, ngram_max, n_max=4):
    """[(text, start)] for a token repeated more than unigram_max times in a row, or an n-word phrase (n = 2..n_max) repeated more than
    ngram_max times in a row. Compared on folded forms (punctuation, diacritics, alef/ya variants and case do not hide a loop)."""
    f = [fold(w["word"]) for w in words]
    out, run, prev = [], 1, None
    for i, x in enumerate(f):
        if not x:
            continue
        run = run + 1 if x == prev else 1
        if run > unigram_max:
            out.append((words[i]["word"], words[i]["start"]))
        prev = x
    for n in range(2, n_max + 1):
        i = 0
        while i + 2 * n <= len(f):
            block = f[i:i + n]
            if not all(block) or len(set(block)) == 1:       # empty folds, or a one-token loop (already counted above)
                i += 1
                continue
            k = 1
            while f[i + k * n:i + (k + 1) * n] == block:
                k += 1
            if k > ngram_max:
                out.append((" ".join(w["word"] for w in words[i:i + n]) + f" x{k}", words[i]["start"]))
                i += k * n
            else:
                i += 1
    return out


def word_rms_db(y, sr, words):
    """RMS dB of each word span (no numpy import at module load so the pure checks stay light)."""
    import numpy as np
    out = []
    for w in words:
        a, b = max(0, int(w["start"] * sr)), min(len(y), int(w["end"] * sr))
        seg = y[a:b]
        out.append(None if len(seg) == 0 else float(20 * np.log10(np.sqrt(np.mean(seg ** 2)) + 1e-9)))
    return out


def check(env: dict, audio=None, stage="raw", cfg=None, script=None, deviations=None, require_decisions=False) -> dict:
    cfg = cfg or house_standards.get("asr.qa")
    words, checks = env["words"], []
    interim = list(cfg.get("unmeasured", []))
    if not words:
        return {"status": "fail", "checks": [_chk("non_empty", "fail", "no words")], "counts": {"words": 0}, "thresholds": THRESHOLDS_NOTE, "thresholds_interim": interim}
    bad = missing_fields(words)
    checks.append(_chk("contract", "fail" if bad else "pass",
                       f"{len(bad)} missing or non-finite word/start/end/prob field(s), e.g. {bad[:3]}" if bad else "every word has word and finite start and end", bad=bad[:10]))
    if bad:
        return {"status": "fail", "checks": checks, "counts": {"words": len(words)}, "thresholds": THRESHOLDS_NOTE, "thresholds_interim": interim}
    n = len(words)
    eps = cfg["zero_len_epsilon_s"]
    zero = [i for i, w in enumerate(words) if w["end"] - w["start"] <= eps]
    short = [i for i, w in enumerate(words) if eps < w["end"] - w["start"] < cfg["min_word_dur_s"]]
    checks.append(_chk("collapsed", "fail" if zero else ("warn" if short else "pass"),
                       f"{len(zero)} zero-length, {len(short)} shorter than {cfg['min_word_dur_s']} s", zero=[words[i]["word"] for i in zero[:10]]))
    mono = [i for i in range(n - 1) if words[i + 1]["start"] < words[i]["start"] - cfg["start_order_tolerance_s"]]
    ovl = [i for i in range(n - 1) if words[i]["end"] > words[i + 1]["start"] + cfg["overlap_tolerance_s"]]
    checks.append(_chk("monotonic", "fail" if mono else ("warn" if ovl else "pass"), f"{len(mono)} backwards start(s), {len(ovl)} end(s) past the next start"))
    smear = [i for i, w in enumerate(words) if w["end"] - w["start"] > cfg["max_word_dur_s"]]
    checks.append(_chk("smear", "warn" if smear else "pass", f"{len(smear)} word(s) longer than {cfg['max_word_dur_s']} s", words=[(words[i]["word"], words[i]["start"]) for i in smear[:10]]))
    loops = repeat_loops(words, cfg["repeat_loop_max"], cfg["repeat_ngram_max"], cfg["repeat_ngram_n_max"])
    checks.append(_chk("repeat_loop", "fail" if loops else "pass",
                       f"{len(loops)} loop(s): a token repeated more than {cfg['repeat_loop_max']} times, or a 2-{cfg['repeat_ngram_n_max']} word phrase more than {cfg['repeat_ngram_max']} times, back to back", at=loops[:5]))
    last_end = max(w["end"] for w in words)
    dur = last_end - min(w["start"] for w in words)
    rate = n / dur if dur > 0 else 0.0
    lo, hi = cfg["speech_rate_words_per_s"]
    checks.append(_chk("speech_rate", "pass" if lo <= rate <= hi else "warn", f"{rate:.2f} words/s over {dur:.1f} s (expected {lo}-{hi})"))
    probs = [(i, w["prob"]) for i, w in enumerate(words) if isinstance(w.get("prob"), (int, float))]
    if probs:
        low = [i for i, p in probs if p < cfg["low_prob"]]
        noprob = [i for i, w in enumerate(words) if not isinstance(w.get("prob"), (int, float))]
        frac = len(low) / len(probs)
        st = "fail" if frac > cfg["low_prob_fraction_fail"] else ("warn" if frac > cfg["low_prob_fraction_warn"] or noprob else "pass")
        worst = sorted(low, key=lambda i: words[i]["prob"])[:10]
        extra = f"; {len(noprob)} word(s) have no probability (unknown confidence: listen to them too)" if noprob else ""
        checks.append(_chk("confidence", st, f"{len(low)}/{len(probs)} words below prob {cfg['low_prob']} ({frac:.0%}); listen to these{extra}",
                           review=[{"word": words[i]["word"], "start": words[i]["start"], "prob": words[i]["prob"]} for i in worst],
                           no_prob=[(words[i]["word"], words[i]["start"]) for i in noprob[:10]]))
    else:
        checks.append(_chk("confidence", "warn" if stage == "raw" else "pass", "no per-word probabilities in this file"))
    import re
    latin = sum(1 for w in words if re.search(r"[A-Za-z]", w["word"]) and not re.search(r"[\u0600-\u06FF]", w["word"]))
    share = latin / n
    lang = env.get("language", "ar")
    suspect = lang == "ar" and share > cfg["latin_share_translation_suspect"]
    checks.append(_chk("translation_suspect", "fail" if suspect else "pass", f"{share:.0%} Latin tokens in a clip decoded as {lang}", latin_tokens=latin))
    if stage == "source":
        untagged = [i for i, w in enumerate(words) if w.get("lang") not in ("ar", "en", "num")]
        checks.append(_chk("lang_tags", "fail" if untagged else "pass", f"{len(untagged)} word(s) without lang ar|en|num"))
    counts = {"words": n, "latin": latin, "seconds": round(dur, 2)}
    run = env.get("run")
    if isinstance(run, dict):
        pins = house_standards.get("asr.pins")
        eng = run.get("engine") or {}
        why = []
        if run.get("model_source") != "local-locked":
            why.append(f"model_source={run.get('model_source')!r} (need local-locked)")
        if not run.get("model_verification"):
            why.append("no model_verification record")
        if run.get("unpinned"):
            why.append(f"unpinned overrides used: {run['unpinned']}")
        for key in ("faster_whisper", "ctranslate2"):
            if eng.get(key) != pins[key]:
                why.append(f"{key} {eng.get(key)} != pinned {pins[key]}")
        checks.append(_chk("provenance", "fail" if why else "pass", "; ".join(why) if why else "locked, verified model and pinned engine versions recorded in run"))
    elif stage == "raw":
        checks.append(_chk("provenance", "warn", "no run block: this raw file was not written by skills/transcription/scripts/transcribe.py, so model and engine pins are unproven"))
    if script is not None:
        wer, cer, rw, rc, exact = wer_cer(script, [w["word"] for w in words])
        note = " (normalised file: spelled from the script, run on the raw file)" if stage == "source" else ("" if exact else " (upper bound, long text)")
        for cid, val, wk, fk, unit in (("wer", wer, "wer_warn", "wer_fail", f"{rw} script words"), ("cer", cer, "cer_warn", "cer_fail", f"{rc} script characters")):
            st = "fail" if val > cfg[fk] else ("warn" if val > cfg[wk] else "pass")
            if stage == "source" and st == "pass":
                st = "warn"
            checks.append(_chk(cid, st, f"{cid.upper()} {val:.3f} vs the approved script over {unit} (warn > {cfg[wk]}, fail > {cfg[fk]}; ad-libs count as errors){note}", value=round(val, 4)))
        counts.update({"wer": round(wer, 4), "cer": round(cer, 4)})
    if deviations is not None:
        devs = deviations["deviations"] if isinstance(deviations, dict) else deviations
        denom = (deviations.get("script_words") if isinstance(deviations, dict) else None) or (len(script) if script is not None else n)
        involved = sum(max(len(d.get("script", "").split()), len(d.get("spoken", "").split())) for d in devs)
        rate = involved / max(1, denom)
        st = "fail" if rate > cfg["deviation_rate_fail"] else ("warn" if rate > cfg["deviation_rate_warn"] else "pass")
        checks.append(_chk("deviation_rate", st, f"{len(devs)} deviation(s) covering {involved} word(s) of {denom} = {rate:.3f} (warn > {cfg['deviation_rate_warn']}, fail > {cfg['deviation_rate_fail']})", value=round(rate, 4)))
        counts.update({"deviations": len(devs), "deviation_rate": round(rate, 4)})
        if require_decisions:
            und = [d["id"] for d in devs if not d.get("decided")]
            checks.append(_chk("decisions", "fail" if und else "pass", f"{len(und)} of {len(devs)} deviation(s) have no explicit human decision" if und else f"all {len(devs)} deviation(s) decided", undecided=und[:20]))
    elif require_decisions:
        checks.append(_chk("decisions", "fail", "--require-decisions needs --deviations (the file normalize_words.py wrote); none given"))
    if audio:
        import numpy as np
        import soundfile as sf
        y, sr = sf.read(audio, dtype="float32")
        y = y if y.ndim == 1 else y.mean(1)
        adur = len(y) / sr
        db = word_rms_db(y, sr, words)
        valid = [d for d in db if d is not None]
        p95 = float(np.percentile(valid, 95)) if valid else 0.0
        silent = [i for i, d in enumerate(db) if d is None or d < p95 - cfg["silent_word_db_below_p95"]]
        frac = len(silent) / n
        checks.append(_chk("on_silence", "fail" if frac > cfg["silent_word_fraction_fail"] else ("warn" if silent else "pass"),
                           f"{len(silent)}/{n} words sit on silence (> {cfg['silent_word_db_below_p95']} dB under the loudest words)",
                           words=[(words[i]["word"], words[i]["start"]) for i in silent[:10]]))
        past = last_end - adur
        checks.append(_chk("within_audio", "fail" if past > cfg["end_past_audio_tolerance_s"] else "pass", f"latest word end is {past:+.2f} s vs the audio end ({adur:.2f} s)"))
        counts["audio_seconds"] = round(adur, 2)
    status = max((c["status"] for c in checks), key=RANK.get)
    return {"status": status, "checks": checks, "counts": counts, "thresholds": THRESHOLDS_NOTE, "thresholds_interim": interim}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("words"); ap.add_argument("--audio"); ap.add_argument("--stage", choices=("raw", "source"), default="raw"); ap.add_argument("--report")
    ap.add_argument("--script"); ap.add_argument("--deviations"); ap.add_argument("--require-decisions", action="store_true")
    a = ap.parse_args(argv)
    try:
        env = load_envelope(a.words)
    except (OSError, ValueError) as e:
        print(f"unreadable: {e}", file=sys.stderr)
        return 2
    try:
        script = Path(a.script).read_text(encoding="utf-8").split() if a.script else None
        devs = json.loads(Path(a.deviations).read_text(encoding="utf-8")) if a.deviations else None
    except (OSError, ValueError) as e:
        print(f"unreadable: {e}", file=sys.stderr)
        return 2
    rep = check(env, a.audio, a.stage, script=script, deviations=devs, require_decisions=a.require_decisions)
    if a.report:
        Path(a.report).write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    for c in rep["checks"]:
        print(f"{c['status'].upper():5} {c['id']:20} {c['detail']}")
    print(f"ASR QA: {rep['status']}")
    print(f"interim thresholds (unmeasured first guesses, tune on real runs): {', '.join(rep.get('thresholds_interim') or [])}")
    return 1 if rep["status"] == "fail" else 0


if __name__ == "__main__":
    sys.exit(main())
