# Qwen4 Local LLM Host Co-Existence on the GPU workstation (2026-12-05/06)

Measured tuning and memory-safety findings from running `llama-coder.service` (`Qwen4-35B-A3B-UD-Q2_K_XL` + `draft-mtp` on `llama.cpp-v111`, RTX 3060 Laptop 6 GB VRAM, 24 GB RAM, 14 GB swap) alongside `video-producer` media and dubbing pipelines. House keys live in `shared/house-standards.json` (`workstation.llama_coder.*`); rules live in [`cards/aspects/thermal-gpu-session.md`](../../../cards/aspects/thermal-gpu-session.md).

## 1. Why GPU Media Jobs and `llama-coder` Are Mutually Exclusive
- Live Qwen4 profile (`workstation.llama_coder.*`): `-c 65536` (fits the `60000` OpenCode context cap; `131072` wasted VRAM and forced `--n-cpu-moe 39`), `--n-cpu-moe 38` (`37` CUDA-OOMs on long prompts with MTP), `--spec-type draft-mtp --spec-draft-n-max 2` (`n-max 3` dropped speed by ~20%; `n-max 1` gave no gain), `-ot per_layer_token_embd=CPU --lazy-mode on -fa on -ctk q8_0 -ctv q8_0 -b 2048 -ub 1024 -t 7` (keeps 1 core for desktop responsiveness).
- Peak footprint: **~5.0–5.55 GB of 6.0 GB VRAM** (`4954–5553 MiB`) plus **~13 GB of CPU expert weights** in page cache. Zero heavy GPU media/TTS/ASR/matting passes can fit concurrently while `llama-coder` is loaded.
- Rejected llama.cpp settings on 6 GB VRAM: `-ub 2048`, `-fa off`, `KV f16` (fail to allocate context), `KV q4_0` (quality/OOM risk), `-ub 512` (prompt processing `-32%`), `-tb 14`, `--poll`, strict CPU core pinning, and `b13019` (no measurable gain).
- Port isolation: `llama-coder` binds `127.0.0.1:18080`; port `8080` stays reserved for the Automatest course demo app.

## 2. Preventing Swap Thrash & OOM Kills (`earlyoom`)
- **Cap host prompt cache (`LLAMA_ARG_CACHE_RAM=2048`):** The default `8192 MiB` prompt cache grew to ~7 GB of anonymous RAM and filled 14 GB of swap (`13.9/14.0 GB`), causing heavy paging. Capping it at `2048 MiB` reduced `llama-server` anonymous RAM from `9.6 GB` (`7.1 GB` swap) to `0.35 GB` (`0 swap`).
- **Never use `--no-mmap` or `--mlock`:** `--no-mmap` turns 13 GB of droppable CPU expert page cache into anonymous RAM that swaps and triggers `earlyoom`; `--mlock` exceeds `ulimit -l` (3 GB) and silently fails.
- **Protect page cache & throttle background indexing:** Set `MemoryLow=12G` and `CPUWeight=400` / `IOWeight=400` on `llama-coder.service` (plus parent slices), and throttle background store refreshes (`chaosengine-stores.service`, MemPalace/Graphify mining) to `Nice=19`, `IOSchedulingClass=idle`, `CPUWeight=10`, `IOWeight=10` (an un-throttled MemPalace mine cut generation from ~14 tok/s to 3–4 tok/s).

## 3. Desktop Contention & `StartLimitBurst` Guardrails
- **Host CPU/memory-bandwidth contention:** Live video calls or heavy IDEs cut generation roughly in half (13–15 vs 28–32 tok/s idle). Use `shared/scripts/workstation_focus_desktop.sh apply` to renice (`nice 19`) and `ionice -c3` heavy desktop apps (Zoom, Chrome, JetBrains, VS Code, TeamViewer) without closing them or touching `llama-server`, `grok`, `opencode`, `earlyoom`, or `gpuwatch`.
- **`StartLimitBurst=3/5min` lockout:** Rapidly bouncing `llama-coder.service` (>3 stops/starts in 5 minutes) puts it into `failed (start-limit-hit)` for ~5 minutes. Always run one outer session window (`scripts/gpu_session.sh`) and always run `systemctl --user reset-failed llama-coder.service` before `start` (or keep `llama-coder` stopped per owner rule during `video-producer` pipelines via `shared/scripts/workstation_gpu_job.sh`).
