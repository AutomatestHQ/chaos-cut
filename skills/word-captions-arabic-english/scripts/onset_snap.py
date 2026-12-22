#!/usr/bin/env python3
"""Energy-based onset snapping of word starts. ASR word starts are often 50-150 ms late/early; snap each start to the steepest
level rise (a real syllable onset) found within +/-WINDOW of the current start, measured on the CLEAN voice.
Usage: onset_snap.py --audio voice_clean.wav --words words.source.json --out words.snapped.json --report onset_snap_report.json
                     [--window 0.06] [--rise-db 6.0] [--keep-first]
Recommended --window: 0.06 (60 ms) when chained after CTC forced alignment (`ctc_align.py`), or 0.08 (80 ms, default) when snapping raw Whisper starts directly.
Input words json: {"words":[{"word","start","end",...}]} on the SAME timeline as the audio (the source timeline, before edit remapping).
Algorithm: 15 ms RMS windows at 5 ms hop -> dB -> 3-tap smooth; candidate = rise >= RISE dB within 40 ms that follows a local dip
(>= 3 dB below the preceding peak); onset = first frame crossing 25% of the rise. Neighbouring ends are pulled to the new start when they were contiguous.
REPORT (print it in your QA summary): snapped N/total, |shift| median/p90/max in ms. NOTE: those are SHIFTS applied, not proof of accuracy.
Words with no clear onset (soft/voiced-continuation starts) stay at their input timing (CTC or ASR): say so, do not claim +/-50 ms for them.
Post-fixes done here (they used to be a per-episode script):
 - EXTRA KEYS (emphasis key/colour, lang...) are kept: every word's non-timing keys are re-attached from the input by index and the script fails if one went missing.
 - COLLISIONS: two neighbours snapped onto the same onset (start gap <= 60 ms, zero-length word) -> BOTH revert to their pre-snap starts (which one jumped is ambiguous). --no-revert-collisions to disable.
 - PAUSES: a word end that runs across a detected pause (>= --clamp-pauses s of near-silence starting inside the word) is clamped to pause start + 60 ms, so the active-word highlight does not hang through pauses. 0 disables.
 - OVERLAP: a collision revert can leave the previous word's end past the reverted start. After every post-fix, clamp any end that is > the next start, then ASSERT every end <= the next start (and starts are strictly increasing). The script exits non-zero if the assertion fails.
(Reference Shorts: 28/58 and 47/88 words snapped.)"""
import argparse, json
import numpy as np, soundfile as sf
from scipy.ndimage import uniform_filter1d

ap = argparse.ArgumentParser()
ap.add_argument("--audio", required=True); ap.add_argument("--words", required=True); ap.add_argument("--out", required=True)
ap.add_argument("--report", required=True); ap.add_argument("--window", type=float, default=0.08,
                help="search half-window in seconds (use 0.06 after CTC forced alignment, 0.08 without CTC)")
ap.add_argument("--rise-db", type=float, default=6.0); ap.add_argument("--keep-first", action="store_true",
                help="leave token 0 untouched (e.g. a hand-snapped greeting that is sped up in the edit)")
ap.add_argument("--no-revert-collisions", action="store_true"); ap.add_argument("--clamp-pauses", type=float, default=0.25)
ap.add_argument("--trim-silence", action=argparse.BooleanOptionalAction, default=True,
                help="trim leading/trailing silence on phrase-boundary words before local onset snapping")
a = ap.parse_args()
W, RISE = a.window, a.rise_db
x, sr = sf.read(a.audio, always_2d=True); x = x.mean(1)
hop = int(0.005 * sr); win = int(0.015 * sr)
e = np.array([np.sqrt(np.mean(x[i:i + win] ** 2)) for i in range(0, max(0, len(x) - win), hop)])
if len(e) == 0:
    raise SystemExit("Audio shorter than 15 ms window; cannot compute onset energy.")
db = uniform_filter1d(20 * np.log10(e + 1e-7), 3); d40 = 8   # 40 ms in 5 ms hops
speech_thr = float(np.percentile(db, 90) - 24.0)

def onset(t0):
    lo, hi = max(0, int((t0 - W) / 0.005)), min(len(db) - d40 - 1, int((t0 + W) / 0.005))
    best = None
    for i in range(lo, hi):
        rise = db[i + d40] - db[i]
        if (rise >= RISE and db[i] <= db[max(0, i - 10):i + 1].min() + 1.5
                and db[max(0, i - 12):i + 1].max() - db[i] >= 3.0 and (best is None or rise > best[0])):
            best = (rise, i)
    if best is None: return None
    i = best[1]; foot, top = db[i], db[i + d40]; j = i
    while j < i + d40 and db[j] < foot + 0.25 * (top - foot): j += 1
    return j * 0.005

with open(a.words, encoding="utf-8") as fh:
    src = json.load(fh)
words = src["words"]; rep = []
orig_words = [dict(w) for w in words]; TIMING = ("word", "start", "end")
orig_starts = [w["start"] for w in words]
fixes = []
if a.trim_silence:
    for k, w in enumerate(words):
        if a.keep_first and k == 0:
            continue
        i0 = max(0, min(len(db) - 1, int(round(w["start"] / 0.005))))
        i1 = max(i0 + 1, min(len(db), int(round(min(w["end"] - 0.03, w["start"] + 1.5) / 0.005))))
        if db[i0] < speech_thr and i1 > i0:
            voiced = np.flatnonzero(db[i0:i1] >= speech_thr)
            if voiced.size > 0:
                new_i = max(i0, int(i0 + voiced[0] - 3))
                new_t = round(new_i * 0.005, 3)
                if new_t > w["start"] + 0.02 and new_t < w["end"] - 0.03:
                    fixes.append(f'trim_lead_silence {w["word"]} {w["start"]}->{new_t}')
                    w["start"] = new_t
        e0 = max(0, min(len(db) - 1, int(round((w["start"] + 0.03) / 0.005))))
        e1 = max(e0 + 1, min(len(db), int(round(w["end"] / 0.005))))
        if e1 > e0 and db[e1 - 1] < speech_thr - 4.0:
            voiced_end = np.flatnonzero(db[e0:e1] >= speech_thr - 4.0)
            if voiced_end.size > 0:
                last_v = round((e0 + int(voiced_end[-1])) * 0.005 + 0.06, 3)
                if w["start"] + 0.04 <= last_v < w["end"] - 0.08:
                    fixes.append(f'trim_trail_silence {w["word"]} {w["end"]}->{last_v}')
                    w["end"] = last_v
for k, w in enumerate(words):
    o = onset(w["start"]); rep.append({"word": w["word"], "orig": orig_starts[k], "onset": None if o is None else round(o, 3)})
    if o is not None and not (a.keep_first and k == 0): w["start"] = round(o, 3)
for k in range(1, len(words)):                       # keep tokens monotonic
    p, w = words[k - 1], words[k]
    if abs(p["end"] - orig_starts[k]) < 0.06 or p["end"] > w["start"]: p["end"] = w["start"]
    if w["end"] <= w["start"] + 0.04: w["end"] = round(w["start"] + 0.04, 3)
if not a.no_revert_collisions:
    for k in range(1, len(words)):
        if (words[k]["start"] <= words[k - 1]["start"] + 0.06
                and orig_words[k]["start"] - orig_words[k - 1]["start"] > words[k]["start"] - words[k - 1]["start"] + 1e-6):
            fixes.append(f'collision {words[k-1]["word"]}/{words[k]["word"]}: reverted to {orig_words[k-1]["start"]}/{orig_words[k]["start"]}')
            for j in (k - 1, k): words[j]["start"] = orig_words[j]["start"]
            words[k - 1]["end"] = min(words[k - 1]["end"], words[k]["start"])
if a.clamp_pauses > 0:
    quiet = db < np.percentile(db, 95) - 38; i = 0                      # near-silence frames relative to speech level
    while i < len(quiet):
        if quiet[i]:
            j = i
            while j < len(quiet) and quiet[j]: j += 1
            if (j - i) * 0.005 >= a.clamp_pauses:
                p0 = i * 0.005
                for w in words:
                    if w["start"] + 0.1 < p0 < w["end"] and round(p0 + 0.06, 3) < w["end"]:
                        fixes.append(f'clamp {w["word"]} end {w["end"]} -> {round(p0 + 0.06, 3)}'); w["end"] = round(p0 + 0.06, 3)
            i = j
        else: i += 1
for w in words:
    if w["end"] < w["start"] + 0.03: w["end"] = round(w["start"] + 0.03, 3)
for k in range(1, len(words)):
    if words[k - 1]["end"] > words[k]["start"]:
        fixes.append(f'overlap {words[k-1]["word"]} end {words[k-1]["end"]} -> {words[k]["start"]} (before {words[k]["word"]})')
        words[k - 1]["end"] = words[k]["start"]
    # do not re-apply the 30 ms min length here: it would recreate the overlap when two starts are closer than 30 ms
for k in range(1, len(words)):
    assert words[k]["start"] >= words[k - 1]["start"], (k, words[k - 1], words[k])
    assert words[k - 1]["end"] <= words[k]["start"], (k, words[k - 1]["word"], words[k - 1]["end"], words[k]["word"], words[k]["start"])
    assert words[k]["end"] >= words[k]["start"], (k, words[k])
for k, (o, w) in enumerate(zip(orig_words, words)):
    for key, v in o.items():
        if key not in TIMING and key not in w: w[key] = v                # keep emphasis key/colour/lang through the re-timing
        assert key in w, (k, key)
for k, w in enumerate(words): rep[k]["new"] = w["start"]
with open(a.out, "w", encoding="utf-8") as fh:
    json.dump({**src, "words": words, "snap": f"energy onset, +/-{W*1000:.0f} ms window", "postfix": fixes}, fh, ensure_ascii=False, indent=1)
sh = np.array([r["new"] - r["orig"] for r in rep if r["onset"] is not None]) * 1000
st = dict(snapped=int(len(sh)), total=len(rep), unsnapped=len(rep) - int(len(sh)))
if len(sh): st.update(shift_ms_median_abs=float(np.median(np.abs(sh))), shift_ms_p90_abs=float(np.percentile(np.abs(sh), 90)), shift_ms_max_abs=float(np.abs(sh).max()))
st["postfix"] = fixes
with open(a.report, "w", encoding="utf-8") as fh:
    json.dump({**st, "tokens": rep}, fh, ensure_ascii=False, indent=1)
print(len(fixes), "post-fixes:", "; ".join(fixes) if fixes else "none")
print("snapped %d/%d" % (st["snapped"], st["total"]), ("|shift| ms median %.0f p90 %.0f max %.0f" % (st["shift_ms_median_abs"], st["shift_ms_p90_abs"], st["shift_ms_max_abs"])) if len(sh) else "no onsets found")
