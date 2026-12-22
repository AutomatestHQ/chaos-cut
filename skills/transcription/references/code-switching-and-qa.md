# Egyptian Arabic + English: model evidence, decoding policy and QA checks

Every number below has a source in this repo or in the audit file; none was invented for this page. Thresholds marked "initial" are first values for `asr.qa`, not measured limits.

## Why these models (house `asr`, FINDINGS 8.10 "decided by test", owner 2026-12-11)
| Profile | Result on the two measured episodes (Arabic WER vs the approved transcripts, time) |
| --- | --- |
| GPU large-v3 int8_float16 (2743 MiB) | ep01 0.39 in 3.3 s, ep02 0.148 in 5.7 s |
| CPU medium float32 | ep01 0.407 in 78 s, ep02 0.227 in 115 s |
| CPU large-v3 float32 | OOM-killed on the 6-8 GB reference box (`asr.forbidden`) |
| CPU large-v3 int8 | garbage Arabic (retro-studio `notes/asr/try_clean.json`: 18 tokens, `try_noprompt.json`: 3 tokens, against 62 tokens for medium float32) |
| GPU large-v3 float16 | 4439 MiB, too close to the 4768 MiB gate (`asr.forbidden`) |
The GPU int8_float16 profile is therefore both the fastest and the most accurate one that fits, which is why the owner asked for GPU first (t80u). WER is against the approved script, so ad-libs count as errors; read it as direction.

## Decoding policy (house `asr.language_policy`)
- `language=ar`, temperature 0, beam 5, no previous-text conditioning, word timestamps on, VAD off. The same settings gave every reference run; changing one variable at a time against a human-marked clip is the only way to change them.
- **Prompt = glossary.** A prompt with the dialect phrase and the brand/game/term spellings made large-v3 keep English words that the no-prompt run dropped or garbled (`subtitle-asr-draft` bake-off). Keep it short, in the speaker's register (`templates/prompt.example.txt`). The prompt's hash is stored with the run.
- **Never auto-detect or decode as English for a mixed clip:** auto picked the wrong language per segment and on a whole clip translated instead of transcribing. `asr_qa.py` has a `translation_suspect` check for exactly that (Latin share above 0.8 in an `ar` decode: fail).
- **English terms stay Latin.** Whisper writes them in Latin letters when prompted; `whisper-dialectal` wrote English in Arabic letters and was rejected (WER about 0.78 vs about 0.20 for `qwencleo-asr`, both against other models' outputs: direction only).
- **VAD.** The house profile runs without VAD on the Demucs-cleaned voice. `--vad` (faster-whisper's Silero filter) is available for noisy sources; it is not validated on Egyptian Arabic here, so A/B it on a real clip before using it. Silence-hallucination is caught afterwards by `repeat_loop` and `on_silence`.
- **Word times.** Whisper starts of pause-initial words are far from the speech onset (Arabic median 280 ms, English 175 ms, worst 680 ms); CTC starts are close (Arabic 23 ms, English 42 ms). Use `ctc_align.py` on verbatim text when sync matters, then `caption_sync.py check`; `onset_snap.py` only repairs +-80 ms and keeps about +-100 ms for words with no clear onset (`captions.forced_alignment`, `captions.sync`).
- **Spoken vs script:** the owner rule `captions.text_source` (what the characters actually say) wins; the normaliser lists every difference and defaults to the spoken word.

## ASR QA check ids (`asr_qa.py`, thresholds in `asr.qa`)
| id | fails when | warns when |
| --- | --- | --- |
| `contract` | a word lacks text, start or end, or a start, end or prob is not a finite number (NaN, Infinity, a string): fail, and `normalize_words.py` refuses the file too | |
| `collapsed` | a word has zero length (the AGENTS.md "0.000 s span" rule) | a word is shorter than 0.04 s (initial) |
| `monotonic` | a start goes backwards | an end is more than 10 ms past the next start |
| `smear` | | a word lasts more than 2 s (a word smeared across a pause; initial) |
| `repeat_loop` | the same token repeats more than 3 times in a row (hallucination; initial) | |
| `speech_rate` | | outside 0.8-6 words/s (initial) |
| `confidence` | more than 40 % of words have prob < 0.5 (initial) | more than 20 %; the worst ten are listed with times for the human listen; words with no prob at all count as unknown confidence: listed, and the check warns |
| `translation_suspect` | > 80 % Latin tokens in an `ar` decode | |
| `lang_tags` (stage source) | a word has no `lang` | |
| `on_silence` (`--audio`) | > 5 % of words sit 30 dB under the loudest words (initial; "silent-gap drift") | any word does |
| `within_audio` (`--audio`) | the LATEST word end (maximum over all words, not the last one in the list) is more than 0.1 s after the audio | |
Not covered, by design: wrong-but-plausible words. That is the human listen and the deviation list.

## Reference numbers from real runs (for orientation, not gates)
- Onset snap on Shorts: 28/58 and 47/88 words snapped; ep02-mario 47/88 snapped, applied |shift| median 40 / p90 90 / max 110 ms, residual re-snap median 0 / p90 0 / max 95 ms (`episodes/ep02-mario/notes/production-notes.md`).
- ep02-mario raw ASR: 90 tokens for 88 script words (medium float32, prompt with key terms).
