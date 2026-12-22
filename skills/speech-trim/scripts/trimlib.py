#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""speech-trim core: word timestamps + audio energy -> edit decision list (EDL) -> sample/frame-accurate render.

The EDL is the single source of truth (schema video-producer/speech-trim-edl/v1). Its "segments" list keeps the
house EDL shape ({id, srcStart, srcEnd, speed, outDur}) so aroll-edit-conform/build_edit.py and
word-captions-arabic-english/remap_timeline.py read it unchanged. "decisions" records every removal with its
reasons (pause / filler / retake / mistake) and every kept intentional pause. Numbers: shared/house-standards.json
key speech_trim (copied into PROFILES/COMMON below; tests check they match)."""
from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from pathlib import Path

import numpy as np

SCHEMA = "video-producer/speech-trim-edl/v1"
REPO = Path(__file__).resolve().parents[3]

def house() -> dict:
    return json.loads((REPO / "shared/house-standards.json").read_text(encoding="utf-8"))["speech_trim"]

# ---------------------------------------------------------------- text
_AR_DIAC = re.compile("[\u064B-\u065F\u0670\u0640]")
_PUNCT = re.compile(r"[^\w\u0600-\u06FF'-]+", re.UNICODE)
HARD_EN = re.compile(r"^(?:u+[hm]+|e+r+m*|a+h+|h+m+|m{2,}|mhm+|uh-?huh)$")
HARD_AR = re.compile(r"^(?:[\u0627\u0621]{2,}|[\u0627\u0621\u0647]*\u0645{2,}|[\u0627\u0621]{2,}\u0645+)$")
SOFT_EN = {"like", "so", "basically", "actually", "well", "okay", "right"}
SOFT_EN_BIGRAMS = {("you", "know"), ("i", "mean")}
# Egyptian Arabic discourse markers, normalised (alef forms -> ا, ى -> ي, ة -> ه)
SOFT_AR = {"يعني", "بص", "طب", "طيب", "كده", "ايه", "بقي", "اه", "خلاص", "فا"}
SENT_END = re.compile(r"[.!?\u061F\u2026]+[\"')\]]*$")
DRAMATIC = re.compile(r"(\?|!|\u061F|\u2026|\.\.\.)[\"')\]]*$")
COMMA = re.compile(r"[,\u060C;:\u061B][\"')\]]*$")

def norm(tok: str) -> str:
    t = unicodedata.normalize("NFKC", tok).lower()
    t = _AR_DIAC.sub("", t)
    t = t.translate(str.maketrans({"\u0623": "\u0627", "\u0625": "\u0627", "\u0622": "\u0627\u0627", "\u0671": "\u0627",
                                   "\u0649": "\u064A", "\u0629": "\u0647"}))
    t = _PUNCT.sub("", t).strip("-'")
    return t

def filler_kind(tok: str) -> str | None:
    n = norm(tok)
    if not n:
        return None
    if HARD_EN.match(n) or HARD_AR.match(n):
        return "hard"
    if n in SOFT_EN or n in SOFT_AR:
        return "soft"
    return None

def pause_class(prev_tok: str) -> str:
    t = prev_tok.strip()
    if DRAMATIC.search(t):
        return "dramatic"
    if SENT_END.search(t):
        return "sentence"
    if COMMA.search(t):
        return "comma"
    return "hesitation"

def load_words(path: str | Path) -> list[dict]:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    ws = d["words"] if isinstance(d, dict) else d
    out = []
    for w in ws:
        tok = w.get("word", w.get("w", ""))
        s, e = float(w.get("start", w.get("s"))), float(w.get("end", w.get("e")))
        if tok.strip() and e > s:
            out.append({"word": tok, "start": s, "end": e})
    out.sort(key=lambda w: w["start"])
    return out

# ---------------------------------------------------------------- audio analysis
def to_mono(x: np.ndarray) -> np.ndarray:
    return x.mean(axis=1) if x.ndim == 2 else x

def envelope_db(mono: np.ndarray, sr: int, hop_s: float = 0.005, win_s: float = 0.02) -> np.ndarray:
    hop, win = max(1, int(sr * hop_s)), max(2, int(sr * win_s))
    pad = np.pad(mono.astype(np.float64), (win // 2, win // 2))
    c = np.concatenate([[0.0], np.cumsum(pad * pad)])
    idx = np.arange(0, len(mono), hop)
    e = (c[idx + win] - c[idx]) / win
    return 10 * np.log10(e + 1e-12)

def noise_floor_db(env: np.ndarray) -> float:
    v = env[env > -115]
    return float(np.percentile(v, 10)) if v.size else -120.0

def flatness(mono: np.ndarray, sr: int, t0: float, t1: float) -> float:
    seg = mono[int(t0 * sr):int(t1 * sr)]
    if seg.size < 256:
        return 1.0
    spec = np.abs(np.fft.rfft(seg * np.hanning(seg.size))) + 1e-12
    return float(np.exp(np.mean(np.log(spec))) / np.mean(spec))

def refine_edges(words: list[dict], env: np.ndarray, hop: float, thr: float, look_s: float = 0.25) -> None:
    """Whisper word edges drift 0.1-0.4 s around fillers (sablate 2026): move each edge onto the energy contour,
    never past the neighbour word."""
    n = len(env)
    for i, w in enumerate(words):
        lo = words[i - 1]["end"] if i else 0.0
        hi = words[i + 1]["start"] if i + 1 < len(words) else n * hop
        a, b = int(w["start"] / hop), int(w["end"] / hop)
        lim = max(int(lo / hop), a - int(look_s / hop))
        while a - 1 > lim and env[a - 1] > thr:
            a -= 1
        limb = min(int(hi / hop), b + int(look_s / hop), n - 1)
        while b + 1 < limb and env[b + 1] > thr:
            b += 1
        w["on"], w["off"] = max(lo, a * hop), min(hi, (b + 1) * hop)

def quietest_window(env: np.ndarray, hop: float, words: list[dict], length_s: float, min_db: float = -110.0) -> tuple[float, float] | None:
    """quietest stretch outside words that is real room tone (no digital-silence or gated frames below min_db)."""
    n = int(length_s / hop)
    mask = env > min_db
    for w in words:
        mask[max(0, int(w.get("on", w["start"]) / hop) - 4):int(w.get("off", w["end"]) / hop) + 4] = False
    best = None
    for i in range(0, len(env) - n, max(1, n // 4)):
        if mask[i:i + n].all():
            m = float(np.mean(env[i:i + n]))
            if best is None or m < best[0]:
                best = (m, i)
    return None if best is None else (best[1] * hop, (best[1] + n) * hop)

# ---------------------------------------------------------------- proposal
def _span_silences(t0, t1, cuts):
    """silence sub-intervals of [t0,t1] after removing cut word spans."""
    out, cur = [], t0
    for a, b in sorted(cuts):
        if a > cur:
            out.append((cur, a))
        cur = max(cur, b)
    if t1 > cur:
        out.append((cur, t1))
    return out

def _did(kind, t0, t1, text):
    return f"{kind[:3]}@{t0:.2f}-" + hashlib.sha1(f"{kind}|{text}".encode()).hexdigest()[:6]

def propose(words: list[dict], mono: np.ndarray, sr: int, profile: str, fps: float | None = None,
            deviations: list[dict] | None = None) -> dict:
    H = house()
    P = {**H["common"], **H["profiles"][profile]}
    hop = 0.005
    env = envelope_db(mono, sr, hop)
    floor = noise_floor_db(env)
    thr = floor + P["speech_above_floor_db"]
    words = [dict(w) for w in words]
    refine_edges(words, env, hop, thr)
    dur = len(mono) / sr
    n = len(words)
    toks = [norm(w["word"]) for w in words]
    cut = {}          # word index -> (reason, status, detail)
    # 1. fillers
    for i, w in enumerate(words):
        k = filler_kind(w["word"])
        if k is None and i + 1 < n and (toks[i], toks[i + 1]) in SOFT_EN_BIGRAMS:
            k = "soft2"
        if k == "hard":
            cut[i] = ("filler", "proposed", f"hard filler '{w['word']}'")
        elif k in ("soft", "soft2"):
            j = i + 1 if k == "soft2" else i
            gb = w["on"] - (words[i - 1]["off"] if i else 0.0)
            ga = (words[j + 1]["on"] if j + 1 < n else dur) - words[j]["off"]
            rep = i + 1 < n and toks[i + 1] == toks[i]
            iso = gb >= P["soft_filler_isolation_s"] and ga >= P["soft_filler_isolation_s"]
            st = "proposed" if (iso or rep) else "suggested"
            for q in range(i, j + 1):
                cut.setdefault(q, ("filler", st, f"discourse marker '{w['word']}'" + (" isolated by pauses" if iso else " repeated" if rep else " inside a phrase (review)")))
    # 2. cut-off words and stutters
    for i, w in enumerate(words):
        if w["word"].strip().endswith(("-", "\u2014")):
            cut.setdefault(i, ("mistake", "proposed", f"cut-off word '{w['word']}'"))
        elif i + 1 < n and toks[i] and toks[i] == toks[i + 1] and words[i + 1]["on"] - w["off"] < P["retake_window_s"]:
            d1, d2 = w["off"] - w["on"], words[i + 1]["off"] - words[i + 1]["on"]
            st = "proposed" if d1 < P["stutter_trunc_ratio"] * d2 else "suggested"
            cut.setdefault(i, ("retake", st, f"repeated word '{w['word']}'" + ("" if st == "proposed" else " (may be emphasis or Arabic reduplication: review)")))
    # 3. retakes: phrase P followed by phrase Q that restarts with P's opening words -> keep the last take
    bounds, start = [], 0
    for i in range(n):
        gap = (words[i + 1]["on"] - words[i]["off"]) if i + 1 < n else 99
        if i + 1 == n or gap >= P["phrase_gap_s"] or SENT_END.search(words[i]["word"]):
            bounds.append((start, i)); start = i + 1
    for (a1, b1), (a2, b2) in zip(bounds, bounds[1:]):
        p = [toks[k] for k in range(a1, b1 + 1) if k not in cut]
        q = [toks[k] for k in range(a2, b2 + 1) if k not in cut]
        if not p or not q or words[a2]["on"] - words[b1]["off"] > P["retake_window_s"]:
            continue
        k = 0
        while k < min(len(p), len(q)) and p[k] == q[k]:
            k += 1
        need = min(P["retake_min_prefix_words"], len(p))
        if k >= need and (len(q) >= len(p) or k == len(p)):
            for m in range(a1, b1 + 1):
                cut[m] = ("retake", "proposed", f"earlier take of '{' '.join(q[:max(k,1)])}...' (kept the last take)")
    # 4. mistakes from the transcription skill's deviations (decision drop)
    extra = []
    for d in deviations or []:
        if d.get("decision") == "drop":
            for i, w in enumerate(words):
                if w["start"] >= d["t0"] - 0.02 and w["end"] <= d["t1"] + 0.02:
                    cut[i] = ("mistake", "proposed", f"deviation {d.get('id')} dropped")
    # 5. per gap between kept words: one removal combining cut words + pause shortening
    kept = [i for i in range(n) if not (i in cut and cut[i][1] == "proposed")]
    decisions = []
    def add_removal(lo, hi, A_off, B_on, inner, cls, reasons, status, detail, text, joint_xfade):
        sil = _span_silences(A_off, B_on, [(words[i]["on"], words[i]["off"]) for i in inner])
        silence = sum(b - a for a, b in sil)
        target = {"hesitation": P["pause_target_s"], "comma": P["comma_target_s"], "sentence": P["sentence_target_s"],
                  "dramatic": P["dramatic_max_s"], "lead": P["lead_keep_s"], "trail": P["trail_keep_s"]}[cls]
        desired = min(silence, target)
        if not inner and silence <= max(target, P["pause_trigger_s"] if cls == "hesitation" else target):
            if cls == "dramatic" and silence > P["pause_trigger_s"]:
                decisions.append({"id": _did("keep", A_off, B_on, text), "kind": "keep", "reasons": ["intentional_pause"],
                                  "class": cls, "t0": round(A_off, 3), "t1": round(B_on, 3), "kept_s": round(silence, 3),
                                  "status": "proposed", "detail": f"{cls} pause kept whole ({silence:.2f} s <= {target} s)", "text": text})
            return
        if cls == "lead":
            tail, head = 0.0, desired
        elif cls == "trail":
            tail, head = desired, 0.0
        else:
            tail = min(desired * P["tail_share"], sil[0][1] - sil[0][0])
            head = min(desired - tail, sil[-1][1] - sil[-1][0])
            tail = min(desired - head, sil[0][1] - sil[0][0])
        c0 = (sil[0][0] + tail) if sil else A_off
        c1 = (sil[-1][1] - head) if sil else B_on
        r0 = (sil[0][0] + min(P["tail_guard_s"], tail), sil[0][1]) if sil else (A_off, A_off)
        r1 = (sil[-1][0], sil[-1][1] - min(P["onset_guard_s"], head)) if sil else (B_on, B_on)
        if inner:  # removal must cover the cut words
            r0 = (r0[0], min(r0[1], words[inner[0]]["on"])); r1 = (max(r1[0], words[inner[-1]]["off"]), r1[1])
        c0 = snap_trough(env, hop, c0, r0, P["snap_window_s"]); c1 = snap_trough(env, hop, c1, r1, P["snap_window_s"])
        if fps:
            c0, c1 = snap_frame(c0, r0, fps), snap_frame(c1, r1, fps)
        else:
            c0, c1 = snap_zero(mono, sr, c0, P["zero_cross_window_s"]), snap_zero(mono, sr, c1, P["zero_cross_window_s"])
        if cls == "lead":
            c0 = 0.0
        if cls == "trail":
            c1 = dur
        if c1 - c0 < (1.0 / fps if fps else P["min_cut_s"]):
            return
        decisions.append({"id": _did("cut", c0, c1, text + str(reasons)), "kind": "cut", "reasons": reasons, "class": cls,
                          "t0": round(A_off, 3), "t1": round(B_on, 3), "cut0": round(c0, 6), "cut1": round(c1, 6),
                          "removed_s": round(c1 - c0, 3), "kept_pause_s": round((B_on - A_off) - (c1 - c0), 3),
                          "status": status, "detail": detail, "text": text, "xfade_s": joint_xfade})
    bounds_kept = [None] + kept + [None]
    for x, y in zip(bounds_kept, bounds_kept[1:]):
        A_off = words[x]["off"] if x is not None else 0.0
        B_on = words[y]["on"] if y is not None else dur
        inner = [i for i in range((x + 1) if x is not None else 0, y if y is not None else n)]
        cls = "lead" if x is None else "trail" if y is None else pause_class(words[x]["word"])
        prop = [i for i in inner if cut[i][1] == "proposed"]
        reasons = sorted({cut[i][0] for i in prop}) + (["pause"] if cls != "dramatic" or not prop else [])
        if cls in ("lead", "trail"):
            reasons = sorted({cut[i][0] for i in prop}) + [cls]
        text = " ".join(words[i]["word"] for i in inner) or (words[x]["word"] if x is not None else "<start>") + " | " + (words[y]["word"] if y is not None else "<end>")
        detail = "; ".join(cut[i][2] for i in prop) or f"{cls} pause shortened to <= target"
        xf = P["retake_xfade_s"] if "retake" in reasons else P["xfade_s"]
        if cls == "dramatic" and prop:
            cls_use = "dramatic"
        else:
            cls_use = cls
        add_removal(None, None, A_off, B_on, prop, cls_use, reasons, "proposed", detail, text, xf)
    # suggested (soft) removals: separate decisions, inactive until a reviewer accepts them
    for i in sorted(k for k, v in cut.items() if v[1] == "suggested"):
        w = words[i]
        A_off = words[i - 1]["off"] if i else 0.0
        B_on = words[i + 1]["on"] if i + 1 < n else dur
        r0, r1 = (A_off, w["on"]), (w["off"], B_on)
        c0 = snap_trough(env, hop, (A_off + w["on"]) / 2, r0, P["snap_window_s"])
        c1 = snap_trough(env, hop, (w["off"] + B_on) / 2, r1, P["snap_window_s"])
        if fps:
            c0, c1 = snap_frame(c0, r0, fps), snap_frame(c1, r1, fps)
        if c1 - c0 <= 0:
            continue
        decisions.append({"id": _did("sug", c0, c1, w["word"]), "kind": "cut", "reasons": [cut[i][0]], "class": "word",
                          "t0": round(w["start"], 3), "t1": round(w["end"], 3), "cut0": round(c0, 6), "cut1": round(c1, 6),
                          "removed_s": round(c1 - c0, 3), "status": "suggested", "detail": cut[i][2], "text": w["word"],
                          "xfade_s": P["xfade_s"]})
    edl = {"schema": SCHEMA, "profile": profile, "fps": fps, "sample_rate": sr, "duration_s": round(dur, 6),
           "noise_floor_db": round(floor, 1), "params": P,
           "words": [{"word": w["word"], "start": w["start"], "end": w["end"], "on": round(w["on"], 3), "off": round(w["off"], 3)} for w in words],
           "decisions": sorted(decisions, key=lambda d: d.get("cut0", d["t0"])),
           "review": {"required": True, "status": "pending", "reviewed_by": None, "reviewed_at": None, "approved_hash": None}}
    enforce_min_segment(edl)
    edl["segments"] = segments_from_decisions(edl)
    edl["joints"] = joint_plan(edl)
    return edl

def snap_trough(env, hop, t, rng, win):
    lo, hi = max(rng[0], t - win), min(rng[1], t + win)
    if hi <= lo:
        return min(max(t, rng[0]), rng[1]) if rng[1] >= rng[0] else t
    a, b = int(math.ceil(lo / hop)), int(hi / hop)
    if b <= a:
        return t
    k = a + int(np.argmin(env[a:b + 1]))
    return k * hop

def snap_zero(mono, sr, t, win):
    i, w = int(round(t * sr)), max(1, int(win * sr))
    seg = mono[max(0, i - w):i + w + 1]
    if seg.size < 2:
        return t
    zc = np.where(np.signbit(seg[:-1]) != np.signbit(seg[1:]))[0]
    if zc.size == 0:
        return t
    j = zc[np.argmin(np.abs(zc - (i - max(0, i - w))))]
    return (max(0, i - w) + j + 1) / sr

def snap_frame(t, rng, fps):
    """nearest frame boundary inside the allowed range; outside it only if the range holds no boundary."""
    lo, hi = rng
    cands = [k / fps for k in range(int(math.ceil(lo * fps - 1e-9)), int(math.floor(hi * fps + 1e-9)) + 1)]
    if cands:
        return min(cands, key=lambda c: abs(c - t))
    return round(t * fps) / fps

def active(d):
    return d["kind"] == "cut" and d["status"] in ("proposed", "accepted")

def removals(edl):
    iv = sorted((d["cut0"], d["cut1"]) for d in edl["decisions"] if active(d))
    out = []
    for a, b in iv:
        if out and a <= out[-1][1] + 1e-9:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out

def segments_from_decisions(edl):
    segs, cur, k = [], 0.0, 0
    for a, b in removals(edl) + [(edl["duration_s"], edl["duration_s"])]:
        if a - cur > 1e-9:
            segs.append({"id": f"S{k:03d}", "srcStart": round(cur, 6), "srcEnd": round(a, 6), "speed": 1.0, "outDur": round(a - cur, 6)})
            k += 1
        cur = b
    return segs

def enforce_min_segment(edl):
    """A kept piece shorter than the minimum flashes on video and chops audio: swallow it if it holds no kept
    word, otherwise give back the neighbouring pause-only removal."""
    P = edl["params"]
    mn = P["min_segment_video_s"] if edl.get("fps") else P["min_segment_audio_s"]
    for _ in range(50):
        segs = segments_from_decisions(edl)
        bad = [s for s in segs if s["outDur"] < mn and 0 < s["srcStart"] and s["srcEnd"] < edl["duration_s"]]
        if not bad:
            return
        s = bad[0]
        has_word = any(w["on"] < s["srcEnd"] and w["off"] > s["srcStart"] for w in edl["words"]
                       if not any(active(d) and d["cut0"] <= w["on"] and w["off"] <= d["cut1"] for d in edl["decisions"]))
        acts = [d for d in edl["decisions"] if active(d)]
        left = max((d for d in acts if abs(d["cut1"] - s["srcStart"]) < 1e-6), key=lambda d: d["cut1"], default=None)
        right = min((d for d in acts if abs(d["cut0"] - s["srcEnd"]) < 1e-6), key=lambda d: d["cut0"], default=None)
        if not has_word and left and right:
            left["cut1"] = right["cut1"]; left["reasons"] = sorted(set(left["reasons"]) | set(right["reasons"]))
            right["status"] = "merged"; left["detail"] += "; merged across a kept piece shorter than the minimum"
            continue
        for d in (left, right):
            if d and d["reasons"] == ["pause"]:
                d["status"] = "rejected"; d["detail"] += "; auto-restored: would leave a piece shorter than the minimum"
                break
        else:
            return

def joint_plan(edl):
    """Cover plan for video joints: alternate a punch-in (house interim cap) and a plain cut; when 3+ joints fall in
    a 10 s window, mark one for B-roll (rend.ai 2026). Remotion reads this; audio-only ignores it."""
    P, acc, out = edl["params"], 0.0, []
    segs = edl["segments"]
    for i, s in enumerate(segs[:-1]):
        acc += s["outDur"]
        out.append({"t_out": round(acc, 6), "src_out": s["srcEnd"], "src_in": segs[i + 1]["srcStart"],
                    "cover": "punch_in" if i % 2 == 0 else "none", "scale": P["punch_in_scale"] if i % 2 == 0 else 1.0})
    for j in range(len(out)):
        win = [k for k in range(len(out)) if 0 <= out[k]["t_out"] - out[j]["t_out"] < P["broll_window_s"]]
        if len(win) >= P["broll_if_joints_in_window"] and not any(out[k]["cover"] == "broll" for k in win):
            out[win[1]]["cover"] = "broll"; out[win[1]]["scale"] = 1.0
    return out

def decisions_hash(edl):
    keep = [(d["id"], d["status"], d.get("cut0"), d.get("cut1")) for d in edl["decisions"]]
    return hashlib.sha256(json.dumps(keep).encode()).hexdigest()[:16]

# ---------------------------------------------------------------- render
def room_tone(x, sr, edl, length_s):
    env = envelope_db(to_mono(x), sr, 0.005)
    win = None
    for L in (length_s, length_s / 2, length_s / 4, 0.1):   # fall back to a shorter loop when the take has no long clean gap
        win = quietest_window(env, 0.005, edl["words"], L, edl["noise_floor_db"] - edl["params"]["room_tone_hole_db"])
        if win is not None:
            break
    if win is None:
        return None
    return x[int(win[0] * sr):int(win[1] * sr)]


def detect_pause_holes(
    x: np.ndarray,
    sr: int,
    *,
    floor_db: float | None = None,
    hole_below_floor_db: float | None = None,
    words: list[dict] | None = None,
    hop_s: float = 0.01,
    win_s: float = 0.02,
    min_hole_s: float = 0.01,
) -> dict:
    """Detect digital-silence holes inside pauses (report-only; never modifies audio)."""
    H = house()
    env = envelope_db(to_mono(x), sr, hop_s, win_s)
    src_floor = float(floor_db) if floor_db is not None else noise_floor_db(env)
    below = float(hole_below_floor_db if hole_below_floor_db is not None else H["qa"]["hole_below_floor_db"])
    thr_db = src_floor - below
    if src_floor <= -115.0 or env.size == 0:
        return {"holes_s": 0.0, "floor_db": round(src_floor, 2), "threshold_db": round(thr_db, 2), "worst_jump_db": 0.0, "holes": []}
    hole = env < thr_db
    if words:
        pause_mask = np.ones(len(env), dtype=bool)
        for w in words:
            s = float(w.get("on", w.get("start", w.get("s", 0.0))))
            e = float(w.get("off", w.get("end", w.get("e", s))))
            i0 = max(0, int(math.floor(s / hop_s)))
            i1 = min(len(env), int(math.ceil(e / hop_s)))
            if i1 > i0:
                pause_mask[i0:i1] = False
        hole = hole & pause_mask
    min_frames = max(1, int(round(min_hole_s / hop_s)))
    ctx_frames = max(2, int(H["qa"]["floor_window_s"] / hop_s))
    spans = []
    i, n = 0, len(env)
    while i < n:
        if hole[i]:
            j = i
            while j < n and hole[j]:
                j += 1
            if (j - i) >= min_frames:
                nb = np.concatenate([env[max(0, i - ctx_frames):i], env[j:min(n, j + ctx_frames)]])
                nb_ok = nb[~hole[np.r_[max(0, i - ctx_frames):i, j:min(n, j + ctx_frames)]]] if nb.size else nb
                ref_db = float(np.median(nb_ok)) if nb_ok.size else src_floor
                hole_med_db = float(np.median(env[i:j]))
                hole_min_db = float(np.min(env[i:j]))
                jump_db = max(0.0, ref_db - hole_med_db)
                spans.append({
                    "t0": round(i * hop_s, 3),
                    "t1": round(j * hop_s, 3),
                    "dur_s": round((j - i) * hop_s, 3),
                    "min_db": round(hole_min_db, 2),
                    "jump_db": round(jump_db, 2),
                })
            i = j
        else:
            i += 1
    total_s = round(sum(s["dur_s"] for s in spans), 3)
    worst_jump = max((s["jump_db"] for s in spans), default=0.0)
    return {
        "holes_s": total_s,
        "floor_db": round(src_floor, 2),
        "threshold_db": round(thr_db, 2),
        "worst_jump_db": round(worst_jump, 2),
        "holes": spans,
    }


def refill_pause_holes(
    x: np.ndarray,
    sr: int,
    rt: np.ndarray | None,
    *,
    hole_db: float | None = None,
    fade_s: float | None = None,
    words: list[dict] | None = None,
) -> tuple[np.ndarray, dict]:
    """Opt-in helper to refill gated/digital-silence holes using looped real room tone."""
    P = house()["common"]
    hole_db = float(P["room_tone_hole_db"] if hole_db is None else hole_db)
    fade_s = float(P["room_tone_fade_s"] if fade_s is None else fade_s)
    xs = x if x.ndim == 2 else x[:, None]
    out = xs.astype(np.float64).copy()
    info = {"filled_s": 0.0}
    if rt is None or len(rt) == 0:
        return (out if x.ndim == 2 else out[:, 0]), info
    rt_2d = rt if rt.ndim == 2 else rt[:, None]
    hop_s = 0.01
    env = envelope_db(to_mono(out), sr, hop_s, 0.02)
    rt_db = float(np.mean(envelope_db(to_mono(rt_2d), sr, hop_s, 0.02)))
    hole = env < rt_db - hole_db
    if words:
        pause_mask = np.ones(len(env), dtype=bool)
        for w in words:
            s = float(w.get("on", w.get("start", w.get("s", 0.0))))
            e = float(w.get("off", w.get("end", w.get("e", s))))
            i0 = max(0, int(math.floor(s / hop_s)))
            i1 = min(len(env), int(math.ceil(e / hop_s)))
            if i1 > i0:
                pause_mask[i0:i1] = False
        hole = hole & pause_mask
    if hole.any():
        hop = max(1, int(sr * hop_s))
        g = np.repeat(hole.astype(np.float64), hop)[:len(out)]
        g = np.pad(g, (0, len(out) - len(g)))
        k = max(1, int(fade_s * sr))
        g = np.convolve(g, np.ones(k) / k, mode="same")
        reps = int(math.ceil(len(out) / len(rt_2d))) + 1
        bed = np.tile(rt_2d, (reps, 1))[:len(out)]
        out = out + bed * g[:, None]
        info["filled_s"] = round(float(hole.sum()) * hop_s, 3)
        info["room_tone_db"] = round(rt_db, 1)
    return (out if x.ndim == 2 else out[:, 0]), info


def render_audio(x: np.ndarray, sr: int, edl: dict, fill: bool = False) -> tuple[np.ndarray, dict]:
    """Concatenate kept segments sample-accurately. Each joint gets an equal-power crossfade centred on the joint,
    built from source handles, so the output length equals the sum of segments (A/V sync) and nothing clicks.
    Room-tone hole refill is opt-in (fill=True; #144 audio DSP hold leaves defaults report-only)."""
    P = edl["params"]
    segs = segments_from_decisions(edl)
    xs = x if x.ndim == 2 else x[:, None]
    bounds = [(int(round(s["srcStart"] * sr)), int(round(s["srcEnd"] * sr))) for s in segs]
    out = np.concatenate([xs[a:b] for a, b in bounds], axis=0).astype(np.float64)
    xf_by_joint = {}
    for d in edl["decisions"]:
        if active(d):
            xf_by_joint[round(d["cut1"], 4)] = d.get("xfade_s", P["xfade_s"])
    pos, joints = 0, []
    for i, (a, b) in enumerate(bounds[:-1]):
        pos += b - a
        a2, b2 = bounds[i + 1]
        N = int(xf_by_joint.get(round(segs[i + 1]["srcStart"], 4), P["xfade_s"]) * sr)
        h = min(N // 2, b - a, b2 - a2, pos, len(out) - pos, b, len(xs) - a2)
        if h >= 2:
            t = (np.arange(2 * h) + 0.5) / (2 * h)
            fo, fi = np.cos(t * np.pi / 2)[:, None], np.sin(t * np.pi / 2)[:, None]
            A = xs[b - h:b + h]; B = xs[a2 - h:a2 + h]
            if len(A) == 2 * h and len(B) == 2 * h:
                out[pos - h:pos + h] = A * fo + B * fi
        joints.append(pos / sr)
    info = {"joints_out_s": joints, "filled_s": 0.0, "refilled": False}
    if fill:
        rt = room_tone(xs, sr, edl, P["room_tone_min_s"])
        out, fill_info = refill_pause_holes(out, sr, rt, hole_db=P["room_tone_hole_db"], fade_s=P["room_tone_fade_s"])
        info.update(fill_info)
        info["refilled"] = info["filled_s"] > 0
    return (out if x.ndim == 2 else out[:, 0]), info
