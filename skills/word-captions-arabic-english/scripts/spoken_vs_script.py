#!/usr/bin/env python3
"""spoken_vs_script.py SCRIPT.txt WORDS.json [--out report.json]

Lists every place where the ASR words (what was actually said) differ from the approved script, with timestamps, so a human can
decide per place: SPOKEN wins (the speaker ad-libbed) or SCRIPT wins (ASR misheard). Exit 0 = compared (also when they differ), 1 = they differ and --fail-on-diff was given, 2 = unreadable or malformed input
(an error line says which word is wrong; 1 is never used for a crash). WORDS.json is the canonical envelope or a list of [{word,start,end}] / [{w,s,e}]
(the long key wins when both exist, as in transcription/scripts/words_schema.py). Comparison folds Arabic diacritics/alef variants and Latin case and ignores punctuation."""
import argparse, difflib, json, math, re, sys, unicodedata

_DIA = re.compile(r"[\u064B-\u0655\u0640]")
_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي"})


def fold(w):
    w = _DIA.sub("", unicodedata.normalize("NFKD", w)).translate(_FOLD).lower()
    return re.sub(r"[^\w']", "", w, flags=re.U)


class InputError(ValueError):
    """Malformed input: reported as one error line, exit 2."""


def load_words(path):
    """Accept the canonical envelope ({words: [{word,start,end}]}, what transcribe_words.py and skills/transcription write) and the legacy list of {w,s,e}."""
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, dict):
        if not isinstance(data.get("words"), list):
            raise InputError("word file is an object without a 'words' list")
        data = data["words"]
    if not isinstance(data, list) or not data:
        raise InputError("word file has no words (a list of word objects is needed)")
    out = []
    for i, x in enumerate(data):
        if not isinstance(x, dict):
            raise InputError(f"word[{i}] is a {type(x).__name__}, not an object with word/start/end (or w/s/e)")
        w, s, e = x.get("word", x.get("w")), x.get("start", x.get("s")), x.get("end", x.get("e"))      # long key first, like words_schema
        if not isinstance(w, str) or not w.strip():
            raise InputError(f"word[{i}] has no text (word or w)")
        for k, v in (("start", s), ("end", e)):
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
                raise InputError(f"word[{i}] {w!r}: {k} is not a finite number ({v!r})")
        out.append({**x, "w": w, "s": s, "e": e})
    return out


def deviations(script_words, asr_words):
    """Returns [{kind: replace|insert|delete, script, asr, t0, t1}] with times from the ASR words (t of the neighbour for deletes)."""
    a = [fold(w) for w in script_words]
    b = [fold(w["w"]) for w in asr_words]
    out = []
    for tag, i0, i1, j0, j1 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if j1 > j0:
            t0, t1 = asr_words[j0]["s"], asr_words[j1 - 1]["e"]
        else:
            k = min(max(j0 - 1, 0), len(asr_words) - 1)
            t0 = t1 = asr_words[k]["e"] if asr_words else 0.0
        out.append({"kind": tag, "script": " ".join(script_words[i0:i1]), "asr": " ".join(w["w"] for w in asr_words[j0:j1]),
                    "t0": round(t0, 3), "t1": round(t1, 3)})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("script"); ap.add_argument("words"); ap.add_argument("--out"); ap.add_argument("--fail-on-diff", action="store_true")
    a = ap.parse_args(argv)
    try:
        with open(a.script, encoding="utf-8") as fh:
            script = fh.read().split()
        if not script:
            raise InputError("the script file has no words")
        words = load_words(a.words)
    except (OSError, ValueError) as e:       # InputError and json.JSONDecodeError are ValueErrors
        print(f"error: {e}", file=sys.stderr)
        return 2
    dev = deviations(script, words)
    rep = {"script_words": len(script), "asr_words": len(words), "deviations": dev}
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(rep, fh, ensure_ascii=False, indent=1)
    for d in dev:
        print(f"t={d['t0']:.2f}-{d['t1']:.2f} {d['kind']:8} script={d['script']!r} spoken={d['asr']!r}")
    print(f"{len(dev)} deviation(s)")
    return 1 if (dev and a.fail_on_diff) else 0


if __name__ == "__main__":
    sys.exit(main())
