#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unified ChaosCut Episode Debugging, Configuration, Quality Metrics & Stage Telemetry Engine.

Produces both a structured JSON manifest (`<stem>.debug_report.json`, schema `chaoscut.episode_debug_report.v1`)
and a human-readable Markdown breakdown (`<stem>.debug_report.md`) inside the episode `output/` directory so
`gdrive_episode_lifecycle.py push` and `complete` upload full debugging & timing artifacts directly alongside the
rendered video in the Google Drive output folder.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import json
import math
import os
import platform
import re
import resource
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import house_standards  # noqa: E402

SCHEMA_VERSION = "chaoscut.episode_debug_report.v1"


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def probe_git_state(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    """Capture git commit SHA, branch, and dirty state without failing outside a git checkout."""
    out: dict[str, Any] = {"sha": "unknown", "branch": "unknown", "dirty": False}
    if not shutil.which("git"):
        return out
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=repo_root, capture_output=True, text=True, check=False, timeout=5
        )
        if sha.returncode == 0 and sha.stdout.strip():
            out["sha"] = sha.stdout.strip()
        br = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if br.returncode == 0 and br.stdout.strip():
            out["branch"] = br.stdout.strip()
        st = subprocess.run(
            ["git", "status", "--porcelain"], cwd=repo_root, capture_output=True, text=True, check=False, timeout=5
        )
        if st.returncode == 0:
            out["dirty"] = bool(st.stdout.strip())
    except (OSError, subprocess.TimeoutExpired):
        pass
    return out


def _read_hwmon_max_temp_c(sys_root: Path = Path("/sys/class/hwmon")) -> float | None:
    if not sys_root.is_dir():
        return None
    temps: list[float] = []
    for hw in sorted(sys_root.glob("hwmon*")):
        for inp in sorted(hw.glob("temp*_input")):
            try:
                milli = int(inp.read_text(encoding="utf-8").strip())
                c = milli / 1000.0
                if 5.0 <= c <= 130.0:
                    temps.append(round(c, 1))
            except (OSError, ValueError):
                continue
    return max(temps) if temps else None


def read_process_rss_mib() -> float | None:
    """Return live process resident set size (VmRSS) in MiB (fallback RUSAGE_SELF only if /proc absent)."""
    status_p = Path("/proc/self/status")
    if status_p.is_file():
        try:
            for line in status_p.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("VmRSS:"):
                    kb = int(line.split()[1])
                    return round(kb / 1024.0, 1)
        except (OSError, ValueError, IndexError):
            pass
    divisor = (1024.0 * 1024.0) if sys.platform == "darwin" else 1024.0
    try:
        ru = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if ru and ru > 0:
            return round(float(ru) / divisor, 1)
    except (OSError, ValueError):
        pass
    return None


def _read_proc_cpu_jiffies(proc_stat: Path = Path("/proc/stat")) -> tuple[int, int] | None:
    if not proc_stat.is_file():
        return None
    try:
        first = proc_stat.read_text(encoding="utf-8", errors="ignore").splitlines()[0]
        parts = first.split()
        if not parts or parts[0] != "cpu" or len(parts) < 5:
            return None
        nums = [int(x) for x in parts[1:]]
        idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
        total = sum(nums)
        return total, total - idle
    except (OSError, ValueError, IndexError):
        return None


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def sample_gpu_telemetry() -> dict[str, Any]:
    """Query live NVIDIA GPU utilization, VRAM used/total, and temp; degrades cleanly to None on CPU-only/CI hosts."""
    empty = {"available": False, "gpu_util_pct": None, "vram_used_mib": None, "vram_total_mib": None, "gpu_temp_c": None}
    if not shutil.which("nvidia-smi"):
        return empty

    def _num(raw: str) -> float | None:
        try:
            v = float(raw)
            return v if math.isfinite(v) else None
        except ValueError:
            return None

    try:
        res = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=3,
        )
        if res.returncode == 0 and res.stdout.strip():
            parts = [p.strip() for p in res.stdout.splitlines()[0].split(",")]
            if len(parts) >= 4:
                return {
                    "available": True,
                    "gpu_util_pct": _num(parts[0]),
                    "vram_used_mib": _num(parts[1]),
                    "vram_total_mib": _num(parts[2]),
                    "gpu_temp_c": _num(parts[3]),
                }
            if len(parts) == 3:
                # Reject truncated 4-col lines where memory.total (e.g. 6144 MiB) lands in slot 2
                temp_cand = _num(parts[2])
                if temp_cand is None or (0.0 <= temp_cand <= 150.0):
                    return {
                        "available": True,
                        "gpu_util_pct": _num(parts[0]),
                        "vram_used_mib": _num(parts[1]),
                        "vram_total_mib": None,
                        "gpu_temp_c": temp_cand,
                    }
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return empty


def infer_compute_backend(backend: str = "", explicit: str = "") -> str:
    """Classify compute backend strictly as 'cpu', 'gpu', or 'hybrid'."""
    ex = explicit.strip().lower()
    if ex in ("cpu", "gpu", "hybrid"):
        return ex
    b = backend.strip().lower()
    if not b:
        return "cpu"
    if any(k in b for k in ("hybrid", "remotion+alpha", "remotion+angle", "spectral+dfn3")) or ("cpu" in b and "gpu" in b):
        return "hybrid"
    if any(k in b for k in ("nvenc", "cuda", "fastdvdnet", "raft-scunet", "birefnet", "vitmatte", "ben2", "studio_camera_polish", "fused_matte_post", "light_wrap")) and "cpu" not in b:
        return "gpu"
    return "cpu"


class StageResourceSampler:
    """Lightweight stdlib CPU, RAM RSS, thermal, and optional GPU telemetry sampler for one pipeline stage."""

    def __init__(self, *, compute_backend: str = "cpu", interval_s: float = 0.5) -> None:
        self.compute_backend = infer_compute_backend(explicit=compute_backend)
        self.interval_s = max(0.05, float(interval_s))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._prev_jif: tuple[int, int] | None = None
        self._prev_proc_t: tuple[float, float] | None = None
        self._cpu_samples: list[float] = []
        self._gpu_util_samples: list[float] = []
        self._vram_samples: list[float] = []
        self._vram_total_mib: float | None = None
        self._gpu_temp_samples: list[float] = []
        self._cpu_temp_samples: list[float] = []
        self._ram_samples: list[float] = []
        self._sample_count = 0

    def sample(self) -> None:
        self._sample_count += 1
        jif = _read_proc_cpu_jiffies()
        now_t = time.monotonic()
        pt = os.times()
        proc_busy = float(pt.user + pt.system + pt.children_user + pt.children_system)
        if jif is not None:
            if self._prev_jif is not None:
                dt_tot = jif[0] - self._prev_jif[0]
                dt_busy = jif[1] - self._prev_jif[1]
                if dt_tot > 0:
                    self._cpu_samples.append(round(max(0.0, min(100.0, 100.0 * dt_busy / dt_tot)), 1))
            self._prev_jif = jif
        elif self._prev_proc_t is not None:
            wall_d = now_t - self._prev_proc_t[0]
            cpu_d = proc_busy - self._prev_proc_t[1]
            if wall_d > 0:
                ncpu = max(1, os.cpu_count() or 1)
                self._cpu_samples.append(round(max(0.0, min(100.0, 100.0 * cpu_d / (wall_d * ncpu))), 1))
        self._prev_proc_t = (now_t, proc_busy)

        rss = read_process_rss_mib()
        if rss is not None:
            self._ram_samples.append(rss)
        ctemp = _read_hwmon_max_temp_c()
        if ctemp is not None:
            self._cpu_temp_samples.append(ctemp)

        gpu = sample_gpu_telemetry()
        if gpu.get("available"):
            if gpu.get("gpu_util_pct") is not None:
                self._gpu_util_samples.append(float(gpu["gpu_util_pct"]))
            if gpu.get("vram_used_mib") is not None:
                self._vram_samples.append(float(gpu["vram_used_mib"]))
            if gpu.get("vram_total_mib") is not None:
                self._vram_total_mib = float(gpu["vram_total_mib"])
            if gpu.get("gpu_temp_c") is not None:
                self._gpu_temp_samples.append(float(gpu["gpu_temp_c"]))

    def start(self) -> "StageResourceSampler":
        self.sample()
        self._stop.clear()

        def _loop() -> None:
            while not self._stop.wait(self.interval_s):
                self.sample()

        self._thread = threading.Thread(target=_loop, name="stage-resource-sampler", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> dict[str, Any]:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self.sample()
        return self.summary()

    def summary(self) -> dict[str, Any]:
        guard_mib = float(house_standards.vram_limits()["guard_mib"])
        raw_peak_vram = max(self._vram_samples) if self._vram_samples else None
        peak_vram = round(raw_peak_vram, 1) if raw_peak_vram is not None else None
        headroom = round(guard_mib - raw_peak_vram, 1) if raw_peak_vram is not None else None
        if headroom == 0.0:
            headroom = 0.0
        exceeded = bool(raw_peak_vram > guard_mib) if raw_peak_vram is not None else None
        return {
            "compute_backend": self.compute_backend,
            "samples": self._sample_count,
            "cpu_pct_avg": round(sum(self._cpu_samples) / len(self._cpu_samples), 1) if self._cpu_samples else None,
            "cpu_pct_peak": round(max(self._cpu_samples), 1) if self._cpu_samples else None,
            "gpu_util_pct_avg": (
                round(sum(self._gpu_util_samples) / len(self._gpu_util_samples), 1) if self._gpu_util_samples else None
            ),
            "gpu_util_pct_peak": round(max(self._gpu_util_samples), 1) if self._gpu_util_samples else None,
            "peak_vram_mib": peak_vram,
            "vram_total_mib": self._vram_total_mib,
            "vram_guard_mib": guard_mib,
            "vram_headroom_mib": headroom,
            "vram_guard_exceeded": exceeded,
            "peak_ram_rss_mib": round(max(self._ram_samples), 1) if self._ram_samples else None,
            "cpu_temp_peak_c": round(max(self._cpu_temp_samples), 1) if self._cpu_temp_samples else None,
            "gpu_temp_peak_c": round(max(self._gpu_temp_samples), 1) if self._gpu_temp_samples else None,
        }


def compute_gate_score(gate: str, verdict: str, metrics: dict[str, Any] | None = None) -> float:
    """Compute a normalized 0-100 left-shifted quality score from gate verdict and measured metrics."""
    v = verdict.strip().upper()
    m = metrics or {}
    if v == "FAIL":
        base = 25.0 if m else 0.0
        if gate == "selfie_restore_qa" and isinstance(m.get("character_detail_retention"), (int, float)):
            det_min = float(house_standards.get("qa_thresholds.character_detail_retention_min"))
            base = max(0.0, min(45.0, 45.0 * float(m["character_detail_retention"]) / max(0.01, det_min)))
        return round(base, 1)
    if v == "WARN":
        return 72.0

    # PASS baseline refined by gate-specific quantitative headroom
    score = 100.0
    if gate == "selfie_restore_qa":
        parts: list[float] = []
        if isinstance(m.get("character_detail_retention"), (int, float)):
            parts.append(min(100.0, 100.0 * float(m["character_detail_retention"])))
        if isinstance(m.get("face_identity_ssim_vs_lanczos"), (int, float)):
            parts.append(min(100.0, 100.0 * float(m["face_identity_ssim_vs_lanczos"])))
        if isinstance(m.get("face_speckle_pct"), (int, float)):
            sp_max = max(0.01, float(house_standards.get("qa_thresholds.face_speckle_pct_max")))
            parts.append(max(75.0, 100.0 - 15.0 * (float(m["face_speckle_pct"]) / sp_max)))
        if parts:
            score = sum(parts) / len(parts)
    elif gate == "loudness_lufs" and isinstance(m.get("integrated_lufs"), (int, float)):
        target = float(house_standards.get("loudness.integrated_lufs"))
        tol = max(0.1, float(house_standards.get("qa_thresholds.loudness_tol_lu")))
        err = abs(float(m["integrated_lufs"]) - target)
        score = max(80.0, 100.0 - 15.0 * (err / tol))
    elif gate == "matte_flicker" and isinstance(m.get("edge_flicker_mean"), (int, float)):
        lim = max(0.1, float(house_standards.get("qa_thresholds.matte_flicker.edge_flicker_mean_max")))
        score = max(80.0, 100.0 - 15.0 * (float(m["edge_flicker_mean"]) / lim))
    return round(max(0.0, min(100.0, score)), 1)


def probe_host_environment() -> dict[str, Any]:
    """Snapshot CPU, RAM, GPU/VRAM, thermal sensors, and discovered A/V model runtimes."""
    vram_cfg = house_standards.vram_limits()
    mem_total_mib = None
    mem_avail_mib = None
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        try:
            for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("MemTotal:"):
                    mem_total_mib = round(int(line.split()[1]) / 1024.0, 1)
                elif line.startswith("MemAvailable:"):
                    mem_avail_mib = round(int(line.split()[1]) / 1024.0, 1)
        except (OSError, ValueError):
            pass

    gpu_info: dict[str, Any] = {"available": False}
    if shutil.which("nvidia-smi"):
        try:
            res = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=name,memory.total,memory.used,memory.free,temperature.gpu,utilization.gpu",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=5,
            )
            if res.returncode == 0 and res.stdout.strip():
                parts = [p.strip() for p in res.stdout.splitlines()[0].split(",")]
                if len(parts) >= 6:
                    gpu_info = {
                        "available": True,
                        "name": parts[0],
                        "vram_total_mib": int(float(parts[1])),
                        "vram_used_mib": int(float(parts[2])),
                        "vram_free_mib": int(float(parts[3])),
                        "gpu_temp_c": float(parts[4]),
                        "gpu_util_pct": float(parts[5]),
                    }
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass

    models_dir = Path(os.environ.get("VP_MODELS_DIR") or (Path.home() / ".local/share/video-producer/models"))
    bin_dir = Path(os.environ.get("VP_BIN_DIR") or (Path.home() / ".local/bin"))
    dfn_venv_py = Path(
        os.environ.get("ENDUB_DFN_PYTHON") or (Path.home() / ".local/share/video-producer/venvs/dfn3/bin/python")
    )
    fastdvdnet_pth = Path(os.environ.get("FASTDVDNET_WEIGHTS") or (models_dir / "fastdvdnet/model.pth"))
    dfn_cli = shutil.which("deep-filter") or (str(bin_dir / "deep-filter") if (bin_dir / "deep-filter").is_file() else None)

    return {
        "hostname": platform.node(),
        "platform": platform.platform(),
        "python_version": platform.python_version(),
        "cpu_count_logical": os.cpu_count() or 1,
        "ram_total_mib": mem_total_mib,
        "ram_available_mib": mem_avail_mib,
        "cpu_max_temp_c": _read_hwmon_max_temp_c(),
        "gpu": gpu_info,
        "house_vram_limits": vram_cfg,
        "discovered_runtimes": {
            "ffmpeg": shutil.which("ffmpeg"),
            "ffprobe": shutil.which("ffprobe"),
            "node": shutil.which("node"),
            "deep_filter_cli": dfn_cli,
            "dfn3_venv_python": str(dfn_venv_py) if dfn_venv_py.is_file() else None,
            "dfn3_model_dir": str(models_dir / "DeepFilterNet3") if (models_dir / "DeepFilterNet3").is_dir() else None,
            "fastdvdnet_weights": str(fastdvdnet_pth) if fastdvdnet_pth.is_file() else None,
        },
    }


def snapshot_active_house_settings() -> dict[str, Any]:
    """Capture the exact resolved house-standards parameters used by the run."""
    return {
        "loudness": {
            "integrated_lufs": house_standards.get("loudness.integrated_lufs"),
            "true_peak_max_dbtp": house_standards.get("loudness.true_peak_max_dbtp"),
            "limiter_dbfs": house_standards.get("loudness.limiter_dbfs"),
            "limiter_oversample_hz": house_standards.get("loudness.limiter_oversample_hz"),
        },
        "audio_denoise": {
            "deepfilternet_cmd": house_standards.get("denoise.deepfilternet_cmd"),
            "deepfilternet_atten_lim_db": house_standards.get("denoise.deepfilternet_atten_lim_db"),
            "podcast_atten_lim_db": house_standards.get("denoise.podcast_atten_lim_db"),
            "dropped_filters": house_standards.get("denoise.drop"),
        },
        "picture_and_video_denoise": {
            "conform_vf": house_standards.get("picture.conform_vf"),
            "temporal_denoise_vf": house_standards.get("picture.temporal_denoise_vf"),
            "grade_balance_vf": house_standards.get("picture.grade_balance_vf"),
            "sharpen_last_vf": house_standards.get("picture.sharpen_last_vf"),
            "sharpen_max": house_standards.get("picture.sharpen_max"),
            "character_video_denoise": house_standards.get("picture.character_video_denoise"),
        },
        "matte": {
            "coarse": house_standards.get("matte.coarse"),
            "refine": house_standards.get("matte.refine"),
            "temporal": house_standards.get("matte.temporal"),
            "coloured_rim": house_standards.get("matte.edge.coloured_rim"),
        },
        "encode": {
            "final_codec": house_standards.get("encode.final.codec"),
            "final_crf": house_standards.get("encode.final.crf"),
            "final_maxrate_30fps": house_standards.get("encode.final.maxrate_30fps"),
            "final_bufsize_30fps": house_standards.get("encode.final.bufsize_30fps"),
            "final_maxrate_60fps": house_standards.get("encode.final.maxrate_60fps"),
            "final_bufsize_60fps": house_standards.get("encode.final.bufsize_60fps"),
            "final_ffmpeg_args": house_standards.get("encode.final.ffmpeg_args"),
            "final_audio": house_standards.get("encode.final.audio"),
            "remotion_concurrency": house_standards.get("encode.remotion_concurrency"),
            "remotion_raw_mp4": house_standards.get("encode.remotion_raw.mp4"),
        },
        "thermal_and_vram": {
            "vram": house_standards.vram_limits(),
            "thermal": house_standards.get("workstation.thermal"),
        },
    }


def render_debug_markdown(report: dict[str, Any]) -> str:
    """Render a concise, scannable Markdown debug & telemetry report from a `chaoscut.episode_debug_report.v1` payload."""
    lines: list[str] = [
        f"# ChaosCut Episode Debug & Stage Telemetry Report (`{report.get('episode_slug') or 'episode'}`)",
        "",
        f"- **Schema**: `{report.get('schema', SCHEMA_VERSION)}`",
        f"- **Generated At (UTC)**: `{report.get('updated_at_utc', '')}`",
        f"- **Final Deliverable**: `{report.get('final_output') or 'pending'}`",
        f"- **Total Recorded Pipeline Wall Time**: `{report.get('total_duration_s', 0.0):.3f} s`",
        f"- **Git Revision**: `{report.get('git', {}).get('sha', 'unknown')[:12]}` "
        f"(branch `{report.get('git', {}).get('branch', 'unknown')}`, dirty=`{report.get('git', {}).get('dirty', False)}`)",
    ]
    host = report.get("host") or {}
    gpu = host.get("gpu") or {}
    rs_sum = report.get("resource_summary") or {}
    raw_guard = rs_sum.get("vram_guard_mib")
    if raw_guard is None:
        raw_guard = host.get("house_vram_limits", {}).get("guard_mib")
    guard_mib_val = raw_guard if _is_num(raw_guard) else "n/a"
    hdr_headroom = rs_sum.get("vram_headroom_mib")
    stages: list[dict[str, Any]] = list(report.get("stages") or [])
    legacy_exceeded = any(
        bool((s.get("resources") or {}).get("vram_guard_exceeded"))
        or (
            _is_num((s.get("resources") or {}).get("peak_vram_mib"))
            and _is_num(guard_mib_val)
            and float((s.get("resources") or {})["peak_vram_mib"]) > float(guard_mib_val)
        )
        for s in stages
    )
    hdr_exceeded = bool(rs_sum.get("vram_guard_exceeded")) or legacy_exceeded
    hdr_badge = " **[GUARD EXCEEDED]**" if hdr_exceeded else ""
    hr_disp = float(hdr_headroom) if _is_num(hdr_headroom) else None
    if hr_disp is not None and (hr_disp == 0.0 or f"{hr_disp:.1f}" == "-0.0"):
        hr_disp = 0.0
    hdr_hr_str = f", Headroom `{hr_disp:.1f} MiB`" if hr_disp is not None else ""
    lines.extend([
        f"- **Host**: `{host.get('hostname', 'unknown')}` | Python `{host.get('python_version', '')}` | "
        f"Logical CPUs `{host.get('cpu_count_logical', '')}` | RAM `{host.get('ram_total_mib', 'n/a')} MiB` | "
        f"CPU Temp `{host.get('cpu_max_temp_c', 'n/a')} C`",
        f"- **GPU**: `{gpu.get('name', 'CPU-only / not detected')}` | "
        f"VRAM Used/Total `{gpu.get('vram_used_mib', 'n/a')}/{gpu.get('vram_total_mib', 'n/a')} MiB` "
        f"(Guard `{guard_mib_val} MiB`{hdr_hr_str}){hdr_badge} | "
        f"GPU Temp `{gpu.get('gpu_temp_c', 'n/a')} C`",
        "",
        "## 1. Per-Stage Execution Timings & Resource Footprint",
        "",
        "| # | Stage | Status | Compute | Backend / Engine | Duration (s) | Share (%) | FPS | CPU avg/peak | GPU avg/peak | Peak VRAM | Peak RAM | Temp C | Notes |",
        "| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ])

    total_s = max(float(report.get("total_duration_s") or 0.0), sum(float(s.get("duration_s") or 0.0) for s in stages), 1e-9)

    def _fmt(v: Any, suffix: str = "") -> str:
        return f"{float(v):.1f}{suffix}" if _is_num(v) else "n/a"

    def _pair(a: Any, b: Any, suffix: str = "") -> str:
        if not _is_num(a) and not _is_num(b):
            return "n/a"
        return f"{_fmt(a, suffix)}/{_fmt(b, suffix)}"

    for idx, st in enumerate(stages, 1):
        dur = float(st.get("duration_s") or 0.0)
        pct = (100.0 * dur / total_s) if dur > 0 else 0.0
        fps_v = st.get("fps")
        fps_str = f"{float(fps_v):.2f}" if isinstance(fps_v, (int, float)) and fps_v > 0 else "-"
        res = st.get("resources") or {}
        comp = st.get("compute_backend") or res.get("compute_backend") or infer_compute_backend(str(st.get("backend") or ""))
        cpu_str = _pair(res.get("cpu_pct_avg"), res.get("cpu_pct_peak"), "%")
        gpu_str = _pair(res.get("gpu_util_pct_avg"), res.get("gpu_util_pct_peak"), "%")
        vram_peak_v = res.get("peak_vram_mib")
        vram_str = _fmt(vram_peak_v, " MiB")
        st_exceeded = bool(res.get("vram_guard_exceeded")) or (
            _is_num(vram_peak_v)
            and _is_num(guard_mib_val)
            and float(vram_peak_v) > float(guard_mib_val)
        )
        if st_exceeded:
            vram_str += " [GUARD EXCEEDED]"
        ram_str = _fmt(res.get("peak_ram_rss_mib"), " MiB")
        temp_str = _pair(res.get("cpu_temp_peak_c") or st.get("cpu_temp_c"), res.get("gpu_temp_peak_c"), "C")
        note = str(st.get("fallback_reason") or st.get("note") or "-").replace("|", "/")
        lines.append(
            f"| {idx} | `{st.get('name', 'stage')}` | `{st.get('status', 'ok')}` | `{comp}` | "
            f"`{st.get('backend') or '-'}` | {dur:.3f} | {pct:.1f}% | {fps_str} | "
            f"{cpu_str} | {gpu_str} | {vram_str} | {ram_str} | {temp_str} | {note} |"
        )
    if not stages:
        lines.append("| - | *(no stages recorded)* | - | - | - | 0.000 | 0.0% | - | n/a | n/a | n/a | n/a | n/a | - |")

    lines.extend(["", "## 2. Left-Shifted Quality Gate Ratings & Scores", ""])
    gates: list[dict[str, Any]] = list(report.get("quality_gates") or [])
    if gates:
        ov_score = report.get("overall_quality_score")
        ov_verdict = report.get("overall_quality_verdict", "PASS")
        if ov_score is not None:
            lines.append(f"- **Overall Quality Score**: `{ov_verdict}` (**{float(ov_score):.1f} / 100**)")
            lines.append("")
        lines.extend([
            "| Gate | Stage | Verdict | Score (0-100) | Key Measured Metrics | Notes |",
            "| --- | --- | --- | ---: | --- | --- |",
        ])
        for g in gates:
            gm = g.get("metrics") or {}
            m_str = ", ".join(f"{k}={v}" for k, v in list(gm.items())[:5]) if gm else "-"
            gnote = str(g.get("note") or "-").replace("|", "/")
            lines.append(
                f"| `{g.get('gate', 'gate')}` | `{g.get('stage', 'qa')}` | `{g.get('verdict', 'PASS')}` | "
                f"{float(g.get('score', 0.0)):.1f} | {m_str.replace('|', '/')} | {gnote} |"
            )
    else:
        lines.append("*(No left-shifted quality gate ratings attached yet.)*")

    lines.extend(["", "## 3. Quality Metrics & Analytics Correlation", ""])
    q_metrics = report.get("quality_metrics") or {}
    if report.get("analytics_correlation"):
        lines.append("```json")
        lines.append(json.dumps(report["analytics_correlation"], indent=2, ensure_ascii=False))
        lines.append("```")
    if q_metrics:
        lines.append("```json")
        lines.append(json.dumps(q_metrics, indent=2, ensure_ascii=False))
        lines.append("```")
    elif not report.get("analytics_correlation"):
        lines.append("*(No stage quality metrics attached yet.)*")

    lines.extend(["", "## 4. Stage Settings & Resolved Configurations", ""])
    stage_cfgs = {
        st.get("name", f"stage_{i}"): st.get("settings")
        for i, st in enumerate(stages, 1)
        if st.get("settings")
    }
    payload_cfg = {
        "custom_run_config": report.get("run_config") or {},
        "stage_settings": stage_cfgs,
        "house_standards_snapshot": report.get("house_standards") or {},
        "discovered_runtimes": host.get("discovered_runtimes") or {},
    }
    lines.append("```json")
    lines.append(json.dumps(payload_cfg, indent=2, ensure_ascii=False))
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


class PipelineTelemetryRecorder:
    """Persistent episode debug report builder supporting multi-process stage appends."""

    def __init__(
        self,
        report_json_path: Path,
        *,
        episode_slug: str = "",
        final_output: str = "",
        run_config: dict[str, Any] | None = None,
    ) -> None:
        self.json_path = Path(report_json_path)
        if self.json_path.name.endswith(".debug_report.json"):
            self.md_path = self.json_path.with_name(self.json_path.name[: -len(".json")] + ".md")
        else:
            self.md_path = self.json_path.with_suffix(".md")
        self.data = self._load_or_init(episode_slug=episode_slug, final_output=final_output, run_config=run_config)

    def _load_or_init(
        self,
        *,
        episode_slug: str,
        final_output: str,
        run_config: dict[str, Any] | None,
    ) -> dict[str, Any]:
        if self.json_path.is_file():
            try:
                existing = json.loads(self.json_path.read_text(encoding="utf-8"))
                if isinstance(existing, dict) and existing.get("schema") == SCHEMA_VERSION:
                    if episode_slug and not existing.get("episode_slug"):
                        existing["episode_slug"] = episode_slug
                    if final_output:
                        existing["final_output"] = final_output
                    if run_config:
                        existing.setdefault("run_config", {}).update(run_config)
                    return existing
            except (OSError, ValueError):
                pass
        now = _utc_now_iso()
        return {
            "schema": SCHEMA_VERSION,
            "created_at_utc": now,
            "updated_at_utc": now,
            "episode_slug": episode_slug,
            "final_output": final_output,
            "total_duration_s": 0.0,
            "git": probe_git_state(),
            "host": probe_host_environment(),
            "house_standards": snapshot_active_house_settings(),
            "run_config": dict(run_config or {}),
            "stages": [],
            "resource_summary": {},
            "quality_gates": [],
            "overall_quality_score": None,
            "overall_quality_verdict": "PENDING",
            "quality_metrics": {},
            "analytics_correlation": {},
        }

    @contextlib.contextmanager
    def track_stage(
        self,
        name: str,
        *,
        backend: str = "",
        compute_backend: str = "",
        frames: int | None = None,
        settings: dict[str, Any] | None = None,
        note: str = "",
        sample_interval_s: float = 0.5,
    ) -> Iterator[dict[str, Any]]:
        """Context manager timing one stage while sampling CPU/RAM/GPU/thermal footprint."""
        comp = infer_compute_backend(backend=backend, explicit=compute_backend)
        sampler = StageResourceSampler(compute_backend=comp, interval_s=sample_interval_s).start()
        ctx: dict[str, Any] = {"metrics": {}, "note": note, "fallback_reason": "", "frames": frames}
        t0 = time.monotonic()
        status = "ok"
        try:
            yield ctx
        except Exception:
            status = "fail"
            raise
        finally:
            dur = time.monotonic() - t0
            res_summary = sampler.stop()
            self.record_stage(
                name,
                duration_s=dur,
                status=status,
                backend=backend,
                compute_backend=comp,
                frames=ctx.get("frames"),
                settings=settings,
                metrics=ctx.get("metrics") or None,
                resources=res_summary,
                fallback_reason=str(ctx.get("fallback_reason") or ""),
                note=str(ctx.get("note") or ""),
            )

    def record_stage(
        self,
        name: str,
        *,
        duration_s: float,
        status: str = "ok",
        backend: str = "",
        compute_backend: str = "",
        frames: int | None = None,
        settings: dict[str, Any] | None = None,
        metrics: dict[str, Any] | None = None,
        resources: dict[str, Any] | None = None,
        fallback_reason: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        dur = round(max(0.0, float(duration_s)), 4)
        fps = round(float(frames) / dur, 3) if (frames and dur > 0.0) else None
        comp = infer_compute_backend(backend=backend, explicit=compute_backend)
        if resources is None:
            gpu_snap = sample_gpu_telemetry() if comp in ("gpu", "hybrid") else {"available": False, "gpu_util_pct": None, "vram_used_mib": None, "gpu_temp_c": None}
            resources_clean: dict[str, Any] = {
                "compute_backend": comp,
                "samples": 1,
                "cpu_pct_avg": None,
                "cpu_pct_peak": None,
                "gpu_util_pct_avg": gpu_snap["gpu_util_pct"],
                "gpu_util_pct_peak": gpu_snap["gpu_util_pct"],
                "peak_vram_mib": gpu_snap["vram_used_mib"],
                "peak_ram_rss_mib": read_process_rss_mib(),
                "cpu_temp_peak_c": _read_hwmon_max_temp_c(),
                "gpu_temp_peak_c": gpu_snap["gpu_temp_c"],
            }
        else:
            resources_clean = {"compute_backend": comp, **resources}

        entry: dict[str, Any] = {
            "name": name,
            "recorded_at_utc": _utc_now_iso(),
            "status": status,
            "compute_backend": comp,
            "backend": backend,
            "duration_s": dur,
            "resources": resources_clean,
        }
        if frames is not None:
            entry["frames"] = int(frames)
        if fps is not None:
            entry["fps"] = fps
        if fallback_reason:
            entry["fallback_reason"] = fallback_reason
        if note:
            entry["note"] = note
        if settings:
            entry["settings"] = settings
        if metrics:
            entry["metrics"] = metrics
            self.data.setdefault("quality_metrics", {})[name] = metrics
        if resources_clean.get("cpu_temp_peak_c") is not None:
            entry["cpu_temp_c"] = resources_clean["cpu_temp_peak_c"]

        stages: list[dict[str, Any]] = self.data.setdefault("stages", [])
        replaced = False
        for idx, prev in enumerate(stages):
            if prev.get("name") == name:
                merged = dict(entry)
                if "frames" not in merged and "frames" in prev:
                    merged["frames"] = prev["frames"]
                    dur_m = float(merged.get("duration_s") or 0.0)
                    if dur_m > 0 and merged["frames"]:
                        merged["fps"] = round(float(merged["frames"]) / dur_m, 3)
                if prev.get("settings") or settings:
                    merged["settings"] = {**(prev.get("settings") or {}), **(settings or {})}
                if prev.get("metrics") or metrics:
                    merged["metrics"] = {**(prev.get("metrics") or {}), **(metrics or {})}
                    self.data.setdefault("quality_metrics", {})[name] = merged["metrics"]
                stages[idx] = merged
                entry = merged
                replaced = True
                break
        if not replaced:
            stages.append(entry)
        self._recompute_total()
        return entry

    def record_quality_gate(
        self,
        gate: str,
        *,
        verdict: str,
        stage: str = "qa",
        score: float | None = None,
        metrics: dict[str, Any] | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        """Record one left-shifted quality gate rating (PASS/WARN/FAIL), normalized 0-100 score, and metrics."""
        v_norm = verdict.strip().upper()
        if v_norm not in ("PASS", "WARN", "FAIL"):
            v_norm = "FAIL"
        m_clean = dict(metrics or {})
        sc = round(float(score), 1) if score is not None else compute_gate_score(gate, v_norm, m_clean)
        entry: dict[str, Any] = {
            "gate": gate,
            "stage": stage,
            "verdict": v_norm,
            "score": sc,
            "metrics": m_clean,
            "recorded_at_utc": _utc_now_iso(),
        }
        if note:
            entry["note"] = note

        gates: list[dict[str, Any]] = self.data.setdefault("quality_gates", [])
        replaced = False
        for idx, prev in enumerate(gates):
            if prev.get("gate") == gate:
                gates[idx] = entry
                replaced = True
                break
        if not replaced:
            gates.append(entry)
        self.data.setdefault("quality_metrics", {}).setdefault("gate_ratings", {})[gate] = entry
        self._recompute_total()
        return entry

    def record_viewer_feedback(
        self,
        *,
        tags: list[str] | None = None,
        retention_pct: float | None = None,
        ctr_pct: float | None = None,
        notes: str = "",
        source: str = "manual",
    ) -> dict[str, Any]:
        """Attach optional viewer/customer feedback & analytics correlation tags."""
        payload: dict[str, Any] = {
            "viewer_feedback_tags": [str(t).strip() for t in (tags or []) if str(t).strip()],
            "retention_pct": round(float(retention_pct), 2) if retention_pct is not None else None,
            "ctr_pct": round(float(ctr_pct), 2) if ctr_pct is not None else None,
            "notes": notes,
            "source": source,
            "recorded_at_utc": _utc_now_iso(),
        }
        self.data["analytics_correlation"] = payload
        self._recompute_total()
        return payload

    def set_quality_metrics(self, section: str, payload: dict[str, Any]) -> None:
        self.data.setdefault("quality_metrics", {})[section] = payload

    def _recompute_total(self, explicit_total_s: float | None = None) -> None:
        stages: list[dict[str, Any]] = self.data.get("stages", [])
        summed = sum(float(s.get("duration_s") or 0.0) for s in stages)
        if explicit_total_s is not None:
            tot = round(max(float(explicit_total_s), summed), 3)
        else:
            tot = round(max(float(self.data.get("total_duration_s") or 0.0), summed), 3)
        self.data["total_duration_s"] = tot

        denom = max(tot, summed, 1e-9)
        vram_peaks: list[float] = []
        ram_peaks: list[float] = []
        cpu_temps: list[float] = []
        gpu_temps: list[float] = []
        backends_used: set[str] = set()
        for st in stages:
            dur = float(st.get("duration_s") or 0.0)
            st["share_pct"] = round(100.0 * dur / denom, 1) if dur > 0 else 0.0
            res = st.get("resources") or {}
            cb = st.get("compute_backend") or res.get("compute_backend")
            if cb:
                backends_used.add(str(cb))
            if _is_num(res.get("peak_vram_mib")):
                vram_peaks.append(float(res["peak_vram_mib"]))
            if _is_num(res.get("peak_ram_rss_mib")):
                ram_peaks.append(float(res["peak_ram_rss_mib"]))
            ct = res.get("cpu_temp_peak_c") if _is_num(res.get("cpu_temp_peak_c")) else st.get("cpu_temp_c")
            if _is_num(ct):
                cpu_temps.append(float(ct))
            if _is_num(res.get("gpu_temp_peak_c")):
                gpu_temps.append(float(res["gpu_temp_peak_c"]))

        guard_mib = float(house_standards.vram_limits()["guard_mib"])
        raw_peak_vram_all = max(vram_peaks) if vram_peaks else None
        peak_vram_all = round(raw_peak_vram_all, 1) if raw_peak_vram_all is not None else None
        stage_exceeded = any(bool((st.get("resources") or {}).get("vram_guard_exceeded")) for st in stages)
        stage_headrooms = [
            float((st.get("resources") or {})["vram_headroom_mib"])
            for st in stages
            if _is_num((st.get("resources") or {}).get("vram_headroom_mib"))
        ]
        hr_all = (
            min(stage_headrooms)
            if stage_headrooms
            else (round(guard_mib - raw_peak_vram_all, 1) if raw_peak_vram_all is not None else None)
        )
        if hr_all == 0.0:
            hr_all = 0.0
        self.data["resource_summary"] = {
            "stage_count": len(stages),
            "compute_backends_used": sorted(backends_used),
            "peak_vram_mib": peak_vram_all,
            "vram_guard_mib": guard_mib,
            "vram_headroom_mib": hr_all,
            "vram_guard_exceeded": (
                bool(stage_exceeded or (raw_peak_vram_all is not None and raw_peak_vram_all > guard_mib))
                if (vram_peaks or stage_exceeded)
                else None
            ),
            "peak_ram_rss_mib": round(max(ram_peaks), 1) if ram_peaks else None,
            "cpu_temp_peak_c": round(max(cpu_temps), 1) if cpu_temps else None,
            "gpu_temp_peak_c": round(max(gpu_temps), 1) if gpu_temps else None,
        }

        gates: list[dict[str, Any]] = self.data.get("quality_gates") or []
        if gates:
            self.data["overall_quality_score"] = round(sum(float(g.get("score") or 0.0) for g in gates) / len(gates), 1)
            verdicts = {str(g.get("verdict") or "PASS").upper() for g in gates}
            self.data["overall_quality_verdict"] = "FAIL" if "FAIL" in verdicts else ("WARN" if "WARN" in verdicts else "PASS")
            qa_sec = (self.data.get("quality_metrics") or {}).get("qa_gate")
            if isinstance(qa_sec, dict):
                qa_sec["overall_quality_score"] = self.data["overall_quality_score"]
        self.data["updated_at_utc"] = _utc_now_iso()

    def save(self, *, explicit_total_s: float | None = None) -> tuple[Path, Path]:
        self.json_path.parent.mkdir(parents=True, exist_ok=True)
        lock_file = self.json_path.with_name(self.json_path.name + ".lock")
        with lock_file.open("a+", encoding="utf-8") as lfh:
            fcntl.flock(lfh.fileno(), fcntl.LOCK_EX)
            try:
                if self.json_path.is_file():
                    try:
                        disk = json.loads(self.json_path.read_text(encoding="utf-8"))
                        if isinstance(disk, dict) and disk.get("schema") == SCHEMA_VERSION:
                            disk_stages = {s.get("name"): s for s in (disk.get("stages") or []) if s.get("name")}
                            cur_stages = {s.get("name"): s for s in (self.data.get("stages") or []) if s.get("name")}
                            merged_stages = list(disk.get("stages") or [])
                            cur_names = set(cur_stages)
                            for sname, s_val in cur_stages.items():
                                if sname in disk_stages:
                                    idx_d = next(i for i, x in enumerate(merged_stages) if x.get("name") == sname)
                                    prev = disk_stages[sname]
                                    comb = {**prev, **s_val}
                                    if "frames" not in s_val and "frames" in prev:
                                        comb["frames"] = prev["frames"]
                                    if prev.get("settings") or s_val.get("settings"):
                                        comb["settings"] = {**(prev.get("settings") or {}), **(s_val.get("settings") or {})}
                                    if prev.get("metrics") or s_val.get("metrics"):
                                        comb["metrics"] = {**(prev.get("metrics") or {}), **(s_val.get("metrics") or {})}
                                    merged_stages[idx_d] = comb
                                else:
                                    merged_stages.append(s_val)
                            if cur_names:
                                self.data["stages"] = merged_stages
                            disk_qm = dict(disk.get("quality_metrics") or {})
                            cur_qm = dict(self.data.get("quality_metrics") or {})
                            disk_ratings = dict(disk_qm.get("gate_ratings") or {})
                            cur_ratings = dict(cur_qm.get("gate_ratings") or {})
                            self.data["quality_metrics"] = {**disk_qm, **cur_qm}
                            if disk_ratings or cur_ratings:
                                self.data["quality_metrics"]["gate_ratings"] = {**disk_ratings, **cur_ratings}

                            disk_gates = list(disk.get("quality_gates") or [])
                            cur_gates = list(self.data.get("quality_gates") or [])
                            if disk_gates or cur_gates:
                                merged_gates = list(disk_gates)
                                disk_gate_idx = {g.get("gate"): i for i, g in enumerate(merged_gates) if g.get("gate")}
                                for g in cur_gates:
                                    gk = g.get("gate")
                                    if gk and gk in disk_gate_idx:
                                        merged_gates[disk_gate_idx[gk]] = g
                                    else:
                                        merged_gates.append(g)
                                self.data["quality_gates"] = merged_gates

                            disk_ac = dict(disk.get("analytics_correlation") or {})
                            cur_ac = dict(self.data.get("analytics_correlation") or {})
                            if disk_ac or cur_ac:
                                self.data["analytics_correlation"] = {**disk_ac, **cur_ac}
                    except (OSError, ValueError):
                        pass
                self._recompute_total(explicit_total_s=explicit_total_s)
                tmp_json = self.json_path.with_name(self.json_path.name + ".part")
                tmp_md = self.md_path.with_name(self.md_path.name + ".part")
                tmp_json.write_text(json.dumps(self.data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                tmp_md.write_text(render_debug_markdown(self.data), encoding="utf-8")
                os.replace(tmp_json, self.json_path)
                os.replace(tmp_md, self.md_path)
            finally:
                fcntl.flock(lfh.fileno(), fcntl.LOCK_UN)
        return self.json_path, self.md_path


def default_report_path_for_output(final_output: Path, episode_slug: str = "") -> Path:
    """Resolve `output/<stem>.debug_report.json` beside the delivered MP4 so Drive upload picks it up automatically."""
    final_output = Path(final_output)
    stem = final_output.stem if final_output.suffix else (episode_slug or final_output.name)
    out_dir = final_output.parent if final_output.suffix else final_output
    return out_dir / f"{stem}.debug_report.json"


def _parse_kv_json(raw: str) -> dict[str, Any]:
    if not raw or not raw.strip():
        return {}
    val = json.loads(raw)
    if not isinstance(val, dict):
        raise ValueError("Expected JSON object")
    return val


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ChaosCut Episode Debug Report & Stage Telemetry CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Initialize or refresh an episode debug_report.json + .md pair")
    p_init.add_argument("--report", type=Path, required=True)
    p_init.add_argument("--episode", default="")
    p_init.add_argument("--final-output", default="")
    p_init.add_argument("--config-json", default="{}")

    p_rec = sub.add_parser("record-stage", help="Append or update one stage timing/config/metrics record")
    p_rec.add_argument("--report", type=Path, required=True)
    p_rec.add_argument("--stage", required=True)
    p_rec.add_argument("--duration-s", type=float, required=True)
    p_rec.add_argument("--status", default="ok")
    p_rec.add_argument("--backend", default="")
    p_rec.add_argument("--compute-backend", default="", help="cpu | gpu | hybrid")
    p_rec.add_argument("--frames", type=int, default=None)
    p_rec.add_argument("--fallback-reason", default="")
    p_rec.add_argument("--note", default="")
    p_rec.add_argument("--settings-json", default="{}")
    p_rec.add_argument("--metrics-json", default="{}")
    p_rec.add_argument("--resources-json", default="")
    p_rec.add_argument("--episode", default="")
    p_rec.add_argument("--final-output", default="")
    p_rec.add_argument("--total-s", type=float, default=None)

    p_qa = sub.add_parser("attach-qa", help="Attach QA gate report text/verdict & left-shifted ratings to debug report")
    p_qa.add_argument("--report", type=Path, required=True)
    p_qa.add_argument("--qa-file", type=Path, required=True)
    p_qa.add_argument("--exit-code", type=int, default=0)
    p_qa.add_argument("--total-s", type=float, default=None)
    p_qa.add_argument("--selfie-qa-json", type=Path, default=None)
    p_qa.add_argument("--broll-json", type=Path, default=None)
    p_qa.add_argument("--matte-flicker-json", type=Path, default=None)
    p_qa.add_argument("--feedback-json", default="")

    p_gate = sub.add_parser("record-gate", help="Record one left-shifted quality gate rating into debug report")
    p_gate.add_argument("--report", type=Path, required=True)
    p_gate.add_argument("--gate", required=True)
    p_gate.add_argument("--verdict", required=True, choices=["PASS", "WARN", "FAIL", "pass", "warn", "fail"])
    p_gate.add_argument("--stage", default="qa")
    p_gate.add_argument("--score", type=float, default=None)
    p_gate.add_argument("--metrics-json", default="{}")
    p_gate.add_argument("--note", default="")

    p_rmd = sub.add_parser("render-md", help="Render or refresh Markdown report from an existing debug_report.json")
    p_rmd.add_argument("--report", type=Path, required=True)
    p_rmd.add_argument("--out", type=Path, default=None, help="Optional output .md path (default: <report>.md)")

    args = ap.parse_args(argv)
    if args.cmd == "init":
        rec = PipelineTelemetryRecorder(
            args.report,
            episode_slug=args.episode,
            final_output=args.final_output,
            run_config=_parse_kv_json(args.config_json),
        )
        jp, mp = rec.save()
        print(json.dumps({"ok": True, "json": str(jp), "markdown": str(mp)}, indent=2))
        return 0

    if args.cmd == "record-stage":
        rec = PipelineTelemetryRecorder(
            args.report,
            episode_slug=args.episode,
            final_output=args.final_output,
        )
        res_payload = _parse_kv_json(args.resources_json) if args.resources_json.strip() else None
        rec.record_stage(
            args.stage,
            duration_s=args.duration_s,
            status=args.status,
            backend=args.backend,
            compute_backend=args.compute_backend,
            frames=args.frames,
            fallback_reason=args.fallback_reason,
            note=args.note,
            settings=_parse_kv_json(args.settings_json),
            metrics=_parse_kv_json(args.metrics_json),
            resources=res_payload,
        )
        jp, mp = rec.save(explicit_total_s=args.total_s)
        print(json.dumps({"ok": True, "json": str(jp), "markdown": str(mp)}, indent=2))
        return 0

    if args.cmd == "record-gate":
        rec = PipelineTelemetryRecorder(args.report)
        rec.record_quality_gate(
            args.gate,
            verdict=args.verdict,
            stage=args.stage,
            score=args.score,
            metrics=_parse_kv_json(args.metrics_json),
            note=args.note,
        )
        jp, mp = rec.save()
        print(json.dumps({"ok": True, "json": str(jp), "markdown": str(mp)}, indent=2))
        return 0

    if args.cmd == "attach-qa":
        rec = PipelineTelemetryRecorder(args.report)
        qa_exists = args.qa_file.is_file()
        lines = args.qa_file.read_text(encoding="utf-8", errors="replace").splitlines() if qa_exists else []
        passes = [ln for ln in lines if ln.startswith("PASS ")]
        warns = [ln for ln in lines if ln.startswith("WARN ")]
        fails = [ln for ln in lines if ln.startswith("FAIL ")]
        passed_all = qa_exists and int(args.exit_code) == 0 and len(fails) == 0

        # Parse individual QA lines into left-shifted quality_gates entries
        gate_stage_map = {
            "loudness": ("loudness_lufs", "render"),
            "true_peak": ("true_peak_dbtp", "render"),
            "freeze": ("freeze", "qa"),
            "presenter_zero_freeze": ("presenter_zero_freeze", "qa"),
            "broll_quality": ("broll_quality_min_720p", "broll"),
            "text_alignment": ("text_alignment", "render"),
            "selfie_restore_qa": ("selfie_restore_qa", "aroll"),
            "matte_flicker": ("matte_flicker", "matte"),
            "alpha_vs_render": ("alpha_vs_render", "matte"),
            "headroom": ("headroom", "compose"),
        }
        parsed_metrics: dict[str, Any] = {}
        for ln in lines:
            m_lufs = re.search(r"I=([-+]?\d+(?:\.\d+)?)\s*LUFS", ln)
            if m_lufs:
                parsed_metrics["integrated_lufs"] = float(m_lufs.group(1))
            m_tp = re.search(r"TP=([-+]?\d+(?:\.\d+)?)\s*dBTP", ln)
            if m_tp:
                parsed_metrics["true_peak_dbtp"] = float(m_tp.group(1))
            m_csig = re.search(r"cheek_chroma_sigma=([0-9.]+)", ln)
            if m_csig:
                parsed_metrics["cheek_chroma_sigma"] = float(m_csig.group(1))

        for ln in passes + warns + fails:
            parts = ln.split(None, 2)
            if len(parts) < 2:
                continue
            v_tok, raw_name = parts[0], parts[1]
            detail = parts[2] if len(parts) > 2 else ""
            if raw_name in gate_stage_map:
                g_name, g_stage = gate_stage_map[raw_name]
                g_metrics: dict[str, Any] = {}
                if g_name == "loudness_lufs" and "integrated_lufs" in parsed_metrics:
                    g_metrics["integrated_lufs"] = parsed_metrics["integrated_lufs"]
                rec.record_quality_gate(g_name, verdict=v_tok, stage=g_stage, metrics=g_metrics, note=detail[:160])

        if args.selfie_qa_json and args.selfie_qa_json.is_file():
            try:
                sr = json.loads(args.selfie_qa_json.read_text(encoding="utf-8"))
                sm = sr.get("metrics") or {}
                rec.record_quality_gate(
                    "selfie_restore_qa",
                    verdict="PASS" if sr.get("ok") else "FAIL",
                    stage="aroll",
                    metrics={
                        k: sm.get(k)
                        for k in (
                            "character_detail_retention",
                            "face_identity_ssim_vs_lanczos",
                            "face_speckle_pct",
                            "cheek_chroma_sigma",
                            "face_mean_y",
                            "skin_hue_deg",
                        )
                        if k in sm
                    },
                    note="; ".join(sr.get("failures") or [])[:160],
                )
            except (OSError, ValueError):
                pass
        if args.matte_flicker_json and args.matte_flicker_json.is_file():
            try:
                mf = json.loads(args.matte_flicker_json.read_text(encoding="utf-8"))
                rec.record_quality_gate(
                    "matte_flicker",
                    verdict="PASS" if mf.get("ok") else "FAIL",
                    stage="matte",
                    metrics={k: mf.get(k) for k in ("edge_flicker_mean", "flash_frames", "interior_hole_pct") if k in mf},
                )
            except (OSError, ValueError):
                pass
        if args.broll_json and args.broll_json.is_file():
            try:
                br = json.loads(args.broll_json.read_text(encoding="utf-8"))
                rec.record_quality_gate(
                    "broll_quality_min_720p",
                    verdict="PASS" if br.get("ok") else "FAIL",
                    stage="broll",
                    metrics={k: br.get(k) for k in ("min_height_px", "clip_count", "cropped_rejected") if k in br},
                )
            except (OSError, ValueError):
                pass
        if args.feedback_json.strip():
            fb = _parse_kv_json(args.feedback_json)
            rec.record_viewer_feedback(
                tags=fb.get("tags") or fb.get("viewer_feedback_tags"),
                retention_pct=fb.get("retention_pct"),
                ctr_pct=fb.get("ctr_pct"),
                notes=str(fb.get("notes") or ""),
                source=str(fb.get("source") or "cli"),
            )

        rec.record_quality_gate(
            "qa_gate",
            verdict="PASS" if passed_all else "FAIL",
            stage="qa",
            metrics={"pass_count": len(passes), "warn_count": len(warns), "fail_count": len(fails), **parsed_metrics},
            note=fails[0][:160] if fails else "",
        )
        rec.set_quality_metrics(
            "qa_gate",
            {
                "qa_file": str(args.qa_file),
                "qa_file_exists": qa_exists,
                "exit_code": int(args.exit_code),
                "passed": passed_all,
                "pass_count": len(passes),
                "warn_count": len(warns),
                "fail_count": len(fails),
                "warnings": warns[:20],
                "failures": fails[:20],
                "overall_quality_score": rec.data.get("overall_quality_score"),
            },
        )
        jp, mp = rec.save(explicit_total_s=args.total_s)
        print(json.dumps({"ok": True, "json": str(jp), "markdown": str(mp)}, indent=2))
        return 0
    if args.cmd == "render-md":
        if not args.report.is_file():
            print(json.dumps({"ok": False, "error": f"Report JSON not found: {args.report}"}), file=sys.stderr)
            return 2
        rec = PipelineTelemetryRecorder(args.report)
        if args.out is not None:
            rec.md_path = Path(args.out)
        jp, mp = rec.save()
        print(json.dumps({"ok": True, "json": str(jp), "markdown": str(mp)}, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
