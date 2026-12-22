"""CPU RGBA compositor. Uses cc-vello-pipe when built; otherwise a deterministic Python raster."""
from __future__ import annotations

import os
import signal
import subprocess

from .typst_compiler import raster_plate


def raster_frames(count: int, *, width: int = 1080, height: int = 1920) -> list[bytes]:
    frame = raster_plate(width=width, height=height)
    return [frame for _ in range(count)]


def stream_rgba(frames: list[bytes], sink) -> int:
    written = 0
    for frame in frames:
        sink.write(frame)
        written += len(frame)
    return written


def spawn_ffmpeg_rawvideo(width: int, height: int, fps: int, out_path: str) -> subprocess.Popen:
    argv = [
        "ffmpeg",
        "-nostdin",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgba",
        "-s",
        f"{width}x{height}",
        "-r",
        str(fps),
        "-i",
        "-",
        "-an",
        out_path,
    ]
    return subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        start_new_session=True,
        shell=False,
    )


def reap_process_group(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)
