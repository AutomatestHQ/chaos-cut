#!/usr/bin/env python3
"""Conform one shot insert (footage or capture) into a deterministic 60p clip sized to its rect.

Footage: cover-crop to WxH + 60 fps CFR from src_in for the exact frame count (capped at <= 3.0 s).
Capture: frame-exact time-lapse at any positive rate R via setpts + fps=60, then cover-crop to WxH.
Outputs into the shot work dir (never system temp). Same input produces byte-identical frames and hashes.
"""
import argparse
import hashlib
import math
import os
from pathlib import Path
import subprocess
import sys

_SCRIPTS_DIR = Path(__file__).resolve().parents[2] / 'scripts'
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import house_standards  # noqa: E402

MAX_FOOTAGE_SECONDS = 3.0


def _reject_tmp(path: str) -> None:
    real = os.path.realpath(path)
    sys_tmp = chr(47) + 'tmp'
    if real == sys_tmp or real.startswith(sys_tmp + '/'):
        raise ValueError(f'refusing to write conformed insert under system temp dir: {path}')


def _probe_frame_count(path: str) -> int:
    proc = subprocess.run(
        [
            'ffprobe',
            '-v', 'error',
            '-count_packets',
            '-select_streams', 'v:0',
            '-show_entries', 'stream=nb_read_packets',
            '-of', 'csv=p=0',
            path,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    txt = proc.stdout.strip()
    return int(txt) if txt.isdigit() else 0


def frames_sha256(path: str) -> str:
    """Return the SHA-256 hex digest of all decoded RGB24 frames of a video clip."""
    with subprocess.Popen(
        ['ffmpeg', '-v', 'error', '-i', path, '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
        stdout=subprocess.PIPE,
    ) as proc:
        h = hashlib.sha256()
        assert proc.stdout is not None
        while True:
            chunk = proc.stdout.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
        proc.stdout.close()
        rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f'ffmpeg rawvideo decode failed ({rc}) for {path}')
    return h.hexdigest()


def _resolve_mp4_encode_args(width: int, height: int, fps: int, allow_cpu_fallback: bool) -> list[str]:
    odd_dims = (width % 2 != 0 or height % 2 != 0)
    cpu_permitted = bool(allow_cpu_fallback or not house_standards.is_strict_gpu_mode())
    if odd_dims and not cpu_permitted:
        raise ValueError(
            f'odd dimensions {width}x{height} require yuv444p which h264_nvenc does not support for .mp4; '
            'use .mkv (lossless FFV1) or pass --allow-cpu-fallback'
        )
    enc_args = house_standards.resolve_final_encode_args(
        fps,
        allow_cpu_fallback=allow_cpu_fallback,
        force_cpu=odd_dims,
        crf_override='12',
        cq_override='12',
        strip_movflags=False,
    )
    if house_standards.is_codec_selected(enc_args, house_standards.get('encode.final.cpu_fallback_codec')):
        if odd_dims:
            enc_args = house_standards.replace_cli_opt(enc_args, '-pix_fmt', 'yuv444p')
            enc_args = house_standards.replace_cli_opt(enc_args, '-profile:v', 'high444')
        enc_args = house_standards.append_bitexact_flags(enc_args)
    return enc_args


def conform_insert(
    src: str,
    out: str,
    kind: str,
    width: int = 1920,
    height: int = 1080,
    fps: int = 60,
    frames: int | None = None,
    duration: float | None = None,
    src_in: float = 0.0,
    rate: float = 1.0,
    allow_cpu_fallback: bool = False,
) -> str:
    """Conform one insert clip deterministically and return `out`."""
    _reject_tmp(out)
    if not os.path.isfile(src):
        raise FileNotFoundError(f'insert source not found: {src}')
    if kind not in ('footage', 'capture'):
        raise ValueError(f'invalid insert kind: {kind!r}')
    if width <= 0 or height <= 0:
        raise ValueError(f'invalid target dimensions: {width}x{height}')
    if fps <= 0:
        raise ValueError(f'invalid fps: {fps}')
    if not math.isfinite(src_in) or src_in < 0:
        raise ValueError(f'invalid src_in: {src_in}')

    if frames is None:
        if duration is None or not math.isfinite(duration) or duration <= 0:
            raise ValueError('either positive frames or positive duration is required')
        frames = int(round(duration * fps))
    if frames <= 0:
        raise ValueError(f'frames must be positive, got {frames}')

    if kind == 'footage':
        if frames > int(round(MAX_FOOTAGE_SECONDS * fps)):
            raise ValueError(
                f'footage insert ({frames} frames at {fps} fps = {frames / fps:.3f}s) '
                f'exceeds {MAX_FOOTAGE_SECONDS:.1f}s limit'
            )
        eff_rate = 1.0
    else:
        if not math.isfinite(rate) or rate <= 0:
            raise ValueError(f'capture rate must be a positive finite number, got {rate}')
        eff_rate = float(rate)

    ext = os.path.splitext(out)[1].lower()
    if ext == '.mp4':
        mp4_enc_args = _resolve_mp4_encode_args(width, height, fps, allow_cpu_fallback)
    else:
        mp4_enc_args = None

    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)

    # Quarter-frame bias before round=up makes output frame k land on source frame round(R*k)
    # without container timebase jitter (e.g. Matroska 1/1000 ms rounding) or round=near midpoint drift.
    rate_str = f'{eff_rate:.12g}'
    vf = (
        f"settb=1/1000000,"
        f"setpts='(PTS-STARTPTS-if(isnan(FR),0,0.25/(FR*TB)))/{rate_str}',"
        f"fps={fps}:round=up,"
        f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={width}:{height},"
        f"setsar=1"
    )
    if ext == '.mp4':
        vf += ',scale=out_color_matrix=bt709:out_range=tv'

    cmd = ['ffmpeg', '-v', 'error', '-y']
    if src_in > 0:
        cmd += ['-ss', f'{src_in:.6f}']
    cmd += [
        '-i', src,
        '-an', '-sn', '-dn',
        '-vf', vf,
        '-frames:v', str(frames),
    ]

    if ext == '.mp4':
        assert mp4_enc_args is not None
        cmd += [*mp4_enc_args, out]
    else:
        # Lossless FFV1 in MKV: exact pixels, arbitrary WxH, fast CPU encode, byte-identical.
        cmd += [
            '-threads', '1',
            '-fflags', '+bitexact',
            '-flags:v', '+bitexact',
            '-map_metadata', '-1',
            '-c:v', 'ffv1',
            '-level', '3',
            '-g', '1',
            '-slicecrc', '0',
            '-pix_fmt', 'bgr0',
            out,
        ]

    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f'ffmpeg conform failed ({res.returncode}): {res.stderr.strip()}')

    got_frames = _probe_frame_count(out)
    if got_frames != frames:
        raise RuntimeError(
            f'conformed insert {out} has {got_frames} frames, expected {frames} '
            f'(source {src} may be too short for src_in={src_in}, rate={eff_rate})'
        )
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description='Conform one shot insert into a deterministic 60p clip.')
    ap.add_argument('--src', required=True, help='Source footage or capture video path')
    ap.add_argument('--kind', required=True, choices=('footage', 'capture'))
    ap.add_argument('--out', required=True, help='Output clip path inside shot work dir (never system temp)')
    ap.add_argument('--width', type=int, default=1920)
    ap.add_argument('--height', type=int, default=1080)
    ap.add_argument('--fps', type=int, default=60)
    ap.add_argument('--frames', type=int, default=None, help='Exact output frame count')
    ap.add_argument('--duration', type=float, default=None, help='Output duration in seconds (if --frames omitted)')
    ap.add_argument('--src-in', type=float, default=0.0, help='Source start time in seconds')
    ap.add_argument('--rate', type=float, default=1.0, help='Time-lapse speed factor (capture only)')
    ap.add_argument('--allow-cpu-fallback', action='store_true', help='Explicitly permit CPU libx264 fallback for .mp4 when NVENC is unavailable')
    a = ap.parse_args()
    try:
        conform_insert(
            src=a.src,
            out=a.out,
            kind=a.kind,
            width=a.width,
            height=a.height,
            fps=a.fps,
            frames=a.frames,
            duration=a.duration,
            src_in=a.src_in,
            rate=a.rate,
            allow_cpu_fallback=a.allow_cpu_fallback,
        )
    except (RuntimeError, ValueError, FileNotFoundError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(f'conformed {a.kind} -> {a.out} ({a.width}x{a.height} @{a.fps}fps)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
