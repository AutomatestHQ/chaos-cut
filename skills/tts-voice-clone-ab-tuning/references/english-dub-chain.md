# Approved English voice chain: Chatterbox Nano on the GPU workstation GPU (Automatest voice and English dubs)

Use this chain for every Automatest voice-generation task and every English dub (course English edition, Automatest Shorts narration in English). Approved by the owner's blind ear picks on 2026-12-11 and moved to the GPU workstation GPU on 2026-12-12 by his decision (relayed by Course Producer). Decision record and blind-test history: [chatterbox-nano-default-voice.md](chatterbox-nano-default-voice.md).

Scripts: [`shared/scripts/english_dub_chain/`](../../../shared/scripts/english_dub_chain/) (driver `run_english_dub_chain.sh`, `nano_render.py`, `chain_audio.py`, `audio_qa.py`, `dfn.py`, `endub_house.py`, install README and ROLLBACK, resolved requirement freezes).

## The chain
1. **Chatterbox Nano** voice clone of the owner's real English reference `ref/c09.wav` (11.96 s, 24 kHz), trimmed, 24 kHz mono. Defaults kept: temperature 0.8, top_k 1000, top_p 0.95, repetition 1.2, loudness normalisation on. Text over 400 characters is split on sentences and joined with 0.25 s gaps.
2. **Mix with synthetic pink room tone**: non-repeating band-limited pink noise at -58 dBFS (seed 20261206), 0.25 s lead and 0.5 s tail, 6 ms in / 15 ms out fades, highpass 60 Hz, resampled to 48 kHz. Never loop a recorded source-room slice (`mix_v2` looped a 1 s slice of the gated Zoom source that held a speech tail, causing a 0.18 s croak every 0.85 s in pauses).
3. **DeepFilterNet3 on the final mix**, attenuation limit 24 dB (house key denoise.deepfilternet_atten_lim_db), from the pinned local model folder.
4. **Loudness** to -14 LUFS (house key loudness.integrated_lufs), true peak at or below -1.5 dBTP (house key loudness.true_peak_max_dbtp). The driver exits 3 if the result is outside the target +-0.5 LU or above the true-peak ceiling.
5. **Post-level Audio QA gate (`chain_audio.py qa` / `audio_qa.py`)**: standalone verification run after leveling (or on multi-line assemblies with `--spans-json`) to confirm zero HF click/glitch spikes and zero non-speech gap-bed bursts or digital-zero dropouts against house keys `qa_thresholds.dub_audio_qa`. (`run_english_dub_chain.sh` ends after step 4.)

- **Fallback: V** (Qwen3-TTS 1.7B + LoRA on the owner's real English voice), see [approved-voice-baseline-v.md](approved-voice-baseline-v.md). Use it only if Nano cannot run.
- **Chatterbox Turbo and RVC v2 were tested and rejected by ear** ("sounds more like me" went to Nano; RVC harmed word clarity). In RVC/conversion test environments, keep `parselmouth` disabled/stubbed. Do not use Turbo or RVC.
- Best-of-6 is still the approved take selection: the driver renders one seed (default 9999); for best-of-6 run seeds 1234, 2024, 3141, 4096, 7777, 9999 and pick with `skills/tts-best-of-n-take-selection`.
- Never speed up speech (atempo 1.0). Dub text comes from `skills/meaning-first-dub-localization`.

## Run it
    shared/scripts/english_dub_chain/run_english_dub_chain.sh --text "One English line." --out <dir>/line.wav
    shared/scripts/english_dub_chain/run_english_dub_chain.sh --text-file script.txt --out <dir>/line.wav --seed 9999 --device auto --dry-run
Flags: `--text` or `--text-file`, `--out`, optional `--seed`, `--ref`, `--device auto|cpu|cuda`, `--atten`, `--keep`, `--dry-run`. A JSON report is written next to the wav.

Paths are configurable and default to the GPU workstation install layout (`~/ai/voice/english-dub-chain`, written here with `~`):

| Variable | Default | Meaning |
| --- | --- | --- |
| `ENDUB_ROOT` | the script folder | install root holding venv-nano, venv-dfn3, models/, ref/ |
| `ENDUB_NANO_PYTHON` | `$ENDUB_ROOT/venv-nano/bin/python` | Nano venv |
| `ENDUB_DFN_PYTHON` | `$ENDUB_ROOT/venv-dfn3/bin/python` | DFN3 venv |
| `ENDUB_DFN_MODEL` | `$ENDUB_ROOT/models/DeepFilterNet3` | pinned local DFN3 model |
| `ENDUB_WORK_DIR` | folder of `--out` | parent of the hidden `.endub-work.*` folder |
| `ENDUB_HOUSE_STANDARDS` | nearest `shared/house-standards.json` above the script | house numbers when the folder is copied outside the checkout |

The scripts read the attenuation limit, loudness, true peak and the VRAM gate from `shared/house-standards.json`.

## Long scripts (announcements, narration of a minute or more)
The single-line driver renders one seed. For a long script use `shared/scripts/narration_render/run_narration.sh` (README there): chunks of one paragraph, seed 9999 first, an ASR check per take, re-seeding of slipped chunks from the approved six, a TTS-input-only pronunciation lexicon, assembly with planned gaps, then this same mix, DFN3 and level steps. **Known deviation (2026-12-14, 3:16 file):** the level step missed the true-peak ceiling by 0.1 dB with the default limiter target; leveling again with the limiter target 0.8 dB lower passed. `finish_chain.py` applies the retry automatically and records it. Workflow and rules: `skills/brand-overlay-loader/SKILL.md`.

## Pins
- Code: resemble-ai/chatterbox commit ab55923c27757c90cfcc407baa57dc25a7d25217 (MIT; upstream retired, so never use "latest").
- Weights: ResembleAI/chatterbox-nano revision 71ccd1d0081b430592cea481f4307e764e07bc64 (MIT).
- DeepFilterNet3: deepfilternet 0.5.6, model_120.ckpt.best sha256 23b92884f63ccf54bb026014604625ab231657b6480df65db4095c4c171e6003.
- Reference: c09.wav sha256 c7a4d73a55f05b5b2986b0cbfbbf1f5cbc965f3f2d4a66d159eddca666c6ba0c. The owner's real voice only; never another person's voice or synthetic audio.
- Perth watermark: resemble-perth @ ff1c8ac55a976971245cdd53c18d6131ca00d993, stays ON.
- Freezes: `requirements-nano.resolved.txt` (the editable chatterbox line was made relative to the install root; otherwise identical to the GPU workstation file) and `requirements-dfn3.resolved.txt`.

## Deviations on the GPU workstation (verified harmless by the acceptance runs)
1. The DFN3 venv uses Python 3.11, not 3.12, because deepfilterlib 0.5.6 has no cp312 wheel on PyPI. It uses CPU torch 2.2.2 and networkx 3.4.2 (3.7 needs Python 3.12+; torch-only dependency).
2. The Nano venv (Python 3.13) uses the CUDA 13.2 torch 2.15.0 wheel since 2026-12-14 (owner blind listening: no audible difference vs torch 2.6.0; chatterbox installed --no-deps over scripts/setup/requirements/nano.txt); the box used the CPU build. Its freeze lists networkx 3.7. The final level step also lowers the limiter ceiling until the measured true peak is at least 0.1 dB under the house gate.
3. The box Nano freeze was lost, so the GPU workstation versions follow the chatterbox pyproject pins and the rest resolved fresh.
4. The single-line mix adds 0.25 s lead and 0.5 s tail of room tone (the box mix used a 30 s canvas).

## workstation GPU use, heat and fans
- Runs on the GPU workstation GPU path by the owner's decision. CPU-only is a last resort: it reached 88 C within about 40 s in testing.
- `--device auto` prefers the GPU: cuda when an NVIDIA GPU is visible, otherwise cpu (a machine without a GPU). `--device cpu` is a deliberate parallel lane, not a fallback. The driver has no VRAM or thermal logic of its own; admission, VRAM and thermals belong to the GPU workstation GPU session below (and later to `skills/gpu-watch`). The GPU workstation install copy of the driver still has its older auto rule (CPU when llama-coder listens on 127.0.0.1:18080 or GPU memory is short).
- The driver runs the whole chain inside the shared workstation GPU-job helper `shared/scripts/workstation_gpu_job.sh`, which joins the three workstation skills: `skills/workstation-gpu-session` and `skills/gpu-job-on-shared-workstation` (VRAM gate and guard, resident-service state and health log) and `skills/workstation-fan-control` (render fan preset through `fan_session.sh`, restored on exit; stock fans if `fans-during-jobs` is not installed). Rules and numbers: `cards/aspects/thermal-gpu-session.md`.
  - `session-open` logs the llama-coder state and `/health` before the work; `run` does the thermal preflight, then runs the chain in its own process group under `fan_session.sh` (which runs `thermal_watch.sh`) and, on cuda, the VRAM guard at the house guard limit; `session-close` logs state and health again and appends a line to `service_downtime.log`. Logs go to `<OUT>.session/`.
  - llama-coder: the current owner rule keeps it stopped and not restarted after GPU jobs, so the helper never starts or stops it (it does not use `gpu_session.sh`, which restores the service).
  - Thermal thresholds are the house `workstation.thermal` keys (pause, resume, abort), read by `thermal_watch.sh`; the chain has no thresholds of its own. The earlier chain-specific pause and resume values are retired.
  - `ENDUB_SESSION=auto|on|off` (auto = on when the helper is reachable and nvidia-smi or sensors exist); `ENDUB_REPO` points at the checkout when the chain folder is copied to the GPU workstation install folder.
- nice 10, 4 threads, one model at a time (Nano, then DFN3 on CPU), port 8080 untouched, no sudo.

## Acceptance on the GPU workstation (2026-12-12, Africa/Cairo)
- A 17.35 s line (16.6 s speech), seed 9999, auto -> cuda: -14.0 LUFS (house key loudness.integrated_lufs), true peak -1.7 dBTP, LRA 3.0; wall 20 s; peak GPU memory 2779 MiB (torch allocated 2474 MiB); peak Tctl 72 C.
- Nano parity with the box take: line 6, seed 9999, CPU, 4.91 s both; waveform correlation 0.99999999, max abs diff 1.8e-4.
- DFN3 at 24 dB plus level on the box pre-denoise G mix: -14.0 LUFS (house key loudness.integrated_lufs), -1.7 dBTP, LRA 5.8, the same as the approved J; correlation 0.99999999999, max abs diff 6e-5.
- CPU-only run (line 6): -14.0 LUFS (house key loudness.integrated_lufs), -2.1 dBTP; the guard paused once at 88 C and resumed at 78 C.

## Disclosure
Every output keeps the inaudible Perth watermark; never strip it. The watermark does not replace the AI-audio disclosure: for Udemy it is the fixed first sentence of the course description and must match what ships (AI dubbing / voice cloning). Publishing or uploading anything still needs the owner's explicit yes.
