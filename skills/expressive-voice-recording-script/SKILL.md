---
name: expressive-voice-recording-script
description: Use when a voice clone sounds flat or needs more training data and the person must record new speech; write a 12-15 minute expressive recording script with emotion blocks, domain terms in their spoken form, variants of the target lines, take order and mic and level instructions.
---
# Expressive voice recording script

## Inputs
The current flat-sounding clone's weak spots, the domain lexicon, the target lines.

## Outputs
A 12-15 min recording script with emotion blocks and recording instructions.

Filled-in course example: `skills/automatest-training/references/en-expressive-recording-script-v2.md`.

Why: after tuning the model (`tts-voice-clone-ab-tuning`), the remaining gap was flatness. More tricks (emotion-matched references, voice conversion) did not add expression. The fix is training data that already has it: the person reading lines with real questions, jokes, warnings and praise.

## Steps
1. Write the script (section below). 2. Hand it to the speaker. 3. Process the recording (After the recording).

## How to write it (template: `templates/recording-script-template.md`)
1. **Size.** About 12-15 minutes on the clock: roughly 150 lines and 1,700 spoken words at the speaker's measured pace (about 135 words per minute), split into 5 takes of about 3 minutes. Measure the pace on their last recording; don't assume it.
2. **Register.** The speaker's real context (for a trainer: a live class), not a newsreader. New material, not the earlier script.
3. **Emotion blocks.** Group lines by delivery, 3-10 lines per block, each with a one-line delivery note in italics: excitement, question (pitch rises, small space after), encouragement, calm explanation, warning (firm but kind), joke or light sarcasm, praise, list (fall on the last item), short reaction (keep it short). Each take mixes several moods.
4. **Domain vocabulary in spoken form.** Write every term the way the voice model must say it, matching the pronunciation lexicon (`templates/lexicon.example.tsv`), and include a "how to say the technical words" table. Numbers, file names, ports and versions are written as spoken.
5. **Target-line variants.** Put the lines the clone must deliver (for example the dub lines) in one take: first as normally spoken, then the same or close variants in several moods. Tell the speaker to change the feeling, not the volume.
6. **Take order for short sessions.** Most valuable first: the target-lines take, then warnings and honesty, then the rest.
7. **Recording instructions.** Same mic, room and position as the last recording; peaks -12 to -6 dBFS (if the last take ran hot, say so); one file per take with clear names; one-second pauses; re-read stumbles without stopping; mono 48 kHz WAV, 24-bit if possible; no processing; water between takes.
8. **Deliver** as a readable file plus a copy where the speaker records. Keep the exact text: training needs the script, and the ASR check compares against it.

## After the recording
- Check levels and clipping, cut stumbles, transcribe with two independent ASR passes, and keep what the speaker actually said where it differs from the script.
- Slice at sentence boundaries snapped to real silences; hold out a few clips for speaker-similarity checks.
- Retrain, then run a blind A/B against the current favourite (`tts-voice-clone-ab-tuning`).

## In video-producer (sync 2026-12-11)
- Single source of truth: `MohabMohie/chaos-cut` `skills/expressive-voice-recording-script/SKILL.md`.
- Names in backticks such as `video-qa-gate`, `voice-cleanup-loudness`, `word-captions-arabic-english` and `presenter-matting` refer to the general QA, loudness, caption and matting references maintained in this repo by Nova. Loudness target everywhere: -14 LUFS (house key loudness.integrated_lufs) (see the loudness reference).
- Licences: check every new tool against `references/commercial-license-matrix.md` and `references/avatar-voice-dub-license-addendum.md`.
- The filled-in Automatest course script (v2, 154 lines, about 12.5 min of speech in 5 takes) is `skills/automatest-training/references/en-expressive-recording-script-v2.md`.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
