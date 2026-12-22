---
name: tts-best-of-n-take-selection
description: Use when rendering dub or narration lines with a cloned voice and you need the best take per line; render N seeds, apply hard filters, then rank by WER, ECAPA and F0-contour correlation.
---
# Best-of-N take selection

## Inputs
- A frozen preset (model, adapter, sampling, decode), the localized lines with slot times, N seeds (approved set: 1234, 2024, 3141, 4096, 7777, 9999).
- Per-take scores: duration, WER, extra ASR words, ECAPA vs held-out real clips, contour correlation, clipping, longest internal silence, gibberish tail (`skills/tts-voice-clone-ab-tuning/scripts/voice_metrics.py`).

## Outputs
- `picks.json` (one seed per line, runner-up, eligibility) and a placed mix at natural speed.

## Steps
1. Seed immediately before each generate; render every line N times; write each take to disk as it is made; log each render as one JSON line (`skills/tts-voice-clone-ab-tuning/scripts/render_log.py`). Keep the original seed's take in the pool.
2. Score takes (ASR in CPU float32 or GPU int8_float16; ECAPA on CPU).
3. `python3 skills/tts-voice-clone-ab-tuning/scripts/pick_best_take.py takes.json picks.json`. Lexicographic:
   1. hard filters: no clipping, no internal silence >= 1.00 s (shorter teaching-style comma pauses are fine), no gibberish tail, fits the slot at natural speed (start up to 0.50 s early, end >= 0.10 s before slot end, >= 0.12 s gap), fewer than 3 extra ASR words;
   2. lower WER; 3. higher ECAPA; 4. higher contour correlation.
4. A line with no eligible take: rephrase it shorter (`skills/meaning-first-dub-localization`) or render more seeds. Never speed it up (atempo 1.0).
5. Present the result as one side of a blind A/B (`skills/tts-blind-ab-test`).

## Evidence
Best-of-6 won blind against single takes ("sounds like me", the other "sounds artificial"); per-line ASR errors 2/65 to 0/65; mix ECAPA 0.786 to 0.833. ECAPA on clips under about 1.5 s is noisy.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
