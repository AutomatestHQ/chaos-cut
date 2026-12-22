---
name: transcription
description: Use when speech must be turned into word-timed text on any device; Egyptian Arabic with inline English terms (or English only) via faster-whisper large-v3 on the GPU, held or run by the GPU watcher and never silently moved to the CPU, then normalised to the approved script, QA'd, and handed to the caption builder, subtitles or dub chain.
---
# Transcription (ASR to caption-ready words)

> Rules and numbers: house keys `asr.*` in `shared/house-standards.json` and the aspect card [`cards/aspects/captions-ar-en.md`](../../cards/aspects/captions-ar-en.md) (owner of `asr`). This skill is the runnable, device-independent way to do it; where it differs from the card or the house file, those win.
> Self-contained: install and model fetch are in [INSTALL.md](INSTALL.md); every model is pinned with SHA256 in [docs/setup/models.lock.json](../../docs/setup/models.lock.json) (the one model lock). Short manifest entry: [MANIFEST-ENTRY.md](MANIFEST-ENTRY.md).

## Use when
- You need word timestamps for burned-in captions, sidecar subtitles, lip-sync word timings, a dub source, or a WER read-back.
- You must reproduce the house transcription on a new machine (any agent, any host, with or without a GPU).

## Do not use when
- You build the caption layer itself (Remotion, fonts, safe zones, onset snap, edit remap): `skills/word-captions-arabic-english` (this skill feeds it).
- You pick an ASR model for a new dialect or draft a dub source: `skills/subtitle-asr-draft` (bake-off, RAWI trial); results go back into `models.lock.json` only after a real-clip A/B.
- You clone or generate voices: the `tts-*` skills.

## Pipeline (one planned pass, then only justified slices)
```bash
S=skills/transcription/scripts; W=skills/word-captions-arabic-english/scripts
python3 $S/fetch_asr_models.py                                   # once per device: pinned, checksum-verified (INSTALL.md)
python3 $S/transcribe.py audio/voice_clean.wav data/words.raw.json --script script.txt          # Drive script seeds initial_prompt; GPU first, see "GPU first"
python3 $S/asr_qa.py data/words.raw.json --audio audio/voice_clean.wav                              # mechanical gate on the raw evidence
python3 $S/normalize_words.py data/words.raw.json data/words.source.json --script script.txt --script-sync \
        --glossary data/glossary.json --deviations-out data/deviations.json                        # --script-sync: near-matches adopt Drive script, spoken extras kept; re-run with --decisions
# human listen to every deviation and every low-confidence word; write data/decisions.json {"<id>": "script"|"spoken"|"drop"}; re-run with --decisions
python3 $S/asr_qa.py data/words.source.json --stage source --audio audio/voice_clean.wav
# default-first, verbatim text only: CTC forced alignment (anchors Latin/numeric tokens to bounded Whisper spans), pause-initial sync gate, fine onset snap, remap, and post-remap check
python3 $W/ctc_align.py audio/voice_clean.wav data/words.source.json data/words.ctc.json --lang ar
python3 $S/words_schema.py merge-times data/words.source.json data/words.source.json --times data/words.ctc.json
python3 $W/caption_sync.py check audio/voice_clean.wav data/words.source.json || \
  python3 $W/caption_sync.py fix audio/voice_clean.wav data/words.source.json --out data/words.source.json
python3 $W/onset_snap.py --audio audio/voice_clean.wav --words data/words.source.json --out data/words.source.json --report data/onset_snap_report.json --window 0.06 --keep-first
python3 $W/remap_timeline.py --edl data/edl.json --words data/words.source.json --out remotion/public/data/words.json
python3 $W/caption_sync.py check audio/voice_edit.wav remotion/public/data/words.json
```
Raw is evidence: `words.raw.json` is never edited, normalised output is a separate file, and a QA pass is not proof of correct words (read the text, listen to the flagged ones).

## GPU first (owner 2026-12-12: GPU is faster and more accurate; no CPU fallback)
- `transcribe.py` asks `scripts/gpu_gate.py` before loading the model. The gate asks the **GPU watcher** when one is present (env `VP_GPU_WATCH_CMD`, else `skills/gpu-watch/scripts/gate.py`; contract in [references/gpu-gate-contract.md](references/gpu-gate-contract.md)) and otherwise runs a built-in check (free VRAM by the house formula, hottest of GPU/CPU below `rog.thermal.pause_c`).
- Answers: **run** -> house GPU profile (`asr.gpu`: large-v3 int8_float16, about 2.7 GB VRAM). **hold** -> the job waits (`--wait SECONDS` keeps asking every `retry_after_s`) or exits 75 with the reason; process something else meanwhile; it is NOT run on the CPU (this includes `nvidia-smi` present but failing or timing out, and an unreadable GPU or CPU temperature: the check retries, it does not guess). **no_gpu** (no `nvidia-smi` binary at all) -> exit 3 with the instruction to choose the CPU on purpose.
- CPU is an explicit choice only: `--device cpu` runs `asr.cpu_fallback` (medium float32, about 20x slower: 78 s and 115 s vs 3.3 s and 5.7 s on the two measured episodes; WER 0.41 / 0.23 vs 0.39 / 0.15). Forbidden everywhere (`asr.forbidden`): large-v3 float16/float32 on the GPU (too close to the VRAM gate) and any large model on CPU. `--no-gate` is for the owner and is written into the output's `run.gate`.
- A GPU job is a ROG job: one model per process, unload before the next, the resident service rules and fan handling of `skills/rog-gpu-session` / the `thermal-gpu-session` card apply. llama-coder stays off.
- Legacy `word-captions-arabic-english/scripts/transcribe_words.py` + `asr_profile.py` (the course producer's auto-CPU fallback when VRAM is unknown) still work for old episodes; new work uses this skill. Retiring them is an open decision (REVIEW_REQUEST.md).

## Model choice (pinned; details and evidence in [references/code-switching-and-qa.md](references/code-switching-and-qa.md))
| Use | Model | Pin |
| --- | --- | --- |
| Production, GPU | faster-whisper `large-v3`, int8_float16 | `faster-whisper==1.2.1`, `ctranslate2==4.9.4`, Systran/faster-whisper-large-v3 @ `edaa852` |
| Explicit CPU | `medium`, float32 | Systran/faster-whisper-medium @ `08e178d` |
| Smoke / CI-class box | `small` | Systran/faster-whisper-small @ `536b066` |
| Forced alignment | CTC wav2vec2 (ar: jonatasgrosman xlsr-53 Apache-2.0; en: torchaudio base 960h) | revisions and hashes in the lock |
Not adopted (candidates only, no production run): whisperX, Qwen3-ASR, RAWI `qwencleo-asr` (text only, CPU, no timestamps), `whisper-dialectal` (rejected).

## Arabic and English together
- Decode with `language=ar` plus a glossary prompt (`templates/prompt.example.txt`): Egyptian Arabic words and English terms in one pass. Never decode the clip as `en` or auto-detect (it picked the wrong language per segment and silently translated). English-only clips (dub chain, English podcast) decode with `--lang en`.
- Latin tokens stay Latin; `normalize_words.py` tags every word `lang` = `ar`, `en` or `num` by script and applies a glossary spelling (`templates/glossary.example.json`) so game and brand names are cased right. The caption builder isolates `en` words as inline LTR (bidi rules: `cards/aspects/captions-ar-en.md` and `skills/word-captions-arabic-english`).
- Displayed text is what was spoken: the script never overrides audio that says something else (`captions.text_source`); each difference is a listed deviation with times and a human decision.

## Output contract
Canonical word file: `{"schemaVersion","timeline":"source"|"edited","language","words":[{"word","start","end","prob"?,"lang"?,"key"?}]}` ([references/output-format.md](references/output-format.md)). `words_schema.py` converts to and from the legacy `{w,s,e}` list used by `ctc_align.py`, `caption_sync.py`, `spoken_vs_script.py`.

## QA checklist
- [ ] `run` block shows the house profile, a `local-locked` model, versions equal to the pins, and the gate answer (or `--device cpu` chosen on purpose)
- [ ] `asr_qa.py` raw and source: no `fail`; every `warn` looked at; low-confidence list listened to
- [ ] every deviation has a decision; ad-libs kept, misheard words fixed from the script; negations intact
- [ ] language tags present, English terms spelled from the glossary; a 2x crop of an inline-LTR phrase in the render
- [ ] after any trim or mute, rescan the kept audio (clip QA rules: [references/speech-clip-content-qa.md](references/speech-clip-content-qa.md))
- [ ] the audit file lists what this run used; update [references/audit-2026-12-12.md](references/audit-2026-12-12.md) when a model or setting changes

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).

## Locked model, engine pins, QA limits
- `transcribe.py` refuses to run on a model that is not a locked, verified local copy, and on a faster-whisper or ctranslate2 that differs from `asr.pins`; `--allow-unpinned` is a recorded trial override, `--verify` re-hashes. `asr_qa.py` raw check `provenance` fails any file that used the override. See [INSTALL.md](INSTALL.md).
- `normalize_words.py`: Arabic-Indic digits fold to ASCII (`num`); the glossary takes multi-word keys and Arabic-script aliases (`سيلينيوم ويب درايفر` -> `Selenium WebDriver`); a decision id that matches no deviation is an error (exit 2); ids come from the raw ASR and script only, so one decision never renames another.
- `asr_qa.py RAW --script SCRIPT.txt` adds the WER and CER checks, `--deviations DEV.json` the deviation-rate check, `--require-decisions` fails any deviation without an explicit person's decision. All limits are `asr.qa.*` house keys and listed in `asr.qa.unmeasured` (first guesses, not measured). Loop detection compares folded forms and repeated phrases. The skill's QA items are declared in [qa.yaml](qa.yaml).
- Watcher settings are checked: any `VP_GPU_*` environment variable that is not a known name (`asr.gate.env_known`, today `VP_GPU_WATCH_CMD`) is a misspelt watcher setting. The gate prints an error naming it on stderr and answers hold (75); it does not run, and it does not use the CPU. ([references/gpu-gate-contract.md](references/gpu-gate-contract.md))
- Non-finite timestamps (NaN, Infinity) fail `asr_qa.py` and are refused by `normalize_words.py` and `spoken_vs_script.py`; `spoken_vs_script.py` exits 2 on malformed input (1 stays "they differ" with `--fail-on-diff`). Deviation ids are `d@TIME-HASH6` (content based); a decisions file with another value than script|spoken|drop, or an id that matches nothing, is an error (exit 2). `asr_qa.py` prints the list of interim thresholds with every result and writes it to the report.
