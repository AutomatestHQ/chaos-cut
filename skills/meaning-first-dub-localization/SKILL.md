---
name: meaning-first-dub-localization
description: Use when dubbing or translating recorded speech into another language (AI dub, voice-clone dub, subtitles that must fit timing); accurate transcript, sentence-level segmentation, meaning-first localization by a strong model, fitting lines by rephrasing instead of speeding up, a review table, WER checks and a clean room-tone mix.
---
# Meaning-first dub localization

## Inputs
The source video and audio, an accurate source transcript, the slot times.

## Outputs
An owner-approved review table of localized lines and a placed dub mix at natural speed (atempo 1.0).

Voice rendering: `skills/tts-best-of-n-take-selection`.

Stages: transcribe, segment, localize, fit, render, mix, check. The voice itself is covered by `tts-voice-clone-ab-tuning`. For captions use `word-captions-arabic-english`, and for loudness of the final video `voice-cleanup-loudness`.

## Steps
Run stages 1 to 6 below in order; each is a gate for the next.

## 1. Transcribe accurately
- Bake off several ASR models on a real 30 s sample before choosing, and let the owner (or a native speaker) mark the ground truth. For code-switched dialect speech the best model was a dialect fine-tune (a code-switched Whisper-medium), with a large Whisper plus a dialect and glossary prompt as the fallback. A generic multilingual ASR auto-detected the wrong language per segment, and on the whole clip it silently TRANSLATED instead of transcribing.
- Prompting helps: large-v3 with a dialect and glossary `initial_prompt` kept the English phrases that the no-prompt run dropped or turned into nonsense.
- Snap word times to VAD speech: raw word end times smear across pauses and fillers.
- Mark uncertain words with `[?]`, list each model's reading, choose by context, and ask the owner about the rest. Never guess silently.
- A clip cut mid-sentence starts and ends with orphan words: note them, don't translate them as if whole.

## 2. Segment at sentence or clause boundaries
- Merge ASR segments into whole sentences or clauses before translating. Never cut a clause in half.
- One unit per thought. If two lines are one sentence (a clause ending in a comma), localize them together and render them as one unit if the prosody breaks.

## 3. Localize for meaning, not word for word
- Give the model the whole passage, the speaker's role and audience, a glossary of locked terms, and each sentence with its neighbours. Ask for natural, spoken target-language lines that keep the intent, the jokes and the register.
- Use a strong model for this step. A small local quantized coder model translating fragment by fragment invented words and mistranslated idioms.
- Keep a **review table** (`templates/script-review.md`): source sentence, uncertain words, literal meaning, localized line, fit estimate and a shorter alternative. The owner approves the text BEFORE any audio is rendered.
- **Root cause on record:** in the first pipeline, 8 of 10 English lines were wrong. Seven came from segmentation cutting clauses in half plus context-free translation by a small local model. One came from an ASR error ("breaking rights" for "bragging rights") that the translation then garbled further.

## 4. Fit each line by rephrasing, never by speeding up
- **Hard rule: atempo 1.0. No time-stretching of speech.** The owner rejected sped-up lines. An earlier 0.88-1.15x stretch clamp is retired.
- Slot = this line's source start to the next line's source start. A line may start up to 0.5 s early into silence, never into the previous line. It must end at least 0.10 s before its slot end, with at least 0.12 s between lines.
- For every line, write the primary plus up to three shorter rephrases with the same meaning. Render all of them, then let `scripts/place_lines.py` pick the combination with the fewest rephrases that fits at natural speed. Add pauses rather than stretch when a line is short.
- If nothing fits, write a shorter line or merge it with a neighbour. Do not speed up.

## 5. Mix cleanly
- `scripts/mix_bed.py`: a synthetic, non-repeating pink-noise room tone at -58 dBFS under the whole track, 6 ms and 15 ms fades on each line, highpass at 60 Hz, DeepFilterNet3, then the house linear master last (`master_linear.sh`, -14 LUFS (house key loudness.integrated_lufs)); scratch files go to a temp dir.
- **Lesson:** a "frog croak" every 0.85 s in the pauses came from looping the "quietest second" of the source as room tone. The source was gated, so that second held the tail of a word. Never loop real audio as a bed. Verify with a pause-level histogram: no digital-zero frames and no bursts above the bed.

## 6. Check
- ASR read-back of the final mix against the spoken script (`scripts/wer.py`, per line and whole clip). The reference result was 3/65 words (4.6%) on the whole clip, 0/65 per line after best-of-N takes. Contractions ("what'll" heard as "what will") are worth a listen, not always a defect.
- Duration exact, no overlap, every line inside its slot, peak and clipping checked.
- Mux onto the source video and deliver as a blind pair against the current favourite when testing a change (`tts-voice-clone-ab-tuning`).
- The owner's ear decides. Report uncertain words and any rephrase that drops content.

## Helper files
- `shared/scripts/english_dub_chain/cue_manifest.py`: per-cue prosody manifest builder, validator, and non-destructive `reanalyze_speakers` refresh.
- `scripts/place_lines.py`: natural-speed placement and rephrase choice (JSON in, placement table out).
- `scripts/mix_bed.py`: room-tone bed mix and light mastering.
- `scripts/wer.py`: per-line and whole-text WER.
- `templates/script-review.md`: the owner's review table.

## Per-cue prosody manifest
Use `shared/scripts/english_dub_chain/cue_manifest.py` (`schema_version = 1`) to track per-cue localization and prosody state across re-runs without losing manual edits:
- Required cue fields: `cue_id`, `start_s`, `end_s`, `source_text`, `translation`, `speaker`, `gain_db`, `speed`, `direction`, `instruct`, `effect_preset`, `voice_override`.
- Validation rejects duplicate or blank `cue_id`, negative durations (`end_s < start_s`) or negative `start_s`, non-finite `gain_db`, and non-finite or non-positive `speed` (`speed <= 0`). Final dub placement stays `atempo 1.0` with no time-stretching.
- `reanalyze_speakers(manifest, new_diarization_spans)` returns a new manifest updating only `speaker` by maximum temporal overlap across validated spans (keeping the current speaker on zero overlap or exact ties) while preserving `cue_id`, timings, `source_text`, `translation`, `gain_db`, `speed`, `direction`, `instruct`, `effect_preset`, and explicit `voice_override` unchanged.
- **Egyptian Arabic dialect-mapping verification:** Never assume generic Arabic or upstream multi-dialect labels map accurately to Egyptian Arabic (Masri). Before locking `direction`, `instruct`, or `voice_override`, verify the mapping on a native Egyptian Arabic sample with inline English technical terms by owner ear-check rather than trusting MSA defaults or unverified dialect tags.

## In video-producer (sync 2026-12-11)
- Single source of truth: `the upstream repository` `skills/meaning-first-dub-localization/SKILL.md`.
- Names in backticks such as `video-qa-gate`, `voice-cleanup-loudness`, `word-captions-arabic-english` and `presenter-matting` refer to the general QA, loudness, caption and matting references maintained in this repo by Shorts Director. Loudness target everywhere: -14 LUFS (house key loudness.integrated_lufs) (see the loudness reference).
- Licences: check every new tool against `references/commercial-license-matrix.md` and `references/avatar-voice-dub-license-addendum.md`.
- **Rule for every dub in this repo:** never speed up speech (atempo 1.0, no time-stretch). If a line does not fit, rephrase it shorter or add a pause; the old 0.88-1.15x atempo clamp is retired.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
