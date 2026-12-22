#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Direct 10-bit Single-Pass Compositor (`--single-pass-overlay`, ChaosCut v4.2).

Composites a transparent Remotion RGBA/ProRes-4444 overlay track (`--props='{"pass":"overlays"}'`)
directly over a 10-bit `FFV1` (`yuv444p10le`) denoised/light-wrapped presenter base plate + optional
24-bit PCM master audio bus in ONE house `encode.final` NVENC GPU BT.709 encode (`retro_lossy_generations=1`).
"""
from __future__ import annotations

import argparse
import json
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
if str(REPO_ROOT / "shared/scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))

import house_standards  # noqa: E402
import lossy_generation  # noqa: E402


def _probe_fps(video_path: Path) -> float:
    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=r_frame_rate",
            "-of",
            "csv=p=0",
            str(video_path),
        ],
        text=True,
        timeout=30,
    ).strip()
    num, _, den = out.splitlines()[0].partition("/")
    return float(num) / max(1.0, float(den or 1.0))


def composite_10bit_single_pass(
    base_plate: Path,
    overlay_mov: Path,
    out_video: Path,
    *,
    audio_wav: Path | None = None,
    crf: int | None = None,
    cq: int | None = None,
    allow_cpu_fallback: bool = False,
    force_cpu: bool = False,
    lossless_pcm_out: bool = False,
    threads: int = 7,
) -> dict[str, Any]:
    """Composite `overlay_mov` onto `base_plate` in 10-bit `yuv444p10` precision with 1 lossy generation."""
    t0 = time.monotonic()
    if not base_plate.is_file():
        raise FileNotFoundError(f"base_plate not found: {base_plate}")
    if not overlay_mov.is_file():
        raise FileNotFoundError(f"overlay_mov not found: {overlay_mov}")
    if audio_wav is not None and not audio_wav.is_file():
        raise FileNotFoundError(f"audio_wav not found: {audio_wav}")

    fps = _probe_fps(base_plate)
    venc_args = house_standards.resolve_final_encode_args(
        fps,
        allow_cpu_fallback=allow_cpu_fallback,
        force_cpu=force_cpu,
        crf_override=crf,
        cq_override=cq,
        strip_movflags=lossless_pcm_out,
    )
    hwaccel_args = [] if force_cpu else house_standards.hwaccel_decode_args(allow_cpu_fallback=allow_cpu_fallback)

    codec, tag = lossy_generation.probe(str(base_plate))
    next_gen = int(tag) + 1 if str(tag).strip().isdigit() else (1 if codec in lossy_generation.LOSSLESS else 2)
    out_video.parent.mkdir(parents=True, exist_ok=True)

    t_total = min(7, max(1, int(threads)))
    t_fc = min(2, max(1, t_total // 4))
    t_in0 = min(2, max(1, t_total - t_fc - 2)) if t_total >= 5 else 1
    t_in1 = 1
    t_in2 = 1 if audio_wav is not None else 0
    t_out = max(1, t_total - t_fc - t_in0 - t_in1 - t_in2)
    cmd: list[str] = [
        *(["nice", "-n", "10"] if shutil.which("nice") else []),
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-filter_complex_threads",
        str(t_fc),
        "-sws_dither",
        "none",
        *hwaccel_args,
        "-threads",
        str(t_in0),
        "-i",
        str(base_plate),
        "-threads",
        str(t_in1),
        "-i",
        str(overlay_mov),
    ]
    if audio_wav is not None:
        cmd.extend(["-threads", str(t_in2), "-i", str(audio_wav)])

    vf_chain = "[0:v]format=yuv444p10le[b10];[1:v]format=yuva444p10le[o10];[b10][o10]overlay=0:0:eof_action=pass:format=auto,scale=out_color_matrix=bt709:out_range=tv:sws_dither=none,format=yuv420p[v]"
    cmd.extend(["-filter_complex", vf_chain, "-map", "[v]", "-threads", str(t_out)])

    if audio_wav is not None:
        cmd.extend(["-map", "2:a:0"])
        if lossless_pcm_out or out_video.suffix.lower() == ".mkv":
            cmd.extend(["-c:a", "pcm_s24le"])
        else:
            aud_spec = str(house_standards.get("encode.final.audio")).split()
            cmd.extend(["-c:a", aud_spec[0], "-b:a", aud_spec[1]])
    else:
        cmd.extend(["-an"])

    cmd.extend([
        *venc_args,
        "-metadata",
        f"comment=retro_lossy_generations={next_gen}",
        str(out_video),
    ])
    subprocess.run(cmd, check=True, timeout=900)
    return {
        "ok": True,
        "basePlate": str(base_plate),
        "overlay": str(overlay_mov),
        "audioWav": str(audio_wav) if audio_wav else None,
        "output": str(out_video),
        "encoder": venc_args[venc_args.index("-c:v") + 1] if "-c:v" in venc_args else "unknown",
        "crf": crf,
        "cq": cq,
        "fps": round(fps, 3),
        "omgLossyGenerations": next_gen,
        "durationSec": round(time.monotonic() - t0, 3),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Direct 10-bit single-pass FFV1 + Remotion RGBA overlay compositor.")
    ap.add_argument("--base-plate", type=Path, required=True, help="10-bit FFV1 yuv444p10le base visual plate")
    ap.add_argument("--overlay", type=Path, required=True, help="Transparent ProRes 4444 / RGBA overlay layer")
    ap.add_argument("--out", type=Path, required=True, help="Output .mp4 or .mkv path")
    ap.add_argument("--audio-wav", type=Path, default=None, help="Optional lossless 24-bit PCM master bus")
    ap.add_argument("--crf", type=int, default=None)
    ap.add_argument("--cq", type=int, default=None)
    ap.add_argument("--allow-cpu-fallback", action="store_true", help="Allow CPU libx264 fallback when NVENC is unavailable (tests only)")
    ap.add_argument("--lossless-pcm", action="store_true", help="Keep PCM audio (for downstream master_linear.sh)")
    ap.add_argument("--threads", type=int, default=7)
    args = ap.parse_args(argv)
    try:
        rep = composite_10bit_single_pass(
            args.base_plate,
            args.overlay,
            args.out,
            audio_wav=args.audio_wav,
            crf=args.crf,
            cq=args.cq,
            allow_cpu_fallback=args.allow_cpu_fallback,
            lossless_pcm_out=args.lossless_pcm,
            threads=args.threads,
        )
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(rep, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
