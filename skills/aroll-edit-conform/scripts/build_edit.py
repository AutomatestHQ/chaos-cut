#!/usr/bin/env python3
"""Apply an EDL (cuts + speed-ups) to a presenter video AND its clean voice, producing a conformed A-roll mp4 and voice wav.
Usage: build_edit.py --edl edl.json --video in.mp4 --voice voice_clean.wav --out-video aroll_edit.mp4 --out-voice voice_edit.wav
                     [--size 1080x1920] [--fps 30] [--grade "<ffmpeg vf fragment>"] [--crf house encode.remotion_raw] [--dry-run]
EDL: {"fps":30,"segments":[{"id":"A","srcStart":0.34,"srcEnd":2.12,"speed":3.141,"outDur":0.5667}, ...]}  (output order; outDur = (srcEnd-srcStart)/speed)
Video: trim -> setpts/speed -> concat -> Lanczos scale to --size -> optional grade -> fps -> yuv420p.
Audio (mono or stereo wav): atrim -> atempo chain (atempo accepts 0.5..2.0 per stage, so speeds are split) -> 10 ms in/out fades per joint (kills clicks) -> concat -> 48 kHz.
Use cuts for: dead air (> ~0.3 s), a slow greeting that must not delay the hook (speed up, do not delete), trailing silence (leave < 0.12 s for a clean loop).
Default grade is neutral (none). A teal/orange look used on the reference Short: colorbalance=rs=-0.04:bs=0.06:rh=0.05:bh=-0.04,eq=contrast=1.06:saturation=1.05 - brand choice, not a rule."""
import argparse, json, math, os, re, shutil, subprocess, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../shared/scripts")); import house_standards  # house numbers, no literals


def _envelope_db(mono, sr, hop_s=0.01, win_s=0.02):
    import numpy as np
    hop, win = max(1, int(sr * hop_s)), max(2, int(sr * win_s))
    pad = np.pad(mono.astype(np.float64), (win // 2, win // 2))
    c = np.concatenate([[0.0], np.cumsum(pad * pad)])
    idx = np.arange(0, len(mono), hop)
    e = (c[idx + win] - c[idx]) / win
    return 10.0 * np.log10(e + 1e-12)


def _measure_joint_jumps(env, joints_s, hop_s=0.01, floor_window_s=0.03):
    import numpy as np
    n = max(2, int(floor_window_s / hop_s))
    out = []
    for j in joints_s:
        k = int(j / hop_s)
        A = env[max(0, k - n):max(0, k - 1)]
        B = env[k + 2:k + 1 + n]
        if A.size >= 2 and B.size >= 2:
            da, db = float(np.median(A)), float(np.median(B))
            out.append((j, da, db, abs(db - da)))
        else:
            out.append((j, None, None, 0.0))
    return out


def level_conform_joints(audio, sr, joints_s, seg_bounds_s=None, *, src_floor_db=None, max_jump_db=None, floor_window_s=None, fade_s=None, hole_below_floor_db=None):
    """Gain-match pause room tone on each side of conform joints with cosine ramps (preserves exact sample length)."""
    import numpy as np
    if max_jump_db is None:
        max_jump_db = float(house_standards.get("speech_trim.qa.floor_jump_db_max"))
    if floor_window_s is None:
        floor_window_s = float(house_standards.get("speech_trim.qa.floor_window_s"))
    if fade_s is None:
        fade_s = float(house_standards.get("speech_trim.common.room_tone_fade_s"))
    if hole_below_floor_db is None:
        hole_below_floor_db = float(house_standards.get("speech_trim.qa.hole_below_floor_db"))
    hop_s, win_s = 0.01, 0.02
    arr = np.asarray(audio, dtype=np.float64).copy()
    if arr.size == 0 or not joints_s:
        return arr, {"joints": len(joints_s), "leveled": 0, "worst_before_db": 0.0, "worst_after_db": 0.0, "skipped": []}
    is_2d = arr.ndim == 2
    mono = arr.mean(axis=1) if is_2d else arr
    env = _envelope_db(mono, sr, hop_s, win_s)
    before = _measure_joint_jumps(env, joints_s, hop_s, floor_window_s)
    worst_before = max((row[3] for row in before), default=0.0)
    active = env[env > -115.0]
    p95 = float(np.percentile(active, 95)) if active.size else -120.0
    p10 = float(np.percentile(active, 10)) if active.size else -120.0
    speech_thr = (p95 - 12.0) if (p95 - p10) >= 18.0 else -20.0
    hold_s = max(floor_window_s + 0.03, 0.06)
    safe_floor = max(-85.0, float(src_floor_db) - max(1.0, hole_below_floor_db * 0.5)) if (src_floor_db is not None and float(src_floor_db) > -115.0) else -85.0
    n_env = len(env)
    n_samp = len(mono)
    leveled = 0
    skipped = []
    for idx, (j, da, db, jump) in enumerate(before):
        if da is None or db is None or jump <= max_jump_db:
            continue
        if da > speech_thr or db > speech_thr:
            skipped.append({"t": round(j, 3), "reason": "speech_at_joint", "jump_db": round(jump, 2)})
            continue
        lo, hi = min(da, db), max(da, db)
        if lo < -85.0:
            skipped.append({"t": round(j, 3), "reason": "digital_silence", "jump_db": round(jump, 2)})
            continue
        target_db = max(lo, safe_floor)
        j_samp = max(0, min(n_samp, int(round(j * sr))))
        k = max(0, min(n_env - 1, int(j / hop_s)))
        if seg_bounds_s and idx + 1 < len(seg_bounds_s):
            l_start, l_end = seg_bounds_s[idx]
            r_start, r_end = seg_bounds_s[idx + 1]
            left_limit = max(0, int(round(((l_start + l_end) * 0.5) * sr)))
            right_limit = min(n_samp, int(round(((r_start + r_end) * 0.5) * sr)))
        else:
            prev_j = joints_s[idx - 1] if idx > 0 else 0.0
            next_j = joints_s[idx + 1] if idx + 1 < len(joints_s) else n_samp / sr
            left_limit = max(0, int(round(((prev_j + j) * 0.5) * sr)))
            right_limit = min(n_samp, int(round(((j + next_j) * 0.5) * sr)))
        # Extend each side only across contiguous non-speech pause frames up to hold_s + fade_s.
        max_frames = max(4, int(math.ceil((hold_s + fade_s) / hop_s)))
        lk = max(0, k - 2)
        while lk > 0 and (k - lk) < max_frames and lk * hop_s * sr > left_limit and env[lk - 1] <= speech_thr:
            lk -= 1
        rk = min(n_env - 1, k + 2)
        while rk + 1 < n_env and (rk - k) < max_frames and (rk + 1) * hop_s * sr < right_limit and env[rk + 1] <= speech_thr:
            rk += 1
        l_edge = max(left_limit, int(round(lk * hop_s * sr)))
        r_edge = min(right_limit, int(round((rk + 1) * hop_s * sr)))
        fade_samp = max(1, int(round(fade_s * sr)))
        hold_samp = max(1, int(round(hold_s * sr)))
        did_edit = False
        for side, side_db, edge in (("left", da, l_edge), ("right", db, r_edge)):
            gain_db = max(-36.0, min(18.0, target_db - side_db))
            if abs(gain_db) < 0.05:
                continue
            g_lin = 10.0 ** (gain_db / 20.0)
            span = (j_samp - edge) if side == "left" else (edge - j_samp)
            if span < 4:
                continue
            f_n = min(fade_samp, max(1, span // 3))
            h_n = min(hold_samp, span - f_n)
            tot = h_n + f_n
            if side == "left":
                t = np.linspace(0.0, 1.0, f_n, endpoint=False)
                ramp = 1.0 + (g_lin - 1.0) * 0.5 * (1.0 - np.cos(np.pi * t))
                g = np.concatenate([ramp, np.full(h_n, g_lin, dtype=np.float64)])
                sl = slice(j_samp - tot, j_samp)
            else:
                t = np.linspace(0.0, 1.0, f_n, endpoint=False)
                ramp = g_lin + (1.0 - g_lin) * 0.5 * (1.0 - np.cos(np.pi * t))
                g = np.concatenate([np.full(h_n, g_lin, dtype=np.float64), ramp])
                sl = slice(j_samp, j_samp + tot)
            if is_2d:
                arr[sl] *= g[:, None]
            else:
                arr[sl] *= g
            did_edit = True
        if did_edit:
            leveled += 1
    mono_after = arr.mean(axis=1) if is_2d else arr
    after = _measure_joint_jumps(_envelope_db(mono_after, sr, hop_s, win_s), joints_s, hop_s, floor_window_s)
    worst_after = max((row[3] for row in after), default=0.0)
    return arr, {
        "joints": len(joints_s),
        "leveled": leveled,
        "worst_before_db": round(worst_before, 2),
        "worst_after_db": round(worst_after, 2),
        "skipped": skipped,
    }


def _load_silero_vad():
    src_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../src")
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    from chaos_cut.audio import silero_onnx_vad
    return silero_onnx_vad


def compute_vad_intervals(mono, sr, onnx_path=None, expected_sha256=None, *, session=None):
    """Run opt-in CPU-only Silero-VAD v5+ ONNX windowing (0 MiB GPU, zero torchaudio)."""
    import numpy as np
    from pathlib import Path
    vad = _load_silero_vad()
    arr = np.asarray(mono, dtype=np.float32).reshape(-1)
    if sr != vad.SAMPLE_RATE and arr.size > 0:
        from scipy import signal
        g = math.gcd(int(sr), int(vad.SAMPLE_RATE))
        arr = signal.resample_poly(arr, int(vad.SAMPLE_RATE) // g, int(sr) // g).astype(np.float32)
    if session is None:
        if not onnx_path or not expected_sha256:
            raise ValueError("--use-silero-vad requires both --silero-onnx and --silero-sha256 (refusing silent stub fallback)")
        session = vad.load_onnx_session(Path(onnx_path), expected_sha256)
    raw_iv = vad.speech_intervals(arr, session=session)
    scale = float(sr) / float(vad.SAMPLE_RATE)
    return [(int(round(a * scale)), int(round(b * scale))) for a, b in raw_iv]


def _atempo(sp):
    if abs(sp - 1) < 1e-6: return ""
    n = max(1, math.ceil(math.log(sp, 2))) if sp > 2 else 1
    return "".join(f",atempo={sp ** (1 / n):.5f}" for _ in range(n))


def main(argv=None):
    ap = argparse.ArgumentParser()
    for k in ("--edl", "--video", "--voice", "--out-video", "--out-voice"): ap.add_argument(k, required=True)
    ap.add_argument("--size", default="1080x1920"); ap.add_argument("--fps", type=int, default=30); ap.add_argument("--grade", default="")
    ap.add_argument("--crf", type=int, default=int(re.search(r"crf=(\d+)", str(house_standards.get("encode.remotion_raw.mp4"))).group(1))); ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-level-joints", action="store_true", help="Disable room-tone gain-matching across conform joints")
    ap.add_argument("--use-silero-vad", action="store_true", help="Opt-in CPU-only Silero-VAD v5+ ONNX interval check (0 MiB GPU)")
    ap.add_argument("--silero-onnx", default=None, help="Optional path to SHA-256 verified silero_vad.onnx")
    ap.add_argument("--silero-sha256", default=None, help="Expected SHA-256 hex digest for --silero-onnx")
    a = ap.parse_args(argv)
    if a.use_silero_vad and (not a.silero_onnx or not a.silero_sha256):
        ap.error("--use-silero-vad requires both --silero-onnx and --silero-sha256 (refusing silent stub fallback)")
    edl = json.load(open(a.edl, encoding="utf-8"))
    segs = edl["segments"]; w, h = a.size.split("x")
    v, au = [], []
    for i, s in enumerate(segs):
        ss, se, sp, od = s["srcStart"], s["srcEnd"], s["speed"], s["outDur"]
        v.append(f"[0:v]trim={ss}:{se},setpts=(PTS-STARTPTS)/{sp}[v{i}]")
        fade = f",afade=t=in:d=0.01,afade=t=out:st={max(0, od - 0.01):.3f}:d=0.01"
        au.append(f"[0:a]atrim={ss}:{se},asetpts=PTS-STARTPTS{_atempo(sp)}{fade}[a{i}]")
    n = len(segs); grade = f",{a.grade}" if a.grade else ""
    vf = ";".join(v) + ";" + "".join(f"[v{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0,scale={w}:{h}:flags=lanczos{grade},fps={a.fps},format=yuv420p[v]"
    af = ";".join(au) + ";" + "".join(f"[a{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1,aresample={int(house_standards.get('qa_thresholds.audio_sample_rate_hz'))}[a]"
    _nice = ["nice", "-n", "10"] if shutil.which("nice") else []
    level_on = (not a.no_level_joints) and n > 1
    tmp_voice = None
    if level_on and not a.dry_run:
        out_dir = os.path.dirname(os.path.abspath(a.out_voice)) or "."
        os.makedirs(out_dir, exist_ok=True)
        fd, tmp_voice = tempfile.mkstemp(prefix=".voice_conform_", suffix=".wav", dir=out_dir)
        os.close(fd)
    voice_target = tmp_voice if tmp_voice else a.out_voice
    c1 = [*_nice, "ffmpeg", "-nostdin", "-v", "error", "-y", "-filter_complex_threads", "2", "-threads", "2", "-i", a.video, "-filter_complex", vf, "-map", "[v]", "-an", "-threads", "3", "-c:v", "libx264", "-crf", str(a.crf), "-preset", "medium", a.out_video]
    c2 = [*_nice, "ffmpeg", "-nostdin", "-v", "error", "-y", "-filter_complex_threads", "2", "-threads", "2", "-i", a.voice, "-filter_complex", af, "-map", "[a]", "-threads", "2", "-c:a", "pcm_s16le", voice_target]
    if a.dry_run:
        print(" ".join(map(repr, c1))); print(" ".join(map(repr, c2)))
        return 0
    try:
        subprocess.run(c1, check=True, timeout=900); subprocess.run(c2, check=True, timeout=900)
        if level_on:
            import soundfile as sf
            y, sr = sf.read(voice_target, always_2d=False)
            joints_s, seg_bounds_s, acc = [], [], 0.0
            for s in segs:
                seg_bounds_s.append((acc, acc + float(s["outDur"])))
                acc += float(s["outDur"])
                joints_s.append(acc)
            joints_s = joints_s[:-1]
            y_lvl, info = level_conform_joints(y, sr, joints_s, seg_bounds_s, src_floor_db=edl.get("noise_floor_db"))
            if a.use_silero_vad:
                mono = y_lvl.mean(axis=1) if y_lvl.ndim == 2 else y_lvl
                info["silero_vad_intervals"] = len(compute_vad_intervals(mono, sr, a.silero_onnx, a.silero_sha256))
            sf.write(a.out_voice, y_lvl, sr, subtype="PCM_16")
            print("joint_level", json.dumps(info))
        elif a.use_silero_vad:
            import soundfile as sf
            y, sr = sf.read(a.out_voice, always_2d=False)
            mono = y.mean(axis=1) if y.ndim == 2 else y
            print("silero_vad_intervals", len(compute_vad_intervals(mono, sr, a.silero_onnx, a.silero_sha256)))
    finally:
        if tmp_voice and os.path.exists(tmp_voice):
            os.unlink(tmp_voice)
    for f in (a.out_video, a.out_voice):
        d = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", f], capture_output=True, text=True, timeout=30).stdout.strip()
        print(f, d)
    print("expected total", round(sum(s["outDur"] for s in segs), 3))
    return 0


if __name__ == "__main__":
    sys.exit(main())
