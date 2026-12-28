"""Pick the ASR profile from the house file (key `asr`): GPU large-v3 int8_float16 or the CPU medium fallback.
GPU is preferred (owner t80u, 2026-12-12). Auto mode asks the gpu-watch scheduler (skills/gpu-watch): a job of
asr.gpu.vram_mib_measured MiB with the CPU lane allowed. The scheduler reads the watcher snapshot when it is fresh, otherwise one
direct nvidia-smi reading; a transient failed reading is retried for workstation.watch.unknown_wait_s; GPU busy waits workstation.watch.gpu_wait_s.
It picks the GPU when the VRAM fits under the workstation.vram guard after other leases (required free = total - guard + model, never
below asr.gpu.free_vram_mib_min) and the box is not hot. Unknown VRAM never keeps the GPU (Course Producer P1): after the wait window the
scheduler chooses the CPU lane and the reason is returned. An explicit --device cuda bypasses the VRAM check.
Pure helper (no heavy imports) so it can be tested without faster-whisper. Rules: cards/aspects/captions-ar-en.md."""
import os, subprocess, sys, time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "../../../shared/scripts"))
sys.path.insert(0, os.path.join(_HERE, "../../gpu-watch/scripts"))
import house_standards  # noqa: E402
from gpuwatch import sched as gpusched  # noqa: E402


def cuda_available() -> bool:
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


class _NoTool(Exception):
    pass


_LAST = {"missing": False}   # set by vram_mib() when nvidia-smi does not exist (a permanent failure, not worth retrying)


def free_vram_mib():
    """Free MiB on GPU 0 from nvidia-smi, or None when it cannot be read."""
    v = vram_mib()
    return None if v is None else v[0]


def vram_mib():
    """(free, total) MiB on GPU 0 from nvidia-smi, or None when it cannot be read (missing binary, non-zero exit, bad output).
    A missing binary also sets _LAST["missing"] so the scheduler does not retry it."""
    _LAST["missing"] = False
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=memory.free,memory.total", "--format=csv,noheader,nounits", "-i", "0"], capture_output=True, text=True, timeout=10)
        if r.returncode != 0 or not r.stdout.strip():
            return None
        free, total = (int(x.strip()) for x in r.stdout.strip().splitlines()[0].split(",")[:2])
        return free, total
    except FileNotFoundError:
        _LAST["missing"] = True
        return None
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def required_free_mib(total_mib: int) -> int:
    """Free MiB needed before loading the GPU model so used + model peak stays <= the guard (workstation.vram), at least asr.gpu.free_vram_mib_min."""
    guard = house_standards.vram_limits()["guard_mib"]
    model = int(house_standards.get("asr.gpu.vram_mib_measured"))
    return max(int(house_standards.get("asr.gpu.free_vram_mib_min")), total_mib - guard + model)


def _direct_snapshot(clock=time.time):
    """Minimal gpuwatch snapshot from one nvidia-smi reading (no watcher installed). gpu.state unknown when unreadable."""
    lim = house_standards.vram_limits()
    th = house_standards.get("workstation.thermal")
    base = {"ts": clock(), "state": "ok", "thermal": {"hottest_c": None}, "cpu": {},
            "limits": {"guard_mib": lim["guard_mib"], "gate_mib": lim["gate_mib"], "pause_c": th["pause_c"], "resume_c": th["resume_c"], "abort_c": th["abort_c"],
                       "workers_when_shared": th["workers_when_shared"]}}
    _LAST["missing"] = False
    reading = vram_mib()
    if reading is None and _LAST["missing"]:
        return dict(base, state="unknown", gpu={"state": "unknown", "reason": "nvidia-smi not found", "permanent": True})
    if reading is None:
        return dict(base, state="unknown", gpu={"state": "unknown", "reason": "nvidia-smi query failed (non-zero exit or unparsable output)"})
    free, total = reading
    return dict(base, gpu={"state": "ok", "vram_free_mib": free, "vram_total_mib": total, "vram_used_mib": total - free, "procs": None})


def scheduler_pick(model_mib: int, sleep=time.sleep, clock=time.time, snap_reader=None):
    """Ask gpu-watch: returns (use_gpu, reason, free, total). Waits per workstation.watch.unknown_wait_s / gpu_wait_s; no lease is taken."""
    def reader():
        s = gpusched.read_snapshot()
        if s is None:
            s = _direct_snapshot(clock)
        return s
    reader_fn = snap_reader or reader
    seen = {}

    def tracking():
        s = reader_fn()
        seen["s"] = s
        if s and (s.get("gpu") or {}).get("permanent"):
            raise _NoTool()
        return s
    job = gpusched.Job(name="asr", vram_mib=model_mib, gpu=True, cpu=True, thermal_cost="med", advisory=True)   # a device pick: VRAM and temperature only; the run itself goes through the queue or the gate
    try:
        dec = gpusched.advise(job, snap_reader=tracking, sleep=sleep, clock=clock)
    except _NoTool:
        return False, "GPU telemetry unavailable (nvidia-smi not found): CPU lane", None, None
    g = (seen.get("s") or {}).get("gpu") or {}
    return dec["action"] in ("gpu", "split"), dec["reason"], g.get("vram_free_mib"), g.get("vram_total_mib")


def pick(device=None, model=None, compute_type=None, cuda=None, free_mib=None, total_mib=None, sleep=time.sleep, clock=time.time, snap_reader=None):
    """Explicit arguments win; otherwise the house profile. Auto mode asks the gpu-watch scheduler (GPU preferred; CPU only when
    the scheduler says the GPU is unavailable after its wait window; unknown VRAM never keeps the GPU). free_mib / total_mib inject
    a reading (tests, callers that measured already); sleep / clock / snap_reader inject time and snapshots for tests. An explicit
    device="cuda" bypasses the VRAM check. Refuses the house-forbidden large-v3 float16 and large-v3 on CPU."""
    asr = house_standards.get("asr")
    reason = None
    if device in (None, "auto"):
        use_gpu = cuda_available() if cuda is None else cuda
        if use_gpu:
            model_mib = int(house_standards.get("asr.gpu.vram_mib_measured"))
            if free_mib is not None:
                free, total = free_mib, total_mib
                if total is None:
                    use_gpu, reason = False, "free VRAM given without the total: CPU fallback"
            else:
                use_gpu, reason, free, total = scheduler_pick(model_mib, sleep=sleep, clock=clock, snap_reader=snap_reader)
                reason = None if use_gpu else reason + " (gpu-watch scheduler)"
            if use_gpu:
                need = required_free_mib(int(total)) if total is not None else None
                if need is None or free is None:
                    use_gpu, reason = False, "free VRAM unknown: CPU fallback"
                elif free < need:
                    use_gpu, reason = False, f"only {free} MiB VRAM free (< {need} needed to stay under the guard): CPU fallback"
    else:
        use_gpu = device == "cuda"
    prof = asr["gpu"] if use_gpu else asr["cpu_fallback"]
    out = {"model": model or prof["model"], "compute_type": compute_type or prof["compute_type"], "device": "cuda" if use_gpu else "cpu"}
    if reason:
        out["reason"] = reason
    if out["device"] == "cuda" and out["model"] == "large-v3" and out["compute_type"] in ("float16", "float32"):
        raise SystemExit("refused: large-v3 float16/float32 on the GPU is not allowed by the house file (asr.forbidden); use int8_float16")
    if out["device"] == "cpu" and out["model"].startswith("large"):
        raise SystemExit("refused: large models on CPU are not allowed by the house file (asr.forbidden); use the medium fallback")
    return out
