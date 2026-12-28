#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Read house numbers from shared/house-standards.json (single source of truth).

Usage: house_standards.py get loudness.true_peak_max_dbtp
       house_standards.py rate-cap FPS
       house_standards.py vram peak_ceiling_gb|gate_mib|guard_mib
       house_standards.py final-encode-args FPS [--allow-cpu-fallback] [--cq N] [--crf N]
       house_standards.py hwaccel-decode-args [--allow-cpu-fallback]
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / "house-standards.json"


def load() -> dict:
    return json.loads(PATH.read_text(encoding="utf-8"))


def get(key: str):
    node = load()
    for part in key.split("."):
        node = node[part]
    return node


def is_cpu_test_mode() -> bool:
    """Return True only when explicit CPU unit-test mode (`CHAOSCUT_ALLOW_CPU_TESTS=1`) is enabled."""
    return os.environ.get("CHAOSCUT_ALLOW_CPU_TESTS", "").strip().lower() in ("1", "true", "yes")


def is_strict_gpu_mode() -> bool:
    """Return True when production strict GPU mode is active (default unless `CHAOSCUT_ALLOW_CPU_TESTS=1`)."""
    raw = os.environ.get("CHAOSCUT_STRICT_GPU", "").strip().lower()
    if raw in ("0", "false", "no"):
        return False
    if raw in ("1", "true", "yes"):
        return True
    return not is_cpu_test_mode()


def cuda_available() -> bool:
    """Return True when an NVIDIA GPU device is accessible via nvidia-smi or PyTorch CUDA."""
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            if subprocess.run([smi, "-L"], capture_output=True, text=True, timeout=5).returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        import torch
        return bool(torch.cuda.is_available())
    except Exception:
        return False


def nvenc_available() -> bool:
    """Return True when FFmpeg supports `h264_nvenc` AND an NVIDIA GPU is present."""
    if not cuda_available():
        return False
    ff = shutil.which("ffmpeg")
    if not ff:
        return False
    try:
        enc = subprocess.run([ff, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=5)
        return enc.returncode == 0 and str(get("encode.final.codec")) in enc.stdout
    except Exception:
        return False


def hwaccel_decode_args(allow_cpu_fallback: bool = False) -> list[str]:
    """Return `-hwaccel cuda` decode args when GPU is active, or `[]` only when CPU fallback is explicitly allowed."""
    if is_cpu_test_mode() and not is_strict_gpu_mode():
        return []
    if cuda_available():
        return shlex.split(str(get("encode.final.hwaccel_decode_args")))
    if allow_cpu_fallback or not is_strict_gpu_mode():
        return []
    raise RuntimeError(
        "CUDA GPU unavailable for `-hwaccel cuda`; refusing silent CPU fallback in production "
        "(pass --allow-cpu-fallback or set CHAOSCUT_ALLOW_CPU_TESTS=1 for CPU-only tests)."
    )


def _replace_cli_opt(args: list[str], flag: str, value: str | None, *, strip_flag: str | None = None) -> list[str]:
    out: list[str] = []
    skip_next = False
    for idx, tok in enumerate(args):
        if skip_next:
            skip_next = False
            continue
        if tok == flag and value is not None and idx + 1 < len(args):
            out.extend([flag, str(value)])
            skip_next = True
        elif strip_flag and tok == strip_flag and idx + 1 < len(args):
            skip_next = True
        else:
            out.append(tok)
    return out


def replace_cli_opt(args: list[str], flag: str, value: str) -> list[str]:
    """Return a copy of `args` with the value following `flag` replaced by `value`."""
    return _replace_cli_opt(args, flag, str(value))


def is_codec_selected(args: list[str], codec: str) -> bool:
    """Return True when the effective (last) `-c:v` flag in `args` selects `codec`."""
    selected: str | None = None
    i = 0
    while i < len(args) - 1:
        if args[i] == "-c:v":
            selected = args[i + 1]
            i += 2
            continue
        i += 1
    return selected == codec


def _enable_signed_flag(spec: str, flag_name: str) -> str:
    tokens = re.findall(r"[+-]?[^+-]+", spec)
    matching = [t for t in tokens if t.lstrip("+-") == flag_name]
    if matching and not matching[-1].startswith("-"):
        return spec
    return f"{spec}+{flag_name}"


def append_bitexact_flags(args: list[str]) -> list[str]:
    """Append deterministic single-threaded bitexact flags, enabling `+bitexact` in any existing `-flags`/`:v` and `-fflags`."""
    out = list(args)
    last_flag_idx: int | None = None
    last_fflag_idx: int | None = None
    for i in range(len(out) - 1):
        if out[i] in ("-flags", "-flags:v"):
            last_flag_idx = i
        elif out[i] == "-fflags":
            last_fflag_idx = i
    extra: list[str] = []
    if last_flag_idx is not None:
        out[last_flag_idx + 1] = _enable_signed_flag(out[last_flag_idx + 1], "bitexact")
    else:
        extra.extend(["-flags:v", "+bitexact"])
    if last_fflag_idx is not None:
        out[last_fflag_idx + 1] = _enable_signed_flag(out[last_fflag_idx + 1], "bitexact")
    else:
        extra.extend(["-fflags", "+bitexact"])
    if "-threads" not in out:
        extra.extend(["-threads", "1"])
    if "-map_metadata" not in out:
        extra.extend(["-map_metadata", "-1"])
    return [*out, *extra]


def resolve_final_encode_args(
    fps: float,
    *,
    allow_cpu_fallback: bool = False,
    force_cpu: bool = False,
    crf_override: str | int | None = None,
    cq_override: str | int | None = None,
    strip_movflags: bool = False,
) -> list[str]:
    """Resolve production NVENC `encode.final` args + VBV caps; refuse silent CPU fallback unless opted in."""
    cpu_test_override = is_cpu_test_mode() and not is_strict_gpu_mode()
    cpu_permitted = bool(allow_cpu_fallback or force_cpu or not is_strict_gpu_mode())
    use_nvenc = (not force_cpu) and (not cpu_test_override) and nvenc_available()
    if use_nvenc:
        base = shlex.split(str(get("encode.final.ffmpeg_args")))
        cq_val = str(cq_override) if cq_override is not None else None
        out = _replace_cli_opt(base, "-cq", cq_val, strip_flag="-movflags" if strip_movflags else None)
        return [*out, *encode_rate_cap(fps)]
    if not cpu_permitted:
        raise RuntimeError(
            f"Hardware encoder {get('encode.final.codec')} unavailable; refusing silent CPU "
            f"{get('encode.final.cpu_fallback_codec')} fallback in production "
            "(pass --allow-cpu-fallback or set CHAOSCUT_ALLOW_CPU_TESTS=1 for CPU-only tests)."
        )
    base = shlex.split(str(get("encode.final.cpu_fallback_ffmpeg_args")))
    crf_val = str(crf_override) if crf_override is not None else None
    out = _replace_cli_opt(base, "-crf", crf_val, strip_flag="-movflags" if strip_movflags else None)
    return [*out, *encode_rate_cap(fps)]


def vram_limits() -> dict:
    """VRAM limit in every unit, derived from the single key workstation.vram.peak_ceiling_gb (Course Producer O13)."""
    v = get("workstation.vram")
    gb = float(v["peak_ceiling_gb"])
    gate = int(round(gb * float(v["gate_mib_per_gb"])))
    return {"peak_ceiling_gb": gb, "gate_mib": gate, "guard_mib": gate - int(v["guard_margin_mib"])}


def encode_rate_cap(fps: float) -> list[str]:
    """-maxrate/-bufsize for the final encode, by output fps (house encode.final.maxrate_*fps / bufsize_*fps)."""
    k = "60fps" if float(fps) >= 50 else "30fps"
    return ["-maxrate", str(get(f"encode.final.maxrate_{k}")), "-bufsize", str(get(f"encode.final.bufsize_{k}"))]


def audio_bitrate() -> str:
    """AAC bitrate of the final encode, e.g. the bitrate token in house encode.final.audio ('aac <bitrate> <rate> kHz')."""
    return str(get("encode.final.audio")).split()[1]


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[1] == "final-encode-args":
        import argparse
        ap = argparse.ArgumentParser(prog="house_standards.py final-encode-args")
        ap.add_argument("fps", type=float)
        ap.add_argument("--allow-cpu-fallback", action="store_true")
        ap.add_argument("--force-cpu", action="store_true")
        ap.add_argument("--cq", default=None)
        ap.add_argument("--crf", default=None)
        ap.add_argument("--strip-movflags", action="store_true")
        a = ap.parse_args(argv[2:])
        try:
            args = resolve_final_encode_args(
                a.fps,
                allow_cpu_fallback=a.allow_cpu_fallback,
                force_cpu=a.force_cpu,
                crf_override=a.crf,
                cq_override=a.cq,
                strip_movflags=a.strip_movflags,
            )
            print(" ".join(args))
            return 0
        except RuntimeError as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if len(argv) >= 2 and argv[1] == "hwaccel-decode-args":
        import argparse
        ap = argparse.ArgumentParser(prog="house_standards.py hwaccel-decode-args")
        ap.add_argument("--allow-cpu-fallback", action="store_true")
        a = ap.parse_args(argv[2:])
        try:
            print(" ".join(hwaccel_decode_args(allow_cpu_fallback=a.allow_cpu_fallback)))
            return 0
        except RuntimeError as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if len(argv) == 2 and argv[1] == "strict-gpu":
        print("1" if is_strict_gpu_mode() else "0")
        return 0
    if len(argv) == 3 and argv[1] == "rate-cap":
        print(" ".join(encode_rate_cap(float(argv[2]))))
        return 0
    if len(argv) == 3 and argv[1] == "vram" and argv[2] in ("peak_ceiling_gb", "gate_mib", "guard_mib"):
        print(vram_limits()[argv[2]])
        return 0
    if len(argv) != 3 or argv[1] != "get":
        print(__doc__.strip(), file=sys.stderr)
        return 2
    try:
        value = get(argv[2])
    except KeyError:
        print(f"unknown key: {argv[2]}", file=sys.stderr)
        return 2
    print(json.dumps(value) if isinstance(value, (dict, list)) else value)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
