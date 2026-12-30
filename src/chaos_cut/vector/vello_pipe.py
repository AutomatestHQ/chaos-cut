"""CPU RGBA compositor helpers. `render_scene_pipe` invokes the Rust `cc-vello-pipe` binary; `raster_frames` provides a deterministic Python fallback."""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
from pathlib import Path
from typing import Any

from .typst_compiler import raster_plate

REPO_ROOT = Path(__file__).resolve().parents[3]
MAX_TOTAL_RAW_BYTES = 256 * 1024 * 1024


class VelloPipeError(RuntimeError):
    """Raised when the cc-vello-pipe binary exits non-zero or is unavailable."""

    def __init__(self, message: str, *, returncode: int | None = None, stderr: str = "") -> None:
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


def find_vello_pipe_binary() -> Path | None:
    """Locate a built cc-vello-pipe executable via CC_VELLO_PIPE_BIN, local target/, or PATH."""
    env_bin = os.environ.get("CC_VELLO_PIPE_BIN", "").strip()
    if env_bin:
        cand = Path(env_bin)
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
        return None
    for profile in ("release", "debug"):
        cand = REPO_ROOT / "rust" / "cc-vello-pipe" / "target" / profile / "cc-vello-pipe"
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
    found = shutil.which("cc-vello-pipe")
    return Path(found) if found else None


def render_scene_pipe(
    scene: dict[str, Any] | bytes | str,
    *,
    fmt: str = "raw",
    binary: str | Path | None = None,
    checksum: bool = False,
    timeout: float = 30.0,
) -> tuple[bytes, str]:
    """Pipe a scene JSON payload through cc-vello-pipe and return (stdout_bytes, stderr_text)."""
    if fmt not in ("raw", "png"):
        raise ValueError(f"Unsupported format {fmt!r}; expected 'raw' or 'png'")
    exe = Path(binary) if binary is not None else find_vello_pipe_binary()
    if exe is None or not exe.is_file() or not os.access(exe, os.X_OK):
        raise FileNotFoundError("cc-vello-pipe executable not found; build rust/cc-vello-pipe first")
    if isinstance(scene, bytes):
        payload = scene
    elif isinstance(scene, str):
        payload = scene.encode("utf-8")
    else:
        payload = json.dumps(scene, separators=(",", ":")).encode("utf-8")

    argv = [str(exe), "--scene-stdin", "--format", fmt]
    if checksum:
        argv.append("--checksum")
    proc = subprocess.run(
        argv,
        input=payload,
        capture_output=True,
        check=False,
        shell=False,
        timeout=timeout,
    )
    stderr_text = proc.stderr.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        raise VelloPipeError(
            f"cc-vello-pipe exited with code {proc.returncode}: {stderr_text.strip()}",
            returncode=proc.returncode,
            stderr=stderr_text,
        )
    if len(proc.stdout) > MAX_TOTAL_RAW_BYTES:
        raise VelloPipeError(
            f"cc-vello-pipe stdout {len(proc.stdout)} exceeds cap {MAX_TOTAL_RAW_BYTES}",
            returncode=0,
            stderr=stderr_text,
        )
    return proc.stdout, stderr_text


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
