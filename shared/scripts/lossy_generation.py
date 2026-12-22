#!/usr/bin/env python3
"""lossy_generation.py get FILE | next FILE | check-plate FILE: lossy-generation bookkeeping for the one-lossy-pass rule.

`get`         prints the retro_lossy_generations count stored in the container `comment` tag (`retro_lossy_generations=N`) of FILE (empty when untagged).
`next`        prints the generation number the NEXT lossy encode of FILE will have: lossless inputs (FFV1, raw, PNG, ...) -> 1;
              tagged lossy files -> tag + 1; untagged lossy files (e.g. a Remotion render) -> 2 (the file itself counts as generation 1).
`check-plate` audits a pre-Remotion staged presenter plate (aroll_studio.* / aroll_wrapped.mkv) and exits 0 only if lossless or tagged near-lossless (<= 1).
Use: ffmpeg ... -metadata comment=retro_lossy_generations=$(python3 shared/scripts/lossy_generation.py next IN) ...
The QA gate fails when the tag exceeds qa_thresholds.max_lossy_generations."""
import json, re, subprocess, sys

LOSSLESS = {"ffv1", "rawvideo", "png", "huffyuv", "utvideo", "qtrle", "pcm_s16le", "pcm_s24le", "pcm_f32le", "flac"}


def probe(path):
    j = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags:stream=codec_type,codec_name", "-of", "json", path], capture_output=True, text=True, timeout=30).stdout or "{}")
    codecs = [s.get("codec_name") for s in j.get("streams", []) if s.get("codec_type") == "video"] or [s.get("codec_name") for s in j.get("streams", [])]
    tags = {k.lower(): v for k, v in (j.get("format", {}).get("tags") or {}).items()}
    # MP4 keeps only known keys, so the count rides in the standard `comment` tag as `retro_lossy_generations=N` (MKV may use its own key).
    m = re.search(r"retro_lossy_generations=(\d+)", tags.get("comment", ""))
    return (codecs[0] if codecs else None), (m.group(1) if m else tags.get("retro_lossy_generations", ""))


def audit_pre_remotion_plate(path):
    """Verify a pre-Remotion staged plate (aroll_studio / aroll_wrapped) is lossless or tagged near-lossless (gen <= 1)."""
    codec, tag = probe(str(path))
    if codec is None:
        return {"ok": False, "path": str(path), "codec": None, "lossy_generations": None, "reason": "no video stream"}
    if codec in LOSSLESS:
        return {"ok": True, "path": str(path), "codec": codec, "lossy_generations": 0, "lossless": True}
    if str(tag).strip().isdigit():
        gen = int(str(tag).strip())
        return {
            "ok": gen <= 1,
            "path": str(path),
            "codec": codec,
            "lossy_generations": gen,
            "lossless": gen == 0,
            "reason": "" if gen <= 1 else f"pre-Remotion plate already at retro_lossy_generations={gen} > 1",
        }
    return {
        "ok": False,
        "path": str(path),
        "codec": codec,
        "lossy_generations": None,
        "lossless": False,
        "reason": f"untagged lossy pre-Remotion plate ({codec}); stage lossless FFV1/constqp-0 or tagged constqp-6",
    }


def build_pre_remotion_stage_cmd(src_path, out_path, *, lossless=False, use_nvenc=True, threads=7):
    """Build FFmpeg command staging pre-Remotion aroll_studio at lossless (qp 0 / FFV1) or near-lossless (constqp qp 6)."""
    out_s = str(out_path)
    t_cap = str(max(1, min(7, int(threads))))
    cmd = ["nice", "-n", "10", "ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", t_cap, "-filter_threads", t_cap, "-sws_dither", "none", "-i", str(src_path), "-threads", t_cap]
    if out_s.lower().endswith(".mkv") and lossless:
        return cmd + ["-c:v", "ffv1", "-level", "3", "-pix_fmt", "yuv444p10le", "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-an", out_s]
    qp = "0" if lossless else "6"
    gen = "0" if lossless else "1"
    cmd += ["-vf", "scale=out_color_matrix=bt709:out_range=tv:sws_dither=none,format=yuv420p"]
    if use_nvenc:
        if lossless:
            cmd += ["-c:v", "h264_nvenc", "-preset", "p7", "-tune", "lossless", "-rc", "constqp", "-qp", "0", "-pix_fmt", "yuv420p", "-g", "15", "-bf", "0"]
        else:
            cmd += ["-c:v", "h264_nvenc", "-preset", "p7", "-tune", "hq", "-rc", "constqp", "-qp", qp, "-profile:v", "high", "-pix_fmt", "yuv420p", "-g", "15", "-bf", "0"]
    else:
        cmd += ["-c:v", "libx264", "-preset", "slow", "-qp", qp, "-profile:v", "high", "-pix_fmt", "yuv420p", "-g", "15", "-bf", "0"]
    return cmd + ["-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-movflags", "+faststart", "-an", "-metadata", f"comment=retro_lossy_generations={gen}", out_s]


def main(argv):
    if len(argv) != 2 or argv[0] not in ("get", "next", "check-plate"):
        print(__doc__, file=sys.stderr); return 2
    if argv[0] == "check-plate":
        rep = audit_pre_remotion_plate(argv[1])
        print(json.dumps(rep))
        return 0 if rep["ok"] else 1
    codec, tag = probe(argv[1])
    if argv[0] == "get":
        print(tag); return 0
    if tag.strip().isdigit():
        print(int(tag) + 1)
    elif codec in LOSSLESS:
        print(1)
    else:
        print(2)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
