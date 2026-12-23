---
name: tts-voice-clone-ab-tuning
description: Use when tuning, comparing, or selecting local TTS voice-clone checkpoints via A/B evals.
---

# TTS voice-clone A/B tuning

Use when tuning, comparing, or selecting local TTS voice-clone checkpoints via A/B evals.

## Progressive Disclosure

- Full specification: [references/detailed-spec.md](references/detailed-spec.md).

## Linked Cards & Scripts

- [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md)
- [shared/house-standards.json](../../shared/house-standards.json)
- [`skills/voice-clone-lora-training/references/bilingual-3arch-training-and-tournament.md`](../voice-clone-lora-training/references/bilingual-3arch-training-and-tournament.md)

## Referenced Files

`skills/tts-best-of-n-take-selection`, `skills/tts-blind-ab-test`, `templates/preset.example.json`, `scripts/blind_pair.py`, `templates/ab-notes.md`, `scripts/voice_metrics.py`, `scripts/render_log.py`, `shared/scripts/narration_render/pronunciation-lexicon.tsv`, `cards/aspects/loudness-mastering.md`, `master_linear.sh`, `scripts/pick_best_take.py`, `skills/brand-overlay-loader/SKILL.md`, `scripts/dub_prep.py`, `scripts/ref_clip_selector.py`, `templates/baseline-wd2.example.json`, `templates/lexicon.example.tsv`, `skills/tts-voice-clone-ab-tuning/SKILL.md`, `references/commercial-license-matrix.md`, `references/avatar-voice-dub-license-addendum.md`, `references/chatterbox-nano-default-voice.md`, `references/approved-voice-baseline-v.md`.

## Inputs

Clean speaker reference clips, target script lines, and candidate voice-clone checkpoints or seeds.

## Outputs

Loudness-matched blind A/B clips, screening metrics JSON, and selected takes.

## Steps

Follow the single-variable blind A/B and take-selection steps in [references/detailed-spec.md](references/detailed-spec.md).
