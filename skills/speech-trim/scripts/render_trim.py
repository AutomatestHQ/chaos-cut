#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Step A6/V7: render an approved speech-trim EDL. Original files are only read.
Audio-only:  render_trim.py --edl data/edl.json --audio audio/voice_clean.wav --out-audio audio/voice_trim.wav
Video:       render_trim.py --edl data/edl.json --audio audio/voice_clean.wav --video inputs/take_cfr.mp4 \
                            --out-audio audio/voice_trim.wav --out-video work/aroll_trim.mp4 [--crf N]
Video cuts use frame numbers (select filter on a CFR source) and the audio is cut at the same frame-aligned
instants, so both streams have identical length; the script checks |video - audio| < 1 frame and exits 1 if not."""
import argparse, json, re, shutil, subprocess, sys
from pathlib import Path
import numpy as np
import soundfile as sf
sys.path.insert(0, str(Path(__file__).resolve().parent))
import trimlib as T
sys.path.insert(0, str(T.REPO / "shared" / "scripts"))
import heavy_build_lock

ap = argparse.ArgumentParser()
ap.add_argument("--edl", required=True); ap.add_argument("--audio", required=True); ap.add_argument("--out-audio", required=True)
ap.add_argument("--video"); ap.add_argument("--out-video"); _H = json.loads((T.REPO / "shared/house-standards.json").read_text(encoding="utf-8"))
ap.add_argument("--crf", type=int, default=int(re.search(r"--crf=(\d+)", _H["encode"]["remotion_raw"]["mp4"]).group(1)))  # house key encode.remotion_raw.mp4
ap.add_argument("--refill-pause-holes", action="store_true", help="Opt-in: refill digital-silence pause holes with looped real room tone (#144 hold: off by default)")
ap.add_argument("--no-fill", action="store_true", help="Deprecated alias (refill is off by default)")
ap.add_argument("--allow-unreviewed", action="store_true")
a = ap.parse_args()
if a.refill_pause_holes and a.no_fill:
    ap.error("--refill-pause-holes and --no-fill are mutually exclusive")
with heavy_build_lock.heavy_build_lock(apply_nice=True):
    edl = json.loads(Path(a.edl).read_text(encoding="utf-8"))
    rv = edl.get("review", {})
    if rv.get("status") != "approved" or rv.get("approved_hash") != T.decisions_hash(edl):
        if not a.allow_unreviewed:
            sys.exit("EDL review is pending (review_edl.py show/approve) - refusing to render; --allow-unreviewed overrides")
        print("WARNING: rendering an unreviewed EDL (--allow-unreviewed)", file=sys.stderr)
    segs = T.segments_from_decisions(edl)
    x, sr = sf.read(a.audio, always_2d=False)
    y, info = T.render_audio(x, sr, edl, fill=bool(a.refill_pause_holes))
    hole_report = T.detect_pause_holes(y, sr, floor_db=edl.get("noise_floor_db"), hole_below_floor_db=_H["speech_trim"]["qa"]["hole_below_floor_db"])
    peak = float(np.max(np.abs(y))) if y.size else 0.0
    if peak > 0.999:
        y = y * (0.999 / peak)
    sf.write(a.out_audio, y, sr, subtype="PCM_24")
    log = {"edl": a.edl, "segments": len(segs), "out_audio_s": round(len(y) / sr, 6), "unreviewed": rv.get("status") != "approved", **info, "pause_holes": hole_report}
    if a.video:
        fps = edl.get("fps")
        if not fps:
            sys.exit("EDL has no fps: propose it with --fps for a video source")
        fr = []
        for s in segs:
            f0, f1 = s["srcStart"] * fps, s["srcEnd"] * fps
            if abs(f0 - round(f0)) > 1e-3 or abs(f1 - round(f1)) > 1e-3:
                sys.exit(f"segment {s['id']} is not on the frame grid")
            fr.append((int(round(f0)), int(round(f1)) - 1))
        expr = "+".join(f"between(n\\,{p}\\,{q})" for p, q in fr if q >= p)
        script = Path(a.out_video).with_suffix(".select.txt")
        script.write_text(f"[0:v]select='{expr}',setpts=N/({fps}*TB)[v]", encoding="utf-8")
        cmd = [*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-y", "-filter_complex_threads", "2", "-threads", "2", "-i", a.video, "-threads", "1", "-i", a.out_audio, "-filter_complex_script", str(script),
               "-map", "[v]", "-map", "1:a", "-threads", "2", "-c:v", "libx264", "-crf", str(a.crf), "-preset", "medium", "-pix_fmt", "yuv420p",
               "-r", str(fps), "-c:a", "aac", "-b:a", "320k", "-ar", str(_H["qa_thresholds"]["audio_sample_rate_hz"]), a.out_video]
        subprocess.run(cmd, check=True, timeout=900)
        nf = int(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                                 "stream=nb_read_frames", "-of", "csv=p=0", a.out_video], capture_output=True, text=True, timeout=180).stdout.strip())
        vdur = nf / fps
        log.update(out_video_frames=nf, out_video_s=round(vdur, 6), av_diff_frames=round(abs(vdur - len(y) / sr) * fps, 3))
        print(json.dumps(log))
        sys.exit(0 if log["av_diff_frames"] < 1.0 else 1)
    print(json.dumps(log))
