#!/usr/bin/env python3
"""
retro Formula v6 — B-Roll Logo & Trailer Bumper Sanitizer:
Automatically trims trailer intro/outro logo slates (skips first 3.5s & cuts last 7.0s of trailers),
splits around black fade-outs (where Xbox / PlayStation / Switch / ESRB end-slates hide, e.g. 0:36 bug),
strips 100% of original audio (-an), enforces >= 720p uncropped quality, and conforms without cropping.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import house_standards  # noqa: E402


def sanitize_broll(in_video: str, out_video: str, skip_head: float = 3.5, cut_tail: float = 7.0, allow_cpu_fallback: bool = False):
    info = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", in_video],
            timeout=30,
        )
    )
    dur = float(info["format"]["duration"])
    vstream = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
    height = int(vstream.get("height") or 0)
    min_h = int(house_standards.get("broll.min_height_px"))
    if height < min_h:
        raise ValueError(f"B-roll height {height}px < minimum {min_h}px (720p floor): {in_video}")
    # For short (<12s) pure gameplay clips, use gentle 0.5s/1.0s trims; for trailers (>=20s), trim full head/tail bumpers
    sh = skip_head if dur >= 20.0 else min(0.5, dur * 0.05)
    ct = cut_tail if dur >= 20.0 else min(1.2, dur * 0.12)
    safe_dur = max(2.0, dur - sh - ct)

    # Detect any mid-clip black fade-outs (logo transitions!) inside the safe window
    bd = subprocess.run(
        ["nice", "-n", "10", "ffmpeg", "-nostdin", "-threads", "7", "-filter_threads", "7", "-ss", str(sh), "-t", str(safe_dur), "-i", in_video,
         "-vf", "blackdetect=d=0.15:pix_th=0.12", "-an", "-f", "null", "-"],
        capture_output=True, text=True, timeout=180,
    ).stderr
    black_starts = [float(m) for m in re.findall(r"black_start:([0-9.]+)", bd)]
    # Stop before any trailing black fade-out slate
    for bs in black_starts:
        if bs > safe_dur * 0.55:
            safe_dur = max(2.0, bs - 0.25)
            break

    # Conforms with house encode.final preset via resolve_final_encode_args
    enc_args = house_standards.resolve_final_encode_args(30, allow_cpu_fallback=allow_cpu_fallback)
    subprocess.run(
        [
            "nice", "-n", "10", "ffmpeg", "-nostdin", "-y", "-threads", "7", "-filter_threads", "7", "-ss", str(round(sh, 2)), "-t", str(round(safe_dur, 2)), "-i", in_video,
            "-an", "-threads", "7",
            "-vf", "fps=30,setsar=1,scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
            *enc_args, out_video,
        ],
        check=True,
        timeout=900,
    )
    print(f"Sanitized uncropped logo-free gameplay ({safe_dur:.2f}s) -> {out_video}")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: trim_clean_broll_no_logos.py <in_clip> <out_clean_silent.mp4> [--allow-cpu-fallback]")
        sys.exit(1)
    sanitize_broll(sys.argv[1], sys.argv[2], allow_cpu_fallback="--allow-cpu-fallback" in sys.argv[3:])
