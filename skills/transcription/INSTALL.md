# Install: transcription on any device

Nothing is assumed except Python and a shell. Run from a checkout of this repo (`export VP=$PWD`). No sudo is needed for anything here except the NVIDIA driver on a new GPU machine.

## 1. System tools
| Need | Why | Check | Install (Debian/Ubuntu/Mint) |
| --- | --- | --- | --- |
| Python >= 3.10 (3.12 used for the lock) | everything | `python3 --version` | `sudo apt install python3 python3-venv` |
| ffmpeg | decodes any audio/video to 16 kHz mono PCM | `ffmpeg -version` | `sudo apt install ffmpeg` |
| NVIDIA driver + `nvidia-smi` (GPU machines only) | the gate reads VRAM and temperature; CTranslate2 needs CUDA 12 libraries | `nvidia-smi` | vendor driver (owner runs sudo steps); the pip wheels below bring cuBLAS/cuDNN on Linux when the driver is recent |
macOS/Windows: the scripts are portable Python; the GPU gate reports `no_gpu` without `nvidia-smi`, so use `--device cpu` on purpose.

## 2. Python environment (engine versions pinned by the repo lock)
```bash
python3 -m venv ~/.venvs/vp-asr && . ~/.venvs/vp-asr/bin/activate
pip install -r requirements-lock.txt          # faster-whisper==1.2.1, ctranslate2==4.9.4, av, onnxruntime, numpy, scipy, soundfile ... (repo root)
python3 -c "import faster_whisper, ctranslate2; print(faster_whisper.__version__, ctranslate2.__version__)"   # 1.2.1 4.9.4
```
Forced alignment (`ctc_align.py`, optional) needs more than the lock carries today: `torch`, `torchaudio` and, for Arabic, `transformers`. They are **not pinned in the repo yet** (open item in REVIEW_REQUEST.md): install the versions your CUDA build supports (`pip install torch torchaudio transformers`) and record the versions printed by `pip freeze | grep -i -E 'torch|transformers'` in the episode's production notes. The CTC models themselves are pinned and checksummed (step 3).

## 3. Models (pinned revisions, SHA256 verified, stdlib downloader)
```bash
python3 skills/transcription/scripts/fetch_asr_models.py --list            # names, sizes, licences
python3 skills/transcription/scripts/fetch_asr_models.py                   # production set: whisper-large-v3 (3.1 GB) + whisper-medium (1.5 GB)
python3 skills/transcription/scripts/fetch_asr_models.py whisper-small ctc-ar ctc-en   # optional: smoke test model and the CTC aligners
python3 skills/transcription/scripts/fetch_asr_models.py --verify          # re-check what is on disk (exit 1 on any missing or wrong file)
```
- Default root `~/.cache/video-producer/asr-models` (override: `--root` or `VP_ASR_MODELS`). `transcribe.py` uses only a verified local copy (`model_source: local-locked`): the file sizes are checked every run, the SHA256 on first use (a `<file>.verified` marker caches it) or whenever you pass `--verify`. With no locked copy it **refuses** and prints the fetch command; `--allow-unpinned` is the explicit trial override (hub download, recorded as `model_source: hub-unpinned`, `allow_unpinned: true` and an `unpinned` list in the output; `asr_qa.py` fails such a file, so it cannot be delivered). A copy whose hash is wrong is refused even with `--allow-unpinned`. It also refuses when the installed faster-whisper or ctranslate2 differs from `asr.pins` (same override and record). The Arabic CTC aligner follows the same rule (`ctc_align.py --allow-unpinned`, still pinned to the locked revision).
- Arabic CTC: `export VP_CTC_AR_MODEL_DIR=$VP_ASR_MODELS/wav2vec2-large-xlsr-53-arabic` (default root: `~/.cache/video-producer/asr-models/...`) so `ctc_align.py` loads the verified copy. English CTC is placed where torchaudio looks (`$TORCH_HOME/hub/checkpoints`).
- Offline machine: fetch on a connected one, copy the root folder, run `--verify`.
- Proxy or mirror: `HF_ENDPOINT=https://mirror.example` changes the host only; revisions and hashes still apply. No token is needed for these public models.

## 4. The GPU watcher (optional but preferred)
`transcribe.py` works without it (built-in check). With the watcher from `skills/rog-gpu-watch` installed, nothing to configure: the gate finds `skills/rog-gpu-watch/scripts/gate.py`. Elsewhere: `export VP_GPU_WATCH_CMD="python3 /path/to/gate.py"`. Contract: [references/gpu-gate-contract.md](references/gpu-gate-contract.md).

## 5. Check the install (no model, no GPU needed)
```bash
python3 -m unittest tests.test_transcription -v                  # CI suite, mocks and fixtures only
python3 skills/transcription/scripts/gpu_gate.py                 # run | hold | no_gpu (exit 0 | 75 | 3)
python3 skills/transcription/scripts/transcribe.py x.wav /dev/null --dry-run   # prints the plan and the gate answer, loads nothing; exit code = the gate (0 run, 75 hold, 3 no_gpu)
```
Optional real-model smoke (about 0.5 GB model, CPU, minutes): `VP_ASR_SMOKE=1 python3 -m unittest tests.test_transcription_smoke -v`; two modes: the default tone only checks the wiring (it passes `--allow-unpinned`, the explicit trial override, so a machine without the pinned engine can run it); with `VP_ASR_SMOKE_AUDIO=clip.wav` (a local speech clip; `VP_ASR_SMOKE_LANG=en` for English) it asserts nonzero words and that `asr_qa.py` passes on the normalised result. `VP_ASR_SMOKE_GPU=1` adds the gated GPU path on a GPU machine.

## 6. Where files go
Work under the project (`data/`, `audio/`), models under the models root, logs under the project's log folder (`.chaos-engine-state/logs`), never `/tmp`, `dist`, `build` or `out`. Never commit models, audio, secrets or tokens.
