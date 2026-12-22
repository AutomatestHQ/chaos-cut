---
name: voice-clone-lora-training
description: Use when fine-tuning a local TTS model (for example Qwen3-TTS 1.7B) into a single-speaker LoRA adapter trained only on the speaker's real recordings, on a 6 GB GPU.
---
# Voice clone LoRA training

## Inputs
- The speaker's own clean recordings in the target language (about 2 min worked; more expressive speech is the next lever), the script they read.
- Qwen3-TTS 1.7B (Apache-2.0) + PEFT (Apache-2.0); a ROG GPU session (`skills/rog-gpu-session`).

## Outputs
- An adapter per epoch, a training log, the chosen epoch with its evidence, a frozen preset JSON (`skills/tts-voice-clone-ab-tuning/templates/preset.example.json`).

## Steps
1. Data: cut clips at sentence boundaries snapped to real silences; verify each by two independent ASR passes against the script; keep what was actually said. Hold out 2 to 3 real clips (never trained on) for speaker similarity. No synthetic audio, no other-language audio (mixing in Arabic lowered likeness).
2. Sanity-check the loss on the untouched base first: a loss above ln(vocab) means a label-shift bug (one trainer shifted sub-model labels twice: CE 11.2 vs 5.4 after the fix).
3. Train: rank 16, alpha 32, dropout 0.1 on attention and MLP projections of the talker and code predictor; lr 3e-5, warm-up then cosine, about 12 epochs, batch 1 with gradient accumulation 2, bf16 base with fp32 LoRA, gradient checkpointing. lr 1e-4 overfit by epoch 2.
4. Dry-run 20 steps to measure VRAM (1.7B: about 3.9 GB training, 4.6 GB inference with the resident LLM stopped).
5. Pick the epoch by validation loss (within about 1% of minimum) AND highest held-out ECAPA AND 0 WER.
6. Confirm by ear in a blind A/B (`skills/tts-blind-ab-test`).

## Evidence
Owner's fallback course voice (V; the default is Chatterbox Nano since 2026-12-11): epoch 7 of r16 / lr 3e-5 (`skills/tts-voice-clone-ab-tuning/references/approved-voice-baseline-v.md`). The adapter beat reference-clip cloning ("more human"; ECAPA 0.761 vs 0.704).

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).

## Bilingual & Dialect Code-Switched Training (3-Architecture 6 GB Playbook)
- Full empirical playbook (`4.0-11.5 s` silence-snapped clauses, dual-ASR bilingual transcript hygiene, 3 commercial-safe architectures within `rog.vram.peak_ceiling_gb` derived guard, Gate-0 sanity checks, and the 11-pair blind King-of-the-Hill tournament): [references/bilingual-3arch-training-and-tournament.md](references/bilingual-3arch-training-and-tournament.md).
- Clause & transcript validator: `python3 skills/voice-clone-lora-training/scripts/curate_bilingual_corpus.py --help`.
