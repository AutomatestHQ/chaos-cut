# Output format (what the caption builder and the other skills read)

## words.raw.json (transcribe.py): evidence, never edited
```json
{ "schemaVersion": "1.1", "timeline": "source", "language": "ar",
  "model": "faster-whisper large-v3 int8_float16 (cuda)",
  "words": [ {"word": "أهلا", "start": 0.10, "end": 0.45, "prob": 0.95}, {"word": "mario", "start": 2.30, "end": 2.80, "prob": 0.70} ],
  "segments": [ {"start": 0.1, "end": 3.7, "text": "...", "avg_logprob": -0.21, "no_speech_prob": 0.01} ],
  "run": { "engine": {"faster_whisper": "1.2.1", "ctranslate2": "4.9.4"}, "model_source": "local-locked|hub-unpinned", "model_verification": {"files": 1, "method": "sha256|marker"}, "allow_unpinned": false, "unpinned": [], "pins": {"faster_whisper": "1.2.1", "ctranslate2": "4.9.2"}, "device": "cuda",
           "compute_type": "int8_float16", "audio": "voice_clean.wav", "audio_sha256": "...", "audio_seconds": 41.2,
           "decoding": {"language": "ar", "temperature": 0.0, "beam_size": 5, "vad_filter": false, "condition_on_previous_text": false,
                        "word_timestamps": true, "initial_prompt_sha256": "..."},
           "detected_language": "ar", "language_probability": 0.99, "wall_seconds": 5.7,
           "gate": {"decision": "run", "source": "watcher|builtin|none", "reason": "..."} } }
```
Seconds are floats rounded to ms, on the audio's own (source) timeline. Tokens are Whisper words with punctuation as heard; blank tokens are dropped. The first four keys of each word (`word, start, end, prob`) are the same as the pre-existing `transcribe_words.py` output, so old tooling still reads it; `segments` and `run` are additions.

## words.source.json (normalize_words.py): the file onset_snap.py and remap_timeline.py read
Same envelope without `segments` and `run`, plus `"normalised_from"` and `"script_aligned"`. Each word: `word, start, end, lang` (`ar|en|num`), optional `prob`, `key` (emphasis `hot|bad|good|info`, resolved to colours by the brand kit), `src` (`script|split|merge|glossary` when the text differs from the raw token), and `timing_src` after a CTC merge.

## words.json (edited timeline) 
`remap_timeline.py` output with `"timeline": "edited"`: the only file Remotion reads. Invariants checked by `onset_snap.py` and `asr_qa.py`: `start < end`, every end <= next start, no word with zero length, `end` not past the audio.

## deviations.json
`{"deviations": [{"id": "d@2.85-e693e0", "kind": "replace|extra_spoken|missing_spoken", "script": "...", "spoken": "...", "t0": 2.85, "t1": 3.70, "decision": "spoken|script|drop"}]}`. `decisions.json` is `{"d@2.85-e693e0": "script"}`; an id is the start time plus the first 6 hex digits of the SHA1 of kind, script text and spoken text, so it does not change when another deviation appears or disappears, and a saved decision for text that changed no longer matches (error, exit 2). Values are exactly `script`, `spoken` or `drop`.

## Legacy list schema
`ctc_align.py`, `caption_sync.py`, `spoken_vs_script.py` use `[{"w","s","e","src"?}]`; they now also accept the canonical envelope. Convert explicitly with `words_schema.py to-legacy|to-canonical`, and copy CTC times back onto the canonical file by index with `words_schema.py merge-times`.

## ASR QA report (asr_qa.py --report)
`{"status": "pass|warn|fail", "checks": [{"id","status","detail", ...}], "counts": {...}}`; the check ids are listed in [code-switching-and-qa.md](code-switching-and-qa.md).
