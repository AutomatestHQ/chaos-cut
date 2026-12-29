---
name: tts-best-of-n-take-selection
description: Use when rendering dub or narration lines with a cloned voice and you need the best take per line.
---
# Best-of-N take selection

## Inputs
- A frozen preset (model, adapter, sampling, decode), the localized lines with slot times, N seeds (approved set: 1234, 2024, 3141, 4096, 7777, 9999).
- Per-take scores: duration, WER, extra ASR words, ECAPA vs held-out real clips, contour correlation, clipping, longest internal silence, gibberish tail (`skills/tts-voice-clone-ab-tuning/scripts/voice_metrics.py`).

## Outputs
- `picks.json` (one seed per line, runner-up, eligibility) and a placed mix at natural speed.

## Steps
1. **Batched single-GPU-load TTS synthesis:** Load the TTS model onto the GPU once per batch across multi-scene scripts, seed immediately before each generate, render every line N times in that single process, write each take to disk as it is made, and log each render as one JSON line (`skills/tts-voice-clone-ab-tuning/scripts/render_log.py`). Unload the TTS model before ASR/scoring to avoid repeated cold model loads and VRAM fragmentation. Keep the original seed's take in the pool.
2. **PyAV-free FFmpeg PCM ASR scoring:** Decode every take to 16 kHz mono `f32le` PCM via `ffmpeg -nostdin -v error -i IN -ac 1 -ar 16000 -f f32le -` into a float32 numpy array and pass that numpy array into `WhisperModel.transcribe()` (avoids the PyAV `av.open(..., metadata_errors="ignore")` crash under Python 3.12; never pass raw audio file paths to `WhisperModel.transcribe()`). Reference helpers: `load16` in `shared/scripts/narration_render/narr_common.py` and `decode_audio_16k_mono_f32` in `skills/word-captions-arabic-english/scripts/transcribe_words.py` (matches `skills/subtitle-asr-draft/SKILL.md`). Run ASR in CPU float32 or GPU int8_float16; run ECAPA on CPU.
3. `python3 skills/tts-voice-clone-ab-tuning/scripts/pick_best_take.py takes.json picks.json`. Lexicographic:
   1. hard filters: no clipping, no internal silence >= 1.00 s (shorter teaching-style comma pauses are fine), no gibberish tail, fits the slot at natural speed (start up to 0.50 s early, end >= 0.10 s before slot end, >= 0.12 s gap), fewer than 3 extra ASR words;
   2. lower WER; 3. higher ECAPA; 4. higher contour correlation; 5. closest duration to the median duration computed across **all N candidate takes** for that line (never a single-element `np.median([dur])` no-op).
4. A line with no eligible take: rephrase it shorter (`skills/meaning-first-dub-localization`) or render more seeds. Never speed it up (atempo 1.0).
5. Present the result as one side of a blind A/B (`skills/tts-blind-ab-test`).

## Evidence
Best-of-6 won blind against single takes ("sounds like me", the other "sounds artificial"); per-line ASR errors 2/65 to 0/65; mix ECAPA 0.786 to 0.833. ECAPA on clips under about 1.5 s is noisy.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
