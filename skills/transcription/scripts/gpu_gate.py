#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""gpu_gate.py: run-now-or-hold decision for ONE GPU transcription job. It NEVER answers "use the CPU".

Order of authority
  1. The GPU watcher, when present: command from env VP_GPU_WATCH_CMD, else the first existing of
     skills/gpu-watch/scripts/gate.py, skills/gpu-watch/scripts/gate.py (run with the current python).
     Contract (see references/gpu-gate-contract.md):  <cmd> --job asr --vram-mib N --json
       stdout = one JSON object {"decision": "run"|"hold", "reason": str, "retry_after_s": int?, ...}
       exit 0 = run, exit 75 = hold (EX_TEMPFAIL). Anything else (crash, timeout, bad JSON) = hold ("watcher_error"): fail closed.
  2. No watcher: built-in minimal check, same shape of answer: nvidia-smi free VRAM >= required (house formula) and hottest of
     GPU / CPU Tctl below house workstation.thermal.pause_c.
       - nvidia-smi is not installed  -> "no_gpu" (this device has no NVIDIA GPU).
       - nvidia-smi exists but the query fails, times out or is unparsable (driver busy, GPU waking, transient error) -> "hold" so --wait retries.
       - a misspelt watcher setting: any environment variable that starts with VP_GPU_ and is not a known name (asr.gate.env_known) -> "hold"
         with an error on stderr naming it; never a silent built-in run and never the CPU.
       - a temperature that cannot be read (GPU always; CPU unless asr.gate.cpu_temp_required is false) -> "hold": never run blind.
Decisions: run | hold | no_gpu.  "no_gpu" = this device has no NVIDIA GPU; the caller must stop and say so.
Running on the CPU is a separate, explicit owner/agent choice (transcribe.py --device cpu), never an outcome of this gate.

CLI: gpu_gate.py [--vram-mib N] [--json]; exit 0 run, 75 hold, 3 no_gpu."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
REPO = HERE.parents[3]
sys.path.insert(0, str(REPO / "shared/scripts"))
import house_standards  # noqa: E402

EXIT_RUN, EXIT_NO_GPU, EXIT_HOLD = 0, 3, 75
WATCHER_PATHS = ("skills/gpu-watch/scripts/gate.py", "skills/gpu-watch/scripts/gate.py")


def gate_cfg() -> dict:
    return house_standards.get("asr.gate")


def required_free_mib(total_mib: int) -> int:
    """Same formula as the house ASR profile: used + model peak stays under the VRAM guard, never below the house floor."""
    guard = house_standards.vram_limits()["guard_mib"]
    model = int(house_standards.get("asr.gpu.vram_mib_measured"))
    return max(int(house_standards.get("asr.gpu.free_vram_mib_min")), int(total_mib) - guard + model)


def unknown_env(env=None) -> list:
    """Environment variables that start with the watcher prefix (asr.gate.env_prefix) but are not a known setting: a misspelt VP_GPU_WATCH_CMD."""
    env = os.environ if env is None else env
    cfg = gate_cfg()
    return sorted(k for k in env if k.startswith(cfg["env_prefix"]) and k not in cfg["env_known"])


def find_watcher(env=None, repo: Path = REPO):
    env = os.environ if env is None else env
    cmd = env.get(gate_cfg()["watcher_env"])
    if cmd:
        return cmd.split()
    for rel in WATCHER_PATHS:
        if (repo / rel).is_file():
            return [sys.executable, str(repo / rel)]
    return None


def ask_watcher(cmd, vram_mib: int, run=subprocess.run) -> dict:
    cfg = gate_cfg()
    try:
        r = run([*cmd, "--job", "asr", "--vram-mib", str(vram_mib), "--json"], capture_output=True, text=True, timeout=cfg["watcher_timeout_s"])
    except (OSError, subprocess.SubprocessError) as e:
        return {"decision": "hold", "reason": f"watcher_error: {type(e).__name__}", "source": "watcher", "retry_after_s": cfg["default_retry_after_s"]}
    try:
        out = json.loads(r.stdout.strip().splitlines()[-1]) if r.stdout.strip() else {}
    except (ValueError, IndexError):
        out = {}
    dec = out.get("decision") if isinstance(out, dict) else None
    if r.returncode == EXIT_RUN and dec == "run":
        return {**out, "source": "watcher"}
    if r.returncode == EXIT_HOLD and dec == "hold":
        return {**out, "source": "watcher", "retry_after_s": int(out.get("retry_after_s") or cfg["default_retry_after_s"])}
    if r.returncode == EXIT_NO_GPU and dec == "no_gpu":
        return {**out, "source": "watcher"}
    return {"decision": "hold", "reason": f"watcher_error: exit {r.returncode}, unusable answer", "source": "watcher", "retry_after_s": cfg["default_retry_after_s"]}


class SmiMissing(Exception):
    """nvidia-smi is not installed: no NVIDIA GPU on this device."""


class SmiFailed(Exception):
    """nvidia-smi exists but the query failed, timed out or could not be parsed: transient, hold and retry."""


def read_vram(run=subprocess.run):
    """(free, total, gpu_temp_c|None) from nvidia-smi. Raises SmiMissing (binary absent) or SmiFailed (any other failure)."""
    try:
        r = run(["nvidia-smi", "--query-gpu=memory.free,memory.total,temperature.gpu", "--format=csv,noheader,nounits", "-i", "0"],
                capture_output=True, text=True, timeout=10)
    except FileNotFoundError as e:
        raise SmiMissing(str(e)) from e
    except (OSError, subprocess.SubprocessError) as e:
        raise SmiFailed(f"{type(e).__name__}: {e}") from e
    if r.returncode != 0 or not r.stdout.strip():
        raise SmiFailed(f"nvidia-smi exit {r.returncode}")
    try:
        parts = [x.strip() for x in r.stdout.strip().splitlines()[0].split(",")]
        temp = float(parts[2]) if len(parts) > 2 and parts[2].replace(".", "", 1).isdigit() else None
        return int(parts[0]), int(parts[1]), temp
    except (ValueError, IndexError) as e:
        raise SmiFailed(f"unparsable nvidia-smi output: {r.stdout.strip()[:60]!r}") from e


def cpu_temp_c(root: str = "/"):
    """Hottest k10temp/coretemp reading from hwmon (degrees C) or None."""
    best = None
    base = Path(root) / "sys/class/hwmon"
    try:
        for hw in base.iterdir():
            try:
                name = (hw / "name").read_text().strip()
            except OSError:
                continue
            if name not in ("k10temp", "coretemp"):
                continue
            for f in hw.glob("temp*_input"):
                try:
                    v = int(f.read_text().strip()) / 1000.0
                except (OSError, ValueError):
                    continue
                best = v if best is None else max(best, v)
    except OSError:
        return None
    return best


def builtin_gate(run=subprocess.run, cpu_temp=None) -> dict:
    cfg = gate_cfg()
    retry = cfg["default_retry_after_s"]
    try:
        free, total, gpu_t = read_vram(run)
    except SmiMissing:
        return {"decision": "no_gpu", "reason": "nvidia-smi is not installed: no NVIDIA GPU on this device", "source": "builtin"}
    except SmiFailed as e:
        return {"decision": "hold", "reason": f"GPU query failed ({e}); retry", "source": "builtin", "retry_after_s": retry}
    need = required_free_mib(total)
    cpu_t = (cpu_temp or cpu_temp_c)()
    base = {"source": "builtin", "free_mib": free, "total_mib": total, "need_mib": need, "gpu_temp_c": gpu_t, "cpu_temp_c": cpu_t}
    unknown = [n for n, t in (("GPU", gpu_t), ("CPU", cpu_t)) if t is None and (n == "GPU" or cfg["cpu_temp_required"])]
    if unknown:
        return {**base, "decision": "hold", "reason": f"temperature unreadable ({' and '.join(unknown)}): not running blind", "retry_after_s": retry}
    hot = max(t for t in (gpu_t, cpu_t) if t is not None)
    base["temp_c"] = hot
    pause_c = house_standards.get("workstation.thermal.pause_c")
    if hot >= pause_c:
        return {**base, "decision": "hold", "reason": f"hot: {hot:.0f} C >= workstation.thermal.pause_c {pause_c}", "retry_after_s": retry}
    if free < need:
        return {**base, "decision": "hold", "reason": f"only {free} MiB VRAM free, {need} needed to stay under the guard", "retry_after_s": retry}
    return {**base, "decision": "run", "reason": "VRAM and temperature ok"}


def decide(vram_mib=None, env=None, run=subprocess.run, repo: Path = REPO) -> dict:
    """Return {"decision": run|hold|no_gpu, "reason", "source", ...}. Never recommends the CPU."""
    vram_mib = int(house_standards.get("asr.gpu.vram_mib_measured")) if vram_mib is None else int(vram_mib)
    bad = unknown_env(env)
    if bad:
        import difflib
        cfg = gate_cfg()
        hint = difflib.get_close_matches(bad[0], cfg["env_known"], 1, 0.6)
        msg = (f"unknown environment variable {', '.join(bad)} (known: {', '.join(cfg['env_known'])}"
               f"{'; did you mean ' + hint[0] + '?' if hint else ''}): refusing to guess; not running, not using the CPU")
        print(f"gpu_gate error: {msg}", file=sys.stderr)
        return {"decision": "hold", "reason": f"config_error: {msg}", "source": "env_check", "retry_after_s": cfg["default_retry_after_s"], "unknown_env": bad}
    cmd = find_watcher(env, repo)
    return ask_watcher(cmd, vram_mib, run) if cmd else builtin_gate(run)


def exit_code(decision: dict) -> int:
    return {"run": EXIT_RUN, "hold": EXIT_HOLD}.get(decision["decision"], EXIT_NO_GPU)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--vram-mib", type=int); ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    d = decide(a.vram_mib)
    print(json.dumps(d, ensure_ascii=False) if a.json else f"{d['decision']}: {d['reason']} (via {d['source']})")
    return exit_code(d)


if __name__ == "__main__":
    sys.exit(main())
