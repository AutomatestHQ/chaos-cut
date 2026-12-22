#!/usr/bin/env python3
"""caption_sync.py check|fix AUDIO.wav WORDS.json [--out FIXED.json]

Caption sync gate that needs no ground-truth labels. Finds every silence of at least house `captions.sync.pause_min_ms` in the CLEAN
voice (energy VAD), takes the FIRST word after each (the word whose start is the first one after the silence midpoint), and measures
word start - speech onset. `check` exits 1 when the median |error| or the worst |error| exceeds `captions.sync.pause_initial_*`, or
prints NOTE (exit 0) when the clip has fewer than `captions.sync.min_pauses` such pauses (then do the ear check).
`fix` moves those pause-initial word starts to the acoustic onset (- house lead) and keeps ends monotonic: raw Whisper starts of pause-initial words
were off by 0.2-0.7 s (measured, references/house/agy-anime-lessons.md), which `onset_snap.py` (+-80 ms window) cannot repair.
WORDS.json: [{w, s, e, ...}] or {"words": [{word, start, end, ...}]}; preserves the original JSON envelope, key style, and all extra per-word keys (lang, key, prob, src, timing_src)."""
import argparse, copy, json, os, sys
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../shared/scripts"))
import house_standards  # noqa: E402


def silences(y, sr, min_sil_s, rel_db=30.0):
    hop, win = int(0.010 * sr), int(0.025 * sr)
    if len(y) == 0 or hop <= 0 or win <= 0 or len(y) <= win:
        return []
    r = np.array([np.sqrt(np.mean(y[i:i + win] ** 2) + 1e-12) for i in range(0, len(y) - win, hop)])
    db = 20 * np.log10(r + 1e-9)
    sp = np.convolve((db > np.percentile(db, 95) - rel_db).astype(int), np.ones(5), "same") >= 3
    out, i, n = [], 0, len(sp)
    while i < n:
        if not sp[i]:
            j = i
            while j < n and not sp[j]:
                j += 1
            if (j - i) * 0.01 >= min_sil_s and i > 0 and j < n:
                out.append((i * 0.01, j * 0.01))
            i = j
        else:
            i += 1
    return out


def norm_words(data):
    ws = data["words"] if isinstance(data, dict) else data
    return [{"w": x.get("w", x.get("word")), "s": x.get("s", x.get("start")), "e": x.get("e", x.get("end"))} for x in ws]


def pause_initial(words, sils):
    """[(word_index, silence_end)] one per distinct post-pause word (last contiguous silence before word i wins)."""
    by_word = {}
    for a, b in sils:
        m = (a + b) / 2
        i = next((k for k, w in enumerate(words) if w["s"] > m), None)
        if i is not None:
            by_word[i] = b
    return sorted(by_word.items())


def errors(words, pairs):
    return [words[i]["s"] - b for i, b in pairs]


def fix(words, pairs, lead_s):
    """Move each pause-initial start onto the onset (minus lead); keep strict start < end and prev.end <= next.start."""
    min_dur = 0.02
    w = [dict(x) for x in words]
    if not w:
        return w
    for i, b in pairs:
        ns = round(max(b - lead_s, 0.0), 3)
        w[i]["s"] = ns
        w[i]["e"] = round(max(w[i]["e"], ns + min_dur), 3)
    w[0]["s"] = round(max(w[0]["s"], 0.0), 3)
    w[0]["e"] = round(max(w[0]["e"], w[0]["s"] + min_dur), 3)
    # Forward pass ensures every word starts >= prev_start + min_dur so prev_end never collapses to 0.
    for k in range(1, len(w)):
        min_next_s = round(w[k - 1]["s"] + min_dur, 3)
        if w[k]["s"] < min_next_s:
            w[k]["s"] = min_next_s
        if w[k - 1]["e"] > w[k]["s"]:
            w[k - 1]["e"] = round(w[k]["s"], 3)
        w[k]["e"] = round(max(w[k]["e"], w[k]["s"] + min_dur), 3)
    return w


def fix_preserve(data, pairs, lead_s):
    """Apply `fix()` while preserving the original JSON envelope (dict or list), key names (word/start/end vs w/s/e),
    and all extra per-word metadata keys (lang, key, prob, src, timing_src, etc.)."""
    raw_ws = data["words"] if isinstance(data, dict) else data
    fixed_norm = fix(norm_words(data), pairs, lead_s)
    out_ws = []
    for orig, fn in zip(raw_ws, fixed_norm):
        item = copy.deepcopy(orig)
        s_key = "start" if "start" in item else "s"
        e_key = "end" if "end" in item else "e"
        item[s_key] = fn["s"]
        item[e_key] = fn["e"]
        out_ws.append(item)
    if isinstance(data, dict):
        out = copy.deepcopy(data)
        out["words"] = out_ws
        return out
    return out_ws


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("check", "fix")); ap.add_argument("audio"); ap.add_argument("words"); ap.add_argument("--out")
    a = ap.parse_args(argv)
    import soundfile as sf
    y, sr = sf.read(a.audio, dtype="float32")
    y = y if y.ndim == 1 else y.mean(1)
    with open(a.words, encoding="utf-8") as fh:
        raw_data = json.load(fh)
    words = norm_words(raw_data)
    cfg = house_standards.get("captions.sync")
    pairs = pause_initial(words, silences(y, sr, cfg["pause_min_ms"] / 1000))
    err = np.array(errors(words, pairs)) * 1000
    if a.mode == "fix":
        if not a.out:
            print("error: fix needs --out", file=sys.stderr); return 2
        fixed_data = fix_preserve(raw_data, pairs, cfg["fix_lead_ms"] / 1000)
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(fixed_data, fh, ensure_ascii=False, indent=1)
        print(f"fixed {len(pairs)} pause-initial word start(s)")
        return 0
    if len(err) < cfg["min_pauses"]:
        print(f"NOTE only {len(err)} usable pause(s) (< {cfg['min_pauses']}): sync not measurable here, do the ear check")
        return 0
    med, worst = float(np.median(np.abs(err))), float(np.abs(err).max())
    print(json.dumps({"pauses": len(err), "median_abs_ms": round(med), "max_abs_ms": round(worst), "median_signed_ms": round(float(np.median(err)))}))
    ok = med <= cfg["pause_initial_median_abs_ms_max"] and worst <= cfg["pause_initial_max_abs_ms"]
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
