"""Tiny streaming ffmpeg frame reader/writer shared by the matte scripts (gray or rgb24, one frame in memory at a time).

QA/analysis reader: if CUDA hwaccel decoding is unavailable or fails at decode time, falls back to software CPU decode
with an explicit diagnostic logged to stderr (never crashes with "CUDA decoder not available")."""
import os, shutil, subprocess, sys
import numpy as np

_CUDA_HWACCEL_AVAILABLE = None
_CUDA_PROBE_LOGGED = False


def _clamp_threads(threads):
    return max(1, min(7, int(threads)))


def _ffmpeg_prefix(threads, filter_threads=None):
    t_cap = str(_clamp_threads(threads))
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-threads", t_cap]
    if filter_threads is not None:
        cmd += ["-filter_threads", str(_clamp_threads(filter_threads))]
    if shutil.which("nice"):
        cmd = ["nice", "-n", "10", *cmd]
    return cmd


def _hwaccel_args_for(path):
    global _CUDA_HWACCEL_AVAILABLE, _CUDA_PROBE_LOGGED
    mode = os.environ.get("VP_FFMPEG_HWACCEL", "auto").strip().lower()
    if mode == "none":
        return []
    if not str(path).lower().endswith((".mp4", ".mov", ".m4v")):
        return []
    if _CUDA_HWACCEL_AVAILABLE is None:
        ok = False
        reason = "nvidia-smi not found"
        if shutil.which("nvidia-smi"):
            try:
                nv = subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True, timeout=30)
                if nv.returncode != 0:
                    reason = f"nvidia-smi exit {nv.returncode}"
                else:
                    hw = subprocess.run(["ffmpeg", "-hide_banner", "-hwaccels"], capture_output=True, text=True, timeout=30)
                    if hw.returncode != 0:
                        reason = f"ffmpeg -hwaccels exit {hw.returncode}"
                    elif "cuda" in hw.stdout.lower().split():
                        ok = True
                        reason = ""
                    else:
                        reason = "cuda not listed in ffmpeg -hwaccels"
            except (OSError, subprocess.SubprocessError) as exc:
                reason = f"CUDA probe error: {exc}"
        _CUDA_HWACCEL_AVAILABLE = ok
        if not ok and not _CUDA_PROBE_LOGGED:
            _CUDA_PROBE_LOGGED = True
            print(f"[vio] INFO: CUDA hwaccel unavailable ({reason}); using software CPU decode for QA/analysis", file=sys.stderr)
    return ["-hwaccel", "cuda"] if _CUDA_HWACCEL_AVAILABLE else []


def probe_wh(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", path], capture_output=True, text=True, check=True, timeout=30).stdout
    w, h = map(int, out.strip().split(",")[:2])
    return w, h


def _spawn_reader(path, w, h, pix, hwaccel_args, threads):
    t_total = _clamp_threads(threads)
    t_in = max(1, t_total // 2) if t_total >= 2 else 1
    t_filt = max(1, t_total - t_in) if t_total >= 2 else 1
    cmd = [
        *_ffmpeg_prefix(t_in, filter_threads=t_filt),
        "-sws_dither", "none",
        *hwaccel_args,
        "-i", path,
        "-vf", f"scale={w}:{h}:flags=lanczos:sws_dither=none",
        "-f", "rawvideo", "-pix_fmt", pix, "-",
    ]
    return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def _close_reader(p):
    err = ""
    try:
        if p.stdout is not None:
            p.stdout.close()
    finally:
        try:
            if p.stderr is not None:
                err = p.stderr.read().decode("utf-8", errors="replace").strip()
                p.stderr.close()
        finally:
            rc = p.wait()
    return rc, err


def read_frames(path, w, h, pix="gray", threads=2):
    ch = 1 if pix == "gray" else 3
    n = w * h * ch
    hwaccel_args = _hwaccel_args_for(path)
    p = _spawn_reader(path, w, h, pix, hwaccel_args, threads)
    yielded = 0
    stream_eof = False
    fallback_needed = False
    try:
        while True:
            b = p.stdout.read(n)
            if len(b) < n:
                stream_eof = True
                break
            a = np.frombuffer(b, np.uint8)
            yielded += 1
            yield a.reshape(h, w) if ch == 1 else a.reshape(h, w, 3)
    finally:
        rc, err = _close_reader(p)
        if hwaccel_args and rc != 0 and stream_eof:
            fallback_needed = True
            reason = err[:240] if err else f"exit {rc}"
            print(f"[vio] WARN: CUDA decode failed for {path} ({reason}); falling back to software CPU decode", file=sys.stderr)
        elif rc != 0 and err and stream_eof:
            print(f"[vio] WARN: ffmpeg decode exited {rc} for {path}: {err[:240]}", file=sys.stderr)
    if not fallback_needed:
        return
    p2 = _spawn_reader(path, w, h, pix, [], threads)
    try:
        skipped = 0
        while True:
            b = p2.stdout.read(n)
            if len(b) < n:
                break
            if skipped < yielded:
                skipped += 1
                continue
            a = np.frombuffer(b, np.uint8)
            yield a.reshape(h, w) if ch == 1 else a.reshape(h, w, 3)
    finally:
        rc2, err2 = _close_reader(p2)
        if rc2 != 0:
            print(f"[vio] WARN: software CPU decode exited {rc2} for {path}: {err2[:240]}", file=sys.stderr)


def writer(path, w, h, pix="gray", fps="30", threads=3):
    # Lossless intermediate (FFV1 in .mkv); the single lossy pass happens at the house final encode.
    t_cap = str(_clamp_threads(threads))
    cmd = [
        *_ffmpeg_prefix(t_cap),
        "-y", "-f", "rawvideo", "-pix_fmt", pix, "-s", f"{w}x{h}", "-r", fps,
        "-i", "-", "-c:v", "ffv1", "-level", "3", path,
    ]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE)
