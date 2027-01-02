# English dub chain (the owner-approved 2026-12-11)

Chatterbox Nano voice clone of the owner's real English reference -> room-tone mix -> DeepFilterNet3 on the final mix (attenuation limit 24 dB, house key denoise.deepfilternet_atten_lim_db) -> -14 LUFS (house key loudness.integrated_lufs) / -1.5 dBTP (house key loudness.true_peak_max_dbtp).
V (Qwen3-TTS LoRA) is the fallback. Chatterbox Turbo was tested and rejected by ear (not installed here, not copied).
Moved from the shared box to this workstation on 2026-12-12 (Africa/Cairo). Docs of record: the upstream repository, skills/tts-voice-clone-ab-tuning/references/chatterbox-nano-default-voice.md.

## Run it
    cd ~/ai/voice/english-dub-chain
    ./run_english_dub_chain.sh --text "One English line." --out out/line.wav            # auto device
    ./run_english_dub_chain.sh --text-file script.txt --out out/line.wav --seed 9999 --device cpu
Options: --seed (default 9999; the approved best-of-6 seeds were 1234 2024 3141 4096 7777 9999), --ref (default ref/c09.wav, the owner's real recording),
--device auto|cpu|cuda, --atten (default: house key denoise.deepfilternet_atten_lim_db, 24 dB), --keep, --dry-run (validate arguments and print the plan, no model loaded) (keep intermediates in OUT.work/). A JSON report is written next to the wav (OUT.report.json).
Text over 400 characters is split on sentence boundaries and joined with 0.25 s gaps. This tool renders ONE seed; the approved box flow rendered 6 seeds per line and picked the best (skills/tts-best-of-n-take-selection). For best-of-6 call it once per seed and pick by ear/WER.
Exit code 3 = loudness gate failed (outside -14 +-0.5 LUFS (house key loudness.integrated_lufs) or true peak above -1.5 dBTP (house key loudness.true_peak_max_dbtp)).

## Safety built in (workstation rules)
- GPU only when used + 3000 MiB <= 4768 MiB (peak-VRAM ceiling 4.74 GB) and nothing listens on 127.0.0.1:18080 (llama-coder); otherwise CPU. It never stops llama-coder or any other process. One model at a time (Nano, then DFN3 on CPU).
- Samples Tctl and GPU memory every second; pauses its own job (SIGSTOP) when hot and resumes when cool. (workstation install copy behaviour; the repo copy instead runs inside `shared/scripts/workstation_gpu_job.sh` with the house `workstation.thermal` thresholds.) CPU Nano with 4 threads reached 88 C within ~40 s in testing, so prefer the GPU path (peak 72 C).
- nice 10, 4 threads, port 8080 untouched, no sudo, nothing outside ~/.

## Layout
- run_english_dub_chain.sh (driver), nano_render.py (step 1), chain_audio.py (mix + loudness), dfn.py (DFN3), fetch_nano_weights.py, install_envs.sh
- venv-nano (Python 3.13, torch 2.15.0+cu132, torchaudio 2.11.1, transformers 5.27.1, numpy 2.5.5; since 2026-12-14, was torch 2.6.0+cu124; freeze: requirements-nano.resolved.txt), venv-dfn3 (Python 3.11, torch 2.8.0+cpu, numpy 1.26.4, deepfilternet 0.5.6; scripts/setup/requirements/dfn3.txt = box pins, requirements-dfn3.resolved.txt = what was installed)
- src/chatterbox (git, detached at ab55923c27757c90cfcc407baa57dc25a7d25217)
- models/hf (Nano weights, revision 71ccd1d0081b430592cea481f4307e764e07bc64), models/DeepFilterNet3 (model_120.ckpt.best sha256 23b92884f63ccf54bb026014604625ab231657b6480df65db4095c4c171e6003)
- ref/c09.wav (the owner's real reference, 11.96 s, 24 kHz, sha256 c7a4d73a55f05b5b2986b0cbfbbf1f5cbc965f3f2d4a66d159eddca666c6ba0c; same file as ~/voice-env/train/clips/c09.wav)
- archive-from-box/cb-work (box scripts, notes, metrics, picks, takes and the approved J/G reference wavs; no Turbo, no venvs, no HF cache), transfer/ (the two tarballs it came from, sha256 in ROLLBACK.md)
- out/acceptance (test outputs and reports), logs/

## Pins
Code ab55923c27757c90cfcc407baa57dc25a7d25217 (resemble-ai/chatterbox, MIT). Nano weights ResembleAI/chatterbox-nano @ 71ccd1d0081b430592cea481f4307e764e07bc64 (MIT, 10 files, sha256 identical to the box copy). DeepFilterNet 0.5.6 + DFN3 model_120. Perth watermark (resemble-perth @ ff1c8ac55a976971245cdd53c18d6131ca00d993) stays ON; the Udemy AI-audio disclosure is still required.

## Deviations from the box (all verified harmless, see Acceptance)
1. DFN3 venv is Python 3.11, not 3.12: deepfilterlib 0.5.6 has no cp312 wheel on PyPI (the box compiled it with Rust). networkx 3.4.2 instead of 3.7 (3.7 needs Python 3.12+; torch-only dependency).
2. Nano venv uses the CUDA 13.2 torch 2.15.0 wheel (box: CPU build); the GPU path is optional. chatterbox is installed with --no-deps over nano.txt (blind-listening A/B 2026-12-14).
3. requirements-nano.resolved.txt is the freeze of the torch 2.15.0 Nano venv (identical to scripts/setup/requirements/nano.txt). Before 2026-12-14 it followed the chatterbox pyproject pins (torch 2.6.0, transformers 5.2.0, safetensors 0.5.3); that venv stays on the GPU workstation as rollback.
4. Levelling: the final `level` step iterates on loudness AND measured true peak and lowers the limiter ceiling by the measured inter-sample overshoot (aim = house true-peak gate - 0.1 dB); before 2026-12-14 two of four test lines measured -1.4 dBTP. The gate is unchanged.
4. Single-line mix adds 0.25 s lead and 0.5 s tail of room tone (the box mix was a 30 s canvas).

## Acceptance (2026-12-12, Africa/Cairo)
- 17.35 s line (16.6 s speech), seed 9999, device auto -> cuda: -14.0 LUFS (house key loudness.integrated_lufs), true peak -1.7 dBTP, LRA 3.0; wall 20 s; peak GPU memory 2779 MiB by nvidia-smi (torch allocated 2474 MiB); peak Tctl 72 C. File: out/acceptance/accept_15s_auto.wav (+ .report.json, text in line_15s.txt).
- Parity with the box, Nano step: approved line 6 text, seed 9999, CPU -> 4.91 s, same as the box take (4.91 s); waveform correlation 0.99999999, max abs diff 1.8e-4 (out/acceptance/parity_line6_cpu.*).
- Parity with the box, DFN3 + level step: the box's pre-denoise G mix through dfn.py (24 dB, house key denoise.deepfilternet_atten_lim_db) + level -> -14.0 LUFS (house key loudness.integrated_lufs), -1.7 dBTP, LRA 5.8 (same as the approved J), correlation 0.99999999999 and max abs diff 6e-5 vs the box J_dfn24_l14.wav.
- CPU-only run (line 6): -14.0 LUFS (house key loudness.integrated_lufs), -2.1 dBTP, thermal guard paused once at 88 C and resumed at 78 C.

## Not recoverable
The blind-test clips J.mp4, K.mp4, M.mp4, N.mp4 (and G/H) no longer exist on the box or in Drive search. The audio of G and J survives as WAV in archive-from-box/cb-work/denoise/mix (cb_repro.wav = G pre-denoise, J_dfn24_l14.wav = J); K/N audio equals G/Turbo mixes (Turbo was rejected by ear; Turbo takes were not copied).

## Repo copy (the upstream repository, shared/scripts/english_dub_chain/)
This README is the GPU workstation install README, kept as the record of the install. The repo copy of the scripts adds:
- configurable paths: ENDUB_ROOT (install root, default this folder), ENDUB_NANO_PYTHON, ENDUB_DFN_PYTHON, ENDUB_DFN_MODEL, ENDUB_WORK_DIR, ENDUB_HOUSE_STANDARDS;
- house values read from shared/house-standards.json through endub_house.py (attenuation limit, loudness, true peak, VRAM gate) instead of literals;
- --dry-run; auto prefers the GPU (cuda when nvidia-smi exists) and `--device cpu` is a deliberate parallel lane, not a fallback; the driver does no VRAM or thermal checks of its own; intermediates go to a hidden .endub-work.* folder beside --out instead of out/;
- dfn.py stops if the pinned model folder is missing instead of downloading.
When this folder is copied outside the checkout, set ENDUB_HOUSE_STANDARDS to the repo's shared/house-standards.json or copy that file here as house-standards.json.
Reference doc: skills/tts-voice-clone-ab-tuning/references/english-dub-chain.md.
