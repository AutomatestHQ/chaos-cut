#!/usr/bin/env python3
"""bgm_under_voice.py FINAL VOICE_STEM MUSIC_STEM [--plan PLAN.json]
Music under the voice, relative (house bgm.under_voice_mode = relative, decided 2026-12-12). Stems are the delivered stems
(after stem gain and master gain), same length as FINAL. Over 400 ms blocks where the voice stem is within 15 LU of its
95th percentile: gap = voice LUFS - music LUFS. Shorts PASS inside bgm.under_voice_lu_range; long dialogue (>= 180 s, two or
more speakers is not detected here: duration only) PASS at >= bgm.long_dialogue.under_voice_lu. Cold open and outro (from the
plan: 0..cold_open_s and after last_caption_t1) music between bgm.no_voice_music_lufs_range.
Exit 0 pass, 1 FAIL, 2 bad input."""
import json, math, os, re, shutil, subprocess, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../../shared/scripts"))
import house_standards  # noqa: E402
_SR = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))


def audio(path):
    r = subprocess.run([*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-threads", "7", "-i", path, "-vn", "-ac", "2", "-ar", str(_SR), "-f", "f32le", "-"], capture_output=True, timeout=180)
    if r.returncode or not r.stdout:
        raise ValueError(f"cannot decode audio: {path}")
    return np.frombuffer(r.stdout, dtype=np.float32).reshape(-1, 2).astype(np.float64)


def kweight(x, sr=_SR):
    from scipy.signal import lfilter
    # BS.1770 K-weighting, 48 kHz coefficients
    b1 = [1.53512485958697, -2.69169618940638, 1.19839281085285]; a1 = [1.0, -1.69065929318241, 0.73248077421585]
    b2 = [1.0, -2.0, 1.0]; a2 = [1.0, -1.99004745483398, 0.99007225036621]
    return np.stack([lfilter(b2, a2, lfilter(b1, a1, x[:, c])) for c in range(x.shape[1])], axis=1)


def blocks(x, sr=_SR, blk=0.4):
    n = int(sr * blk); y = kweight(x)
    out = []
    for i in range(0, len(y) - n + 1, n):
        ms = float((y[i:i + n] ** 2).mean(axis=0).sum())
        out.append(-0.691 + 10 * math.log10(ms) if ms > 0 else -120.0)
    return np.array(out)


def section_lufs(x, t0, t1, sr=_SR):
    seg = x[int(t0 * sr):int(t1 * sr)]
    if len(seg) < sr // 10:
        return None
    y = kweight(seg); ms = float((y ** 2).mean(axis=0).sum())
    return -0.691 + 10 * math.log10(ms) if ms > 0 else -120.0


def main(argv):
    args = [a for a in argv[1:] if not a.startswith("--")]
    plan = None
    if "--plan" in argv:
        plan = json.load(open(argv[argv.index("--plan") + 1], encoding="utf-8")); args = [a for a in args if a != argv[argv.index("--plan") + 1]]
    if len(args) != 3:
        print(__doc__.strip()); return 2
    try:
        final, voice, music = (audio(a) for a in args)
    except ValueError as e:
        print(json.dumps({"error": str(e)})); return 2
    vb, mb = blocks(voice), blocks(music)
    n = min(len(vb), len(mb))
    if n == 0:
        print(json.dumps({"error": "too short"})); return 2
    vb, mb = vb[:n], mb[:n]
    voiced = vb >= np.percentile(vb, 95) - 15.0
    if not voiced.any():
        print(json.dumps({"error": "no voiced blocks"})); return 2
    gap = float(np.median(vb[voiced] - mb[voiced]))
    dur = len(final) / float(_SR)
    fails = []
    long_d = dur >= 180.0
    if long_d:
        lim = float(house_standards.get("bgm.long_dialogue.under_voice_lu"))
        if gap < lim: fails.append(f"gap {gap:.1f} LU < {lim} LU (long dialogue)")
    else:
        lo, hi = house_standards.get("bgm.under_voice_lu_range")
        if not (lo <= gap <= hi): fails.append(f"gap {gap:.1f} LU outside {lo}-{hi} LU")
    rep = {"gap_lu": round(gap, 2), "voiced_blocks": int(voiced.sum()), "mode": "long_dialogue" if long_d else "relative"}
    if plan:
        lo, hi = house_standards.get("bgm.no_voice_music_lufs_range")
        cold = float(plan.get("cold_open_s", 0) or 0); end = float(plan.get("last_caption_t1", dur) or dur)
        secs = {}
        if cold > 0.2: secs["cold_open"] = section_lufs(music, 0, cold)
        if dur - end > 0.2: secs["outro"] = section_lufs(music, end, dur)
        for name, v in secs.items():
            if v is None: continue
            rep[f"{name}_music_lufs"] = round(v, 2)
            if not (lo <= v <= hi): fails.append(f"{name} music {v:.1f} LUFS outside {lo}..{hi}")
    rep["failures"] = fails
    print(json.dumps(rep))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
