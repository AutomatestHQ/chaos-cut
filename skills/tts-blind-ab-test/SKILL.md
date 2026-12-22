---
name: tts-blind-ab-test
description: Use when comparing two voice, dub or avatar variants for the owner; change exactly one variable, loudness-match, mux onto the same picture under neutral letters with a hidden key, and let the owner's ear decide.
---
# Blind A/B test (one variable)

## Inputs
- The current baseline preset and ONE changed field; the same text, picture, mix and loudness for both sides.

## Outputs
- Two neutrally lettered files (for example `U.mp4`, `V.mp4`), a hidden key file, an A/B note with metrics, and the owner's pick in their own words (`skills/tts-voice-clone-ab-tuning/templates/ab-notes.md`).

## Steps
1. Freeze the baseline as a preset; change one field only. Prove the change reached the output (for example durations or hashes differ).
2. Loudness-match (-14 LUFS (house key loudness.integrated_lufs); see the loudness reference) and mux both onto the same video: `python3 skills/tts-voice-clone-ab-tuning/scripts/blind_pair.py video.mp4 A.wav "A label" B.wav "B label" OUT_DIR` (writes two lettered MP4s and `.key-do-not-share.txt`).
3. Send both files with neutral letters. Do not reveal which is which, and do not lead with metrics.
4. After the owner picks, reveal the key, record the pick and their exact words, update the baseline only if the new side won.
5. Metrics (WER, ECAPA, F0 stats, energy variance) are logged to explain, never to pick the winner.

## Rules
- The owner's ear beats metrics. One variable at a time.
- Recorded results: LoRA adapter > reference cloning; best-of-6 > single take; RVC on top lost; per-line emotion references lost ("T is 100% the better option"); Chatterbox Nano beat the LoRA "V" (2026-12-11, "I like this one better"), even though ECAPA favoured V (0.589 vs 0.823): the ear decides; DeepFilterNet3 cleanup on the Nano mix won ("obviously better"); Nano beat Chatterbox Turbo ("sounds more like me"), although ECAPA favoured Turbo (0.727 vs 0.575).
- **Lesson: ECAPA favoured Turbo and V, the ear picked Nano twice. Never auto-pick a voice on ECAPA** (or any metric). Metrics screen and explain only; the owner's ear decides.
- Pair hygiene learned 2026-12-11: reproduce the existing baseline bit-for-bit before changing the variable, keep room tone and picks identical, give each pair its own neutral letters and key file, keep keys out of the notes, and mux both sides through the same encoder.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
