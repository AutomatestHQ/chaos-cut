#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Acting-timeline library for anime character packages (no neural lip-sync, drawn mouth swaps only).

Pure numpy. Every number comes from shared/house-standards.json (keys under "anime"). Inputs:
  * mouth cues: Rhubarb Lip Sync JSON ({"mouthCues": [{"start", "end", "value": "A".."H"|"X"}]})
  * words: JSON list of {"word"|"w", "start"|"s", "end"|"e"} (what was SPOKEN; aligned)
  * voice WAV (mastered)
  * optional beats JSON (see templates/beats.example.json)
Output: a timeline dict (fps, n, per-frame layer ids and transform arrays) consumed by
codegen_fframes_package.py, preview_anime_frames.py and check_anime_timeline.py.
"""
from __future__ import annotations

import json
import math
import sys
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "shared/scripts"))
import house_standards  # noqa: E402

CORE_STATES = ("rest", "m", "i", "e", "a", "o", "u", "fv")
RHUBARB = ("A", "B", "C", "D", "E", "F", "G", "H", "X")
# closed <-> wide openness used for the in-between rule
OPENNESS = {"rest": 0, "m": 0, "u": 1, "fv": 1, "i": 1, "l": 2, "o": 2, "e": 2, "a": 3}
# acting springs (angular frequency w, damping ratio z): underdamped = anticipation/overshoot, then settle
SPRING = {"tilt": (14.0, 0.55), "move": (12.0, 0.6), "brow": (22.0, 0.5), "smile": (14.0, 0.8), "gaze": (40.0, 0.9), "nod": (26.0, 0.7)}


def hs(key: str):
    return house_standards.get(key)


# ------------------------------------------------------------------ inputs
def load_audio(path) -> tuple[np.ndarray, int]:
    try:
        import soundfile as sf  # type: ignore
        data, sr = sf.read(str(path), dtype="float32", always_2d=True)
        return data.mean(axis=1), int(sr)
    except ImportError:
        with wave.open(str(path), "rb") as w:
            if w.getsampwidth() != 2:
                raise SystemExit("install soundfile, or give a 16-bit PCM WAV")
            ch, sr = w.getnchannels(), w.getframerate()
            raw = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype("float32") / 32768.0
        return raw.reshape(-1, ch).mean(axis=1), int(sr)


def load_words(path_or_list) -> list[dict]:
    data = json.loads(Path(path_or_list).read_text(encoding="utf-8")) if isinstance(path_or_list, (str, Path)) else path_or_list
    if isinstance(data, dict):
        data = data.get("words", [])
    out = []
    for w in data:
        out.append({"word": w.get("word", w.get("w", "")), "start": float(w.get("start", w.get("s", 0.0))), "end": float(w.get("end", w.get("e", 0.0)))})
    return out


def load_cues(path_or_dict) -> list[dict]:
    data = json.loads(Path(path_or_dict).read_text(encoding="utf-8")) if isinstance(path_or_dict, (str, Path)) else path_or_dict
    cues = data["mouthCues"] if isinstance(data, dict) else data
    return [{"start": float(c["start"]), "end": float(c["end"]), "value": c["value"]} for c in cues]


def frame_envelope_db(wav: np.ndarray, sr: int, fps: int, n: int) -> np.ndarray:
    """Per-frame RMS in dB relative to the loudest frame."""
    env = np.zeros(n)
    for i in range(n):
        a, b = int(i * sr / fps), int((i + 1) * sr / fps)
        seg = wav[a:b]
        env[i] = math.sqrt(float(np.mean(seg ** 2)) + 1e-12) if len(seg) else 1e-6
    return 20 * np.log10(env / max(env.max(), 1e-9))


# ------------------------------------------------------------------ springs
def spring(target: np.ndarray, w: float, z: float, fps: int) -> np.ndarray:
    sub = 16
    dt = 1.0 / (fps * sub)
    x, v, out = float(target[0]), 0.0, np.zeros(len(target))
    for i, tg in enumerate(target):
        for _ in range(sub):
            a = w * w * (tg - x) - 2 * z * w * v
            v += a * dt
            x += v * dt
        out[i] = x
    return out


def window(T: np.ndarray, t0: float, t1: float, a: float = 0.12, b: float = 0.18) -> np.ndarray:
    up = np.clip((T - (t0 - a)) / a, 0, 1)
    dn = np.clip(((t1 + b) - T) / b, 0, 1)
    s = np.minimum(up, dn)
    return s * s * (3 - 2 * s)


# ------------------------------------------------------------------ mouth track
def rle(seq: list) -> list[list]:
    runs: list[list] = []
    for s in seq:
        if runs and runs[-1][0] == s:
            runs[-1][1] += 1
        else:
            runs.append([s, 1])
    return runs


def enforce_min_hold(raw: list[str], hold: int) -> list[str]:
    """Merge runs shorter than hold into a neighbour; a bilabial m is extended instead, so lips always visibly close."""
    runs = rle(raw)
    changed = True
    while changed:
        changed = False
        for k, (s, ln) in enumerate(runs):
            if ln >= hold:
                continue
            if s == "m" and k + 1 < len(runs):
                take = min(hold - ln, runs[k + 1][1])
                runs[k][1] += take
                runs[k + 1][1] -= take
                if runs[k + 1][1] == 0:
                    del runs[k + 1]
                changed = True
                break
            if k > 0:
                runs[k - 1][1] += ln
                del runs[k]
            elif k + 1 < len(runs):
                runs[k + 1][1] += ln
                del runs[k]
            else:
                continue
            changed = True
            break
        if changed:
            runs = rle([s for s, ln in runs for _ in range(ln)])
    return [s for s, ln in runs for _ in range(ln)]


def mouth_states(cues, words, env_db, fps, viseme_map, have_l=False):
    """Per-frame mouth STATE names (rest, m, i, e, a, o, u, fv, l) and an in-between flag per frame."""
    n = len(env_db)
    lead = hs("anime.mouth_lead_ms") / 1000.0
    hold = int(hs("anime.mouth_min_hold_frames"))
    inb = int(hs("anime.mouth_inbetween_frames"))
    close_frames = int(math.ceil(hs("anime.mouth_close_silence_ms") / 1000.0 * fps))
    speaking = env_db > -float(hs("anime.mouth_silence_db_below_peak"))
    vmap = dict(viseme_map)
    if not have_l:
        vmap["H"] = "e"
    raw = []
    for i in range(n):
        tt = i / fps + lead
        s = "rest"
        for c in cues:
            if c["start"] <= tt < c["end"]:
                s = vmap.get(c["value"], "rest")
                break
        if not any(w["start"] - 0.04 <= tt <= w["end"] + 0.02 for w in words):
            s = "rest"
        j0 = max(0, i - close_frames + 1)
        if not speaking[j0:i + 1].any():
            s = "rest"
        raw.append(s)
    states = enforce_min_hold(raw, hold)
    flags = [False] * n
    runs = rle(states)
    pos = 0
    out = list(states)
    for k, (s, ln) in enumerate(runs):
        if k > 0 and abs(OPENNESS.get(s, 1) - OPENNESS.get(runs[k - 1][0], 1)) >= 3 and ln >= hold + inb:
            for f in range(pos, pos + inb):
                out[f] = "e"
                flags[f] = True
        pos += ln
    return out, flags


# ------------------------------------------------------------------ beats and acting
def auto_beats(words, dur, text_question_marks=True):
    """Beats from pauses (>= anime.beat_pause_ms). Poses cycle through a small library; a trailing ? gives a question pose."""
    gap = hs("anime.beat_pause_ms") / 1000.0
    groups, cur = [], []
    for w in words:
        if cur and w["start"] - cur[-1]["end"] >= gap:
            groups.append(cur)
            cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    lib = [
        {"emotion": "smile", "tilt_deg": 2.5, "dx_px": 6, "dy_px": -6, "brow": 0.35, "gaze": 0.0},
        {"emotion": "neutral", "tilt_deg": -1.2, "dx_px": -4, "dy_px": 0, "brow": 0.55, "gaze": 0.0},
        {"emotion": "neutral", "tilt_deg": 0.5, "dx_px": 0, "dy_px": 2, "brow": 0.15, "gaze": 0.55},
    ]
    beats = []
    for k, g in enumerate(groups):
        b = dict(lib[k % len(lib)])
        b["start"] = max(0.0, g[0]["start"] - 0.2)
        b["end"] = dur if k == len(groups) - 1 else g[-1]["end"]
        if text_question_marks and g[-1]["word"].rstrip().endswith(("؟", "?")):
            b.update({"tilt_deg": -5.0, "dx_px": -10, "dy_px": -4, "brow": 1.0, "gaze": 0.0, "emotion": "neutral"})
        b["label"] = " ".join(w["word"] for w in g)[:60]
        beats.append(b)
    return beats


def schedule_blinks(words, beats, dur, fps, stressed=()):
    """Blinks every blink_interval_s, preferably in pauses and at beat changes, never inside a stressed word."""
    lo, hi = hs("anime.blink_interval_s")
    seq_s = len(hs("anime.blink_sequence")) / fps
    cands = {round(b["start"] - 0.08, 3) for b in beats[1:]}
    for a, b in zip(words, words[1:]):
        if b["start"] - a["end"] >= 0.12:
            cands.add(round(a["end"] + 0.06, 3))
    cands = sorted(cands)
    out, last = [], None
    while True:
        lo_t = 0.8 if last is None else last + lo
        hi_t = hi if last is None else last + hi
        pick = [c for c in cands if lo_t <= c <= hi_t]
        t = pick[0] if pick else (lo_t + hi_t) / 2
        for w in stressed:
            if w["start"] - 0.05 <= t <= w["end"] + 0.05:
                t = w["end"] + 0.08
        if t > dur - seq_s - 0.1:
            break
        out.append(round(t, 3))
        last = t
    return out


def build_timeline(manifest, wav, sr, cues, words, beats=None, fps=None):
    fps = int(fps or hs("anime.fps"))
    dur = len(wav) / sr
    n = int(round(dur * fps))
    T = np.arange(n) / fps
    env_db = frame_envelope_db(wav, sr, fps, n)
    layers = {l["id"]: l for l in manifest["layers"]}
    emotions = manifest["emotions"]
    have_l = any(i.startswith("mouth.") and i.endswith(".l") for i in layers)
    states, inb_flags = mouth_states(cues, words, env_db, fps, manifest["viseme_map"], have_l)
    beats = beats if beats else auto_beats(words, dur)
    beats = sorted(beats, key=lambda b: b["start"])

    def track(key, default=0.0):
        tgt = np.full(n, default, float)
        for b in beats:
            m = (T >= b["start"]) & (T < b["end"])
            tgt[m] = b.get(key, default)
        return tgt

    emo_at = ["neutral"] * n
    for b in beats:
        for i in np.nonzero((T >= b["start"]) & (T < b["end"]))[0]:
            emo_at[i] = b.get("emotion", "neutral")
    arm_at = ["rest"] * n
    for b in beats:
        for i in np.nonzero((T >= b["start"]) & (T < b["end"]))[0]:
            arm_at[i] = b.get("arm_pose", "rest")
    tilt = spring(track("tilt_deg"), *SPRING["tilt"], fps)
    hdx = spring(track("dx_px"), *SPRING["move"], fps)
    hdy = spring(track("dy_px"), *SPRING["move"], fps)
    brow = spring(track("brow"), *SPRING["brow"], fps)
    smile = spring(np.array([1.0 if e == "smile" else 0.0 for e in emo_at]), *SPRING["smile"], fps)
    gaze = spring(track("gaze"), *SPRING["gaze"], fps)
    # nods on the loudest words (visual prosody)
    topn = int(hs("anime.nod_top_n_words"))
    stressed = sorted(words, key=lambda w: -float(np.max(env_db[int(w["start"] * fps):int(w["end"] * fps) + 1], initial=-120)))[:topn]
    nod_t = np.zeros(n)
    for w in stressed:
        nod_t += float(hs("anime.nod_px")) * window(T, w["start"] + 0.02, w["start"] + 0.12, 0.06, 0.16)
    hdy = hdy + spring(nod_t, *SPRING["nod"], fps)
    if stressed:
        brow = brow + 0.35 * spring(window(T, stressed[0]["start"], stressed[0]["start"] + 0.15, 0.05, 0.2), 30, 0.7, fps)
    # blinks
    blink_at = schedule_blinks(words, beats, dur, fps, stressed)
    seq = list(hs("anime.blink_sequence"))
    blink_state = [None] * n
    for b in blink_at:
        f0 = int(b * fps)
        for k, s in enumerate(seq):
            if 0 <= f0 + k < n:
                blink_state[f0 + k] = s
    # breathing: slow cycle plus an inhale before phrases that follow a pause
    inhale = np.zeros(n)
    for a, b in zip(words, words[1:]):
        if b["start"] - a["end"] >= 0.4:
            inhale += window(T, a["end"] + 0.05, b["start"] - 0.02, 0.10, 0.25)
    breath = 0.006 * np.sin(2 * np.pi * T / 3.4) + 0.010 * np.clip(inhale, 0, 1)
    # secondary motion for every hair piece (lags the head: follow-through)
    dtilt = np.gradient(tilt) * fps
    pieces = {}
    for lid, l in layers.items():
        if lid.startswith("hair.piece_"):
            sw = l.get("sway", {})
            g, w_, z_ = float(sw.get("gain", 0.5)), float(sw.get("w", 9.0)), float(sw.get("z", 0.35))
            pieces[lid] = spring(-g * tilt - 0.15 * g * dtilt, w_, z_, fps).round(3).tolist()

    def pick(*cands):
        for c in cands:
            if c in layers:
                return c
        return None

    mouth_l, eye_l, brow_l, arm_l = [], [], [], []
    for i in range(n):
        em = emotions.get(emo_at[i], emotions["neutral"])
        mouth_l.append(pick(f"mouth.{em['mouths']}.{states[i]}", f"mouth.neutral.{states[i]}", f"mouth.{em['mouths']}.e", "mouth.neutral.rest"))
        bs = blink_state[i]
        if bs:
            eye_l.append(pick(f"eyes.{em['eyes']}.{bs}", f"eyes.neutral.{bs}"))
        elif smile[i] > 0.5 and pick(f"eyes.{em['eyes']}.arc"):
            eye_l.append(f"eyes.{em['eyes']}.arc")
        else:
            look = "look_left" if gaze[i] < -0.5 else "look_right" if gaze[i] > 0.5 else "open"
            eye_l.append(pick(f"eyes.{em['eyes']}.{look}", f"eyes.neutral.{look}", f"eyes.{em['eyes']}.open", "eyes.neutral.open"))
        bname = "raised" if brow[i] > 0.7 else em.get("brows", "neutral") if em.get("brows", "neutral") != "raised" else "neutral"
        brow_l.append(pick(f"brows.{bname}", f"brows.{em.get('brows', 'neutral')}", "brows.neutral"))
        arm_l.append(pick(f"arms.{arm_at[i]}", "arms.rest"))
    return {
        "fps": fps, "n": n, "dur": round(dur, 4), "emotion": emo_at,
        "mouth_state": states, "mouth_inbetween": inb_flags, "mouth": mouth_l, "eye": eye_l, "brow": brow_l, "arm": arm_l,
        "tilt": tilt.round(3).tolist(), "hdx": hdx.round(2).tolist(), "hdy": hdy.round(2).tolist(),
        "brow_amt": brow.round(3).tolist(), "smile": smile.round(3).tolist(), "gaze": gaze.round(3).tolist(),
        "breath": breath.round(4).tolist(), "pieces": pieces, "blinks": blink_at,
        "nod_words": [w["word"] for w in stressed], "beats": beats,
        "cues": cues, "words": words, "env_db": env_db.round(2).tolist(),
    }


# ------------------------------------------------------------------ QA over a timeline
def check_timeline(tl: dict, manifest: dict | None = None) -> list[tuple[str, str]]:
    """Returns [(level, message)] with level 'error' or 'warn'. Empty list = pass."""
    res: list[tuple[str, str]] = []
    fps, n = tl["fps"], tl["n"]
    if fps != hs("anime.fps"):
        res.append(("error", f"fps {fps} is not anime.fps {hs('anime.fps')}"))
    hold = int(hs("anime.mouth_min_hold_frames"))
    states, flags = tl["mouth_state"], tl["mouth_inbetween"]
    # 1. minimum hold (in-between frames are exempt; a run made only of in-between frames is fine)
    pos = 0
    for s, ln in rle(states):
        short = ln < hold and not all(flags[pos:pos + ln]) and pos + ln < n
        # a short run flanked by an in-between run is that in-between plus its own frames: count them together
        if short and pos > 0 and flags[pos - 1]:
            short = False
        if short and not (s == "e" and any(flags[pos:pos + ln])):
            res.append(("error", f"mouth '{s}' held {ln} frames at frame {pos} (min {hold})"))
        pos += ln
    # 2. mouth closes in silence
    close_f = int(math.ceil(hs("anime.mouth_close_silence_ms") / 1000.0 * fps)) + hold  # the gate plus at most one hold
    speaking = np.array(tl["env_db"]) > -float(hs("anime.mouth_silence_db_below_peak"))
    run = 0
    for f in range(n):
        run = 0 if speaking[f] else run + 1
        if run > close_f and states[f] not in ("rest", "m"):
            res.append(("error", f"mouth open ('{states[f]}') after {run} silent frames at frame {f}"))
            break
    # 3. bilabials close
    for c in tl["cues"]:
        if c["value"] == "A" and c["end"] - c["start"] >= 3 / fps:
            f0, f1 = int(c["start"] * fps), int(c["end"] * fps)
            seg = states[f0:max(f1, f0 + 1)]
            if seg and not any(s in ("m", "rest") for s in seg):
                res.append(("error", f"bilabial cue A at {c['start']:.2f}s never closes the lips"))
                break
    # 4. blink cadence
    b = [0.0] + list(tl["blinks"]) + [tl["dur"]]
    gap_max = float(hs("anime.blink_gap_max_s"))
    if tl["dur"] > gap_max and max(y - x for x, y in zip(b, b[1:])) > gap_max:
        res.append(("error", f"blink gap above {gap_max} s (blinks {tl['blinks']})"))
    # 5. smooth head motion (no pops)
    for key, lim, unit in (("tilt", "anime.head_step_max_deg", "deg"), ("hdx", "anime.head_step_max_px", "px"), ("hdy", "anime.head_step_max_px", "px")):
        step = float(np.max(np.abs(np.diff(tl[key])))) if n > 1 else 0.0
        if step > float(hs(lim)):
            res.append(("error", f"{key} jumps {step:.2f} {unit} in one frame (max {hs(lim)})"))
    # 6. audio sync
    lag_ms, corr = sync_offset(tl)
    lo, hi = hs("anime.mouth_sync_offset_ms_range")
    if not lo <= lag_ms <= hi:
        res.append(("error", f"mouth/audio offset {lag_ms:.0f} ms outside [{lo}, {hi}] (positive = mouth late)"))
    if corr < float(hs("anime.mouth_sync_corr_min")):
        res.append(("error", f"mouth openness vs audio envelope correlation {corr:.2f} below {hs('anime.mouth_sync_corr_min')}"))
    # 7. layers exist
    if manifest is not None:
        ids = {l["id"] for l in manifest["layers"]}
        for key in ("mouth", "eye", "brow"):
            bad = {x for x in tl[key] if x not in ids}
            if bad:
                res.append(("error", f"timeline {key} references unknown layers {sorted(map(str, bad))[:4]}"))
        res += safe_zone_check(tl, manifest)
    return res


def sync_offset(tl: dict, max_lag_frames: int = 12) -> tuple[float, float]:
    """(lag_ms, correlation). Positive lag = the mouth is LATE (mouth(t) matches audio(t - lag)); negative = mouth leads."""
    fps = tl["fps"]
    openness = np.array([OPENNESS.get(s, 1) for s in tl["mouth_state"]], float)
    env = 10 ** (np.array(tl["env_db"]) / 20.0)
    env = np.clip(env, 0, None)
    best = (0, -2.0)
    for k in range(-max_lag_frames, max_lag_frames + 1):
        a = openness[max(k, 0):len(openness) + min(k, 0)]
        b = env[max(-k, 0):len(env) + min(-k, 0)]
        if len(a) < 4 or a.std() < 1e-9 or b.std() < 1e-9:
            continue
        c = float(np.corrcoef(a, b)[0, 1])
        if c > best[1]:
            best = (k, c)
    return best[0] * 1000.0 / fps, best[1]


def safe_zone_check(tl: dict, manifest: dict) -> list[tuple[str, str]]:
    """Face anchors (after head offsets) must stay inside the safe area at delivery size."""
    c = manifest["canvas"]
    sc = c["delivery_width"] / c["width"]
    z = hs("safe_zones_1080x1920")
    W, H = c["delivery_width"], c["delivery_height"]
    if (W, H) != (1080, 1920):
        return []
    res = []
    dx0, dx1 = min(tl["hdx"]), max(tl["hdx"])
    dy0, dy1 = min(tl["hdy"]), max(tl["hdy"])
    for name in ("mouth_center", "eyes_center", "brows_center"):
        a = manifest["anchors"].get(name)
        if not a:
            continue
        x, y = a[0] * sc, a[1] * sc
        if y + dy0 < z["top"] or y + dy1 > H - z["bottom"] or x + dx1 > W - z["right"] or x + dx0 < z["left"]:
            res.append(("error", f"{name} leaves the safe area (top {z['top']}, bottom {z['bottom']}, right {z['right']} px)"))
    return res


# ------------------------------------------------------------------ per-frame transforms (delivery pixels)
def transform_params(tl: dict, manifest: dict, i: int) -> dict:
    """Numeric transforms for frame i in DELIVERY pixel coordinates; fframes codegen and the PIL preview both use exactly this.
    body: scale (sx, sy) about body_pivot (breathing). head: translate (dx, dy) then rotate tilt about head_pivot, children move with it.
    pieces: id -> (rotation deg, pivot) applied before the head transform."""
    c = manifest["canvas"]
    sc = c["delivery_width"] / c["width"]
    bp = [v * sc for v in manifest["anchors"]["body_pivot"]]
    hp = [v * sc for v in manifest["anchors"]["head_pivot"]]
    br = tl["breath"][i]
    lift = -br * (bp[1] - hp[1])  # scaling the body about its pivot raises the head pivot by this much
    layers = {l["id"]: l for l in manifest["layers"]}
    pieces = {}
    for lid, arr in tl["pieces"].items():
        pv = layers[lid].get("pivot") or manifest["anchors"]["head_pivot"]
        pieces[lid] = (arr[i], [v * sc for v in pv])
    return {"body": {"sx": 1 + br * 0.6, "sy": 1 + br, "pivot": bp},
            "head": {"dx": tl["hdx"][i] * 1.0, "dy": tl["hdy"][i] + lift, "tilt": tl["tilt"][i], "pivot": hp},
            "pieces": pieces, "blush": max(0.0, min(1.0, tl["smile"][i]))}
