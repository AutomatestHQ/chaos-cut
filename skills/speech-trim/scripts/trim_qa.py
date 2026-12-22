#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Step Q1: mechanical QA of a speech-trim render (thresholds: shared/house-standards.json speech_trim.qa).
Usage: trim_qa.py --edl data/edl.json --out-audio audio/voice_trim.wav [--video work/aroll_trim.mp4]
                  [--words-edited remotion/public/data/words.json] [--report data/trim_qa.json] [--only CHECK,...]
Checks: no_cut_in_word, no_click, noise_floor, pause_range, intentional_pauses, residual_fillers, av_sync, captions_remapped.
Exit 0 = every run check passed; 1 = a failure (listed); 2 = bad input."""
import argparse, json, subprocess, sys
from pathlib import Path
import numpy as np
import soundfile as sf
sys.path.insert(0, str(Path(__file__).resolve().parent))
import trimlib as T

def kept_words(edl):
    rem = T.removals(edl)
    return [w for w in edl["words"] if not any(a - 1e-6 <= w["on"] and w["off"] <= b + 1e-6 for a, b in rem)]

def to_out(edl, t):
    acc = 0.0
    for s in T.segments_from_decisions(edl):
        if s["srcStart"] - 1e-6 <= t <= s["srcEnd"] + 1e-6:
            return acc + t - s["srcStart"]
        acc += s["outDur"]
    return None

def run(edl, y, sr, Q, video=None, words_edited=None, only=None):
    res = {}
    mono = T.to_mono(y)
    joints, acc = [], 0.0
    segs = T.segments_from_decisions(edl)
    for s in segs[:-1]:
        acc += s["outDur"]; joints.append(acc)
    def want(k): return not only or k in only
    if want("no_cut_in_word"):
        g = Q["word_edge_tolerance_s"]; bad = []
        for a, b in T.removals(edl):
            for t in (a, b):
                for w in edl["words"]:
                    if w["on"] + g < t < w["off"] - g:
                        bad.append({"t": round(t, 3), "word": w["word"]})
        res["no_cut_in_word"] = {"pass": not bad, "bad": bad[:10]}
    if want("no_click"):
        d = np.abs(np.diff(mono)); worst = 0.0; w2, w50 = int(0.002 * sr), int(0.05 * sr)
        for j in joints:
            i = int(round(j * sr))
            near = d[max(0, i - w2):i + w2]
            ref = np.concatenate([d[max(0, i - w50):max(0, i - w2)], d[i + w2:i + w50]])
            if near.size and ref.size:
                worst = max(worst, float(near.max() / (np.percentile(ref, 99) + 1e-9)))
        res["no_click"] = {"pass": worst <= Q["click_ratio_max"], "worst_ratio": round(worst, 2), "joints": len(joints)}
    if want("noise_floor"):
        env = T.envelope_db(mono, sr, 0.01, 0.02); hop = 0.01; worst = 0.0
        src_floor = edl["noise_floor_db"]
        for j in joints:   # joints sit inside pauses: compare the room tone just before and just after
            k, n = int(j / hop), max(2, int(Q["floor_window_s"] / hop))
            A, B = env[max(0, k - n):max(0, k - 1)], env[k + 2:k + 1 + n]
            if A.size >= 2 and B.size >= 2:
                worst = max(worst, abs(float(np.median(A) - np.median(B))))
        hole_report = T.detect_pause_holes(mono, sr, floor_db=src_floor, hole_below_floor_db=Q["hole_below_floor_db"], hop_s=hop, win_s=0.02)
        holes = hole_report["holes_s"]
        res["noise_floor"] = {
            "pass": worst <= Q["floor_jump_db_max"] and holes <= Q["hole_s_max"],
            "worst_jump_db": round(worst, 2),
            "holes_s": round(holes, 3),
            "worst_hole_jump_db": hole_report["worst_jump_db"],
            "holes": hole_report["holes"],
        }
    kw = kept_words(edl)
    P = edl["params"]
    if want("pause_range") or want("intentional_pauses"):
        keeps = [d for d in edl["decisions"] if d["kind"] == "keep"]
        long_bad, tight_bad = [], []
        for w1, w2 in zip(kw, kw[1:]):
            o1, o2 = to_out(edl, w1["off"]), to_out(edl, w2["on"])
            if o1 is None or o2 is None: continue
            gap, src_gap = o2 - o1, w2["on"] - w1["off"]
            intentional = any(k["t0"] <= w1["off"] + 1e-3 and w2["on"] <= k["t1"] + 1e-3 for k in keeps)
            cap = P["dramatic_max_s"] if intentional or T.pause_class(w1["word"]) == "dramatic" else max(P["pause_trigger_s"], P["sentence_target_s"], P["comma_target_s"])
            if gap > cap + Q["pause_tolerance_s"]: long_bad.append({"after": w1["word"], "gap_s": round(gap, 3), "cap_s": cap})
            if gap < min(src_gap, Q["min_gap_s"]) - Q["pause_tolerance_s"]: tight_bad.append({"after": w1["word"], "gap_s": round(gap, 3)})
        if want("pause_range"):
            res["pause_range"] = {"pass": not long_bad and not tight_bad, "too_long": long_bad[:10], "too_tight": tight_bad[:10]}
        if want("intentional_pauses"):
            rem = T.removals(edl)
            hit = [k["id"] for k in keeps if any(a < k["t1"] - 1e-3 and b > k["t0"] + 1e-3 for a, b in rem)]
            res["intentional_pauses"] = {"pass": not hit, "kept": len(keeps), "cut_into": hit}
    if want("residual_fillers"):
        human = [(d["cut0"], d["cut1"]) for d in edl["decisions"] if d["status"] == "rejected" and d.get("review") == "human" and "cut0" in d]
        left = [w["word"] for w in kw if T.filler_kind(w["word"]) == "hard" and not any(a <= w["on"] and w["off"] <= b for a, b in human)]
        res["residual_fillers"] = {"pass": len(left) <= Q["residual_hard_fillers_max"], "hard_left": left[:10]}
    if video and want("av_sync"):
        fps = edl["fps"]
        nf = int(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries", "stream=nb_read_frames",
                                 "-of", "csv=p=0", video], capture_output=True, text=True, timeout=180).stdout.strip())
        off = abs(nf / fps - len(mono) / sr) * fps
        grid = all(abs(v * fps - round(v * fps)) < 1e-3 for s in segs for v in (s["srcStart"], s["srcEnd"]))
        res["av_sync"] = {"pass": off < Q["av_sync_max_frames"] and grid, "offset_frames": round(off, 3), "frame_grid": grid}
    if words_edited and want("captions_remapped"):
        we = json.loads(Path(words_edited).read_text(encoding="utf-8"))
        ws = we.get("words", []) if isinstance(we, dict) else we
        mono_ok = all(float(a.get("end", a.get("e"))) <= float(b.get("start", b.get("s"))) + 1e-6 for a, b in zip(ws, ws[1:]))
        last = float(ws[-1].get("end", ws[-1].get("e"))) if ws else 0.0
        ok = isinstance(we, dict) and we.get("timeline") == "edited" and mono_ok and last <= len(mono) / sr + 0.05 and len(ws) == len(kw)
        res["captions_remapped"] = {"pass": ok, "words": len(ws), "kept_words": len(kw), "monotonic": mono_ok}
    return res

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--edl", required=True); ap.add_argument("--out-audio", required=True); ap.add_argument("--video")
    ap.add_argument("--words-edited"); ap.add_argument("--report"); ap.add_argument("--only")
    a = ap.parse_args()
    edl = json.loads(Path(a.edl).read_text(encoding="utf-8"))
    y, sr = sf.read(a.out_audio, always_2d=False)
    res = run(edl, y, sr, T.house()["qa"], a.video, a.words_edited, set(a.only.split(",")) if a.only else None)
    out = {"status": "pass" if all(v["pass"] for v in res.values()) else "fail", "checks": res}
    if a.report: Path(a.report).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False))
    sys.exit(0 if out["status"] == "pass" else 1)
