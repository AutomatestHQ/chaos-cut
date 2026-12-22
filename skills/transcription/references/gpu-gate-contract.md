# GPU gate contract (transcription <-> GPU watcher)

Owner direction 2026-12-12 (t80u): GPU is the faster and more accurate option, so the GPU watcher decides whether a GPU job runs now or is held; a job is not silently pushed to the CPU. `scripts/gpu_gate.py` is the one hook; it is written to ask the watcher when it exists and to behave sensibly when it does not.

## Discovery (first match wins)
1. env `VP_GPU_WATCH_CMD` (split on spaces; e.g. `python3 /opt/vp/skills/rog-gpu-watch/scripts/gate.py`)
2. `skills/rog-gpu-watch/scripts/gate.py` in the checkout
3. `skills/gpu-watch/scripts/gate.py` in the checkout (the working name of the watcher branch at the time of writing)
4. none: built-in check

The lookup only ever runs a `gate.py` with the contract below. The watcher branch (`ChaosEngine/rog-gpu-watch`, 37387fc) ships `skills/gpu-watch/scripts/gate.py` with exit 0 = run, 75 = hold, 3 = no_gpu (read from its source, and run on a box without a GPU: `no_gpu`, exit 3, through `gpu_gate.py`). Its `gpu_gate.sh acquire` helper has another interface (lease, `cpu-ok`, a lane) and is not used. Any other exit code from a watcher (for example 76) is a `watcher_error` hold. No adapter is needed.

### Misspelt settings
Any environment variable that starts with `VP_GPU_` and is not a known name (`asr.gate.env_known`: `VP_GPU_WATCH_CMD`) is treated as a typo of the watcher setting: `gpu_gate.py` prints `gpu_gate error: unknown environment variable VP_GPU_... (known: ...; did you mean ...?)` on stderr and answers `hold` (exit 75, source `env_check`). It never runs on the built-in check silently and never falls back to the CPU. Unset the variable or correct it.

## Call and answer
```
<cmd> --job asr --vram-mib N --json         # N = asr.gpu.vram_mib_measured (2743) unless the caller passes another figure
stdout (last line): {"decision": "run" | "hold", "reason": "...", "retry_after_s": 60, ...extra fields kept}
exit code: 0 = run, 75 = hold (EX_TEMPFAIL)
```
Anything else is **hold with reason `watcher_error`** (non-zero exit other than 75, exit 0 with decision != run, exit 75 with decision != hold, bad JSON, crash, timeout of `asr.gate.watcher_timeout_s`): fail closed, never "go ahead" and never "use the CPU". The watcher owns: VRAM headroom, temperature and fan state, power profile, the resident service (llama-coder stays off), other GPU jobs in flight, and what runs in parallel on CPU.

## Built-in check (no watcher)
- `nvidia-smi` binary missing -> `no_gpu` (exit 3): this device cannot do the GPU profile; the caller reports it and an explicit `--device cpu` is the only way on.
- `nvidia-smi` present but the query fails, times out or prints something unparsable -> `hold` (exit 75), so `--wait` retries (a busy or waking driver is not a missing GPU).
- GPU temperature unreadable -> `hold`. CPU temperature unreadable -> `hold` while `asr.gate.cpu_temp_required` is true (default; set false on a machine whose CPU sensor is not recognised).
- Hottest of GPU temperature and CPU Tctl/coretemp >= `rog.thermal.pause_c` -> `hold`.
- Free VRAM < `max(asr.gpu.free_vram_mib_min, total - rog.vram guard + asr.gpu.vram_mib_measured)` -> `hold` (same formula as the course producer's `asr_profile.required_free_mib`; a test pins them equal).
- else `run`.

## Caller behaviour (`transcribe.py`)
`run` -> load the model and go. `hold` -> `--wait N` re-asks every `retry_after_s` until N seconds pass, then exit 75 ("the job was NOT moved to the CPU"). `no_gpu` -> exit 3. The gate answer is stored in the output (`run.gate`) so a reviewer can see what authorised the run.

## Open item for the watcher owner
The watcher branch (`ChaosEngine/rog-gpu-watch`) ships `skills/gpu-watch/scripts/gate.py` with exactly this interface (it also answers `no_gpu` with exit 3, which `ask_watcher()` accepts). `find_watcher()` looks at `VP_GPU_WATCH_CMD`, `skills/rog-gpu-watch/scripts/gate.py`, then `skills/gpu-watch/scripts/gate.py`. Lease flags of that gate (`--lease --pid`) are not used yet: an unknown flag could break another watcher.
