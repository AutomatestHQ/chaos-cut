# Nano venv torch 2.15.0: blind A/B evidence (2026-12-14)

Owner ask pt180u after the owner listened to 4 blind pairs: "My human ears are unable to find the differences". Recorded as an owner-judged blind result of **no audible difference** (non-inferior), combined with the objective parity below: **pass**.
Primary record: [nano-venv-torch-2.15-blind-2026-12-14.json](../ab-records/nano-venv-torch-2.15-blind-2026-12-14.json) (one record per changed lock entry: nano-torch-2.15.0, nano-torchaudio-2.11.1, nano-transformers-5.27.1, nano-cuda-runtime-cu13, nano-huggingface-hub-2.7.0, same 2026-12-14).

## Variable
Only the Nano venv stack. A (incumbent): torch 2.6.0+cu124, torchaudio 2.6.0, transformers 5.2.0, huggingface-hub 1.33.0, safetensors 0.5.3. B (candidate): torch 2.15.0+cu132, torchaudio 2.11.1, transformers 5.27.1, huggingface-hub 2.7.0, safetensors 0.8.0, tokenizers 0.23.3, gradio dropped. chatterbox commit ab55923c, Nano weights 71ccd1d0, reference clip c09.wav, seed 9999, same settings, same mix, DeepFilterNet3 (24 dB) and levelling steps for both sides, run on the GPU workstation GPU through gpusched.

## Blind test
4 English lines (8.6-9.8 s) x 2 files (A/B, new side randomised per pair), 48 kHz WAV at the house loudness, uploaded to a private Drive folder. The answer key stayed in a private file until the owner had judged; it is revealed in the record: pairs 1, 2, 4 had the new stack as A; pair 3 had it as B.

## Objective metrics (old / new, lines 1-4)
| Check | Old (torch 2.6.0) | New (torch 2.15.0) |
|---|---|---|
| ASR word errors (Whisper large-v3) | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 |
| ECAPA cosine to c09.wav | 0.350 / 0.286 / 0.407 / 0.388 | 0.349 / 0.283 / 0.407 / 0.388 |
| Integrated loudness | on target on all four lines | on target on all four lines |
| True peak in the blind files (dBTP) | -1.7 / -1.4 / -1.4 / -1.5 | -1.8 / -1.4 / -1.4 / -1.5 |
| True peak after the chain fix (dBTP) | -1.7 / -1.6 / -1.7 / -1.7 | -1.8 / -1.6 / -1.7 / -1.7 |
| Duration | 8.58 / 8.65 / 9.66 / 9.77 s | identical |
| Clipped samples | 0 | 0 |
| Generation time | 1.7-2.0 s | 1.8-2.1 s (2.9-3.4 s in the later production-venv driver run) |
| Peak VRAM (torch alloc / nvidia-smi) | 2250-2274 / 2570-2596 MiB | 2240-2265 / 2570-2596 MiB |
Raw 24 kHz waveform correlation old vs new: 0.9993 / 0.9988 / 0.9996 / 0.9994 (same length, not bit-exact). Audio QA click detector: the same 4 spots at the same times on both sides.

## True-peak defect found on the way (our own processing, fixed)
Lines 2 and 3 measured -1.4 dBTP (gate: <= -1.5) on both sides: alimiter limits sample peaks, so inter-sample overshoot reached +0.9 dB over its ceiling. The levelling step now iterates on loudness and the measured true peak and lowers the ceiling by the overshoot (aim: gate - 0.1 dB). Re-rendered through the production driver on the new venv: -1.8 / -1.6 / -1.7 / -1.7 dBTP, house loudness, durations unchanged, same click spots. Gate unchanged. Test: tests.test_english_dub_chain.LevelTruePeakCase.

## Rollback
The old torch 2.6.0 venv stays on the GPU workstation (~/ai/voice/english-dub-chain/venv-nano); see shared/scripts/english_dub_chain/ROLLBACK.md.
