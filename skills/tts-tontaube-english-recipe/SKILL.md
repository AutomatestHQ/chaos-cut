---
name: tts-tontaube-english-recipe
description: Use when generating English narration in the owner's cloned voice with the Tontaube local TTS (CPU-capable, reference-clip cloning), or when benchmarking any new cloning model against the owner's listening anchor. Holds the original recipe the owner preferred by ear on 2026-12-04, what lost to it, and the model's limits.
---
# Tontaube English recipe (the listening anchor)

Complements `skills/tts-voice-clone-ab-tuning` (method, and the Qwen3-TTS voice "V", now the fallback course voice), `skills/tts-blind-ab-test`, `skills/tts-best-of-n-take-selection`. Tontaube is a CPU-capable local TTS (int4 build, reference-clip cloning); it was the owner's ear-preferred English clone before the Qwen3-TTS LoRA route.

## Use when
- You need English narration in the owner's voice from a CPU-only box, or a baseline to benchmark another model against.
- Someone proposes retuning pauses or post-processing "to match the real speaker's metrics".

## Don't use when
- You need Arabic or the fallback course voice "V": use `skills/tts-voice-clone-ab-tuning`.
- You need fine-tuning: Tontaube's training code was not public (2026-12-04).

## Owner default recipe (2026-12-04)
1. Reference: about 26 s of the speaker's clean English take, **trimmed to start at "Today"**; keep the final word whole.
2. **Generate per sentence,** not per paragraph.
3. **Best of 5 takes per sentence** (rank: WER 0, then higher ECAPA; see `skills/tts-best-of-n-take-selection`).
4. **About 0.25 s** between sentences.
5. Light post only: high-pass about 60 Hz plus linear gain / 4x-oversampled limiter (`cards/aspects/loudness-mastering.md`).

The owner's ear picked this over a metric-tuned v2 (full 33 s reference including the intro, best-of-5, loudness levelling, sentence gaps of 0.70-0.85 s copied from the speaker's real pauses of about 0.86 s). v2 won every metric (ECAPA 0.748 to 0.802, matched real pace) but the 0.8 s gaps "sounded like full stops in odd places". Matching a human's measured pauses is not the same as sounding natural in TTS.

## Findings
- Reference matters more than sampling: temperature, top-p, pitch range, style tags (audiobook, agentic) and pause controls never clearly beat defaults (per-sentence SD about 0.05 ECAPA; differences under 0.02 are noise). Mixing 15 s of the speaker's Arabic into the English reference lowered likeness.
- A longer reference helped metrics mostly by keeping the last word and tail intact, not through the intro itself.
- A heavy post chain cost likeness on the same audio (-0.022 ECAPA, -0.38 UTMOS). Slow phrase levelling (+-4 dB gain riding) cut loudness spread with no likeness loss but is optional.
- ECAPA is the meaningful likeness metric; Resemblyzer barely separates speakers. A 4.5M-parameter CPU stock-voice TTS (no cloning) scored ECAPA about 0 and works as a "not him" calibration. VoxCPM2 scored highest ECAPA (0.893) with the lowest naturalness (UTMOS 2.59), judged metallic/robotic and rushed: a likeness metric is not a verdict.
- If the reference contains the speaker saying their own name, the clone inherits that pronunciation; test respellings only against that baseline.
- The first test of a respelling of any term must be by ASR and by ear; respelling words the model already says right made listeners hear a different word.

## Operational notes
- Score WER in CPU float32 or GPU int8_float16: int8 Whisper on a loaded box returned empty or garbage transcripts, even on clips float32 scored 0 errors.
- On a shared box other agents' jobs OOM-killed the TTS server mid-run: run a watchdog and make generation retry.
- Licence: a community licence with attribution and a revenue threshold. Read it and credit it before publishing (`references/avatar-voice-dub-license-addendum.md`).

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
