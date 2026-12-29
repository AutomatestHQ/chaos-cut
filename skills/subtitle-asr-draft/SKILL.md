---
name: subtitle-asr-draft
description: Use when transcribing dialect speech to draft subtitles or a dub source.
---
# Subtitle ASR draft (dialect speech with English terms)

> **Rules and numbers live in the aspect card** [`cards/aspects/subtitles.md`](../../cards/aspects/subtitles.md) (REVAMP card restructure, 2026-12-11). This page keeps the scripts, templates and field lessons for that aspect; where it differs from the card, the card and `shared/house-standards.json` win.

Feeds `skills/meaning-first-dub-localization` (source text) and the caption render in the mode skills (`shared/scripts/video_producer_ctl.py validate-bidi`).

## Bake off, then choose
- Test several ASR models on a real 30 s sample; the owner or a native speaker marks the ground truth. For code-switched dialect speech the best earlier result was a dialect fine-tune (code-switched Whisper-medium); fallback: a large Whisper with a dialect and glossary `initial_prompt`. A generic multilingual ASR auto-detected the wrong language per segment, and on the whole clip silently TRANSLATED instead of transcribing. (Dialect ASR bakeoff notes live in the private brand overlay.)
- Prompting helps: large-v3 with a dialect and glossary prompt kept English phrases that the no-prompt run dropped or turned into nonsense.
- Snap word times to VAD speech (raw end times smear across pauses). Mark uncertain words `[?]`, list each model's reading, ask the owner about the rest. Never guess silently.
- QA with Whisper on CPU float32 or GPU int8_float16 only: int8 on a busy CPU drops phrases.
- **Decode audio with ffmpeg, not PyAV** (2026-12-13, workstation; reinforced 2026-12-29): the installed `av` version clashed with faster-whisper's file decoding (`av.open(..., metadata_errors="ignore")` crash under Python 3.12). Decode to 16 kHz mono float32 PCM with `ffmpeg -nostdin -v error -i IN -ac 1 -ar 16000 -f f32le -` into a numpy array and pass the array to `WhisperModel.transcribe` (never pass raw file paths; applies equally to Best-of-N take scoring in `skills/tts-best-of-n-take-selection/SKILL.md`). Reference implementation: `load16` in `shared/scripts/narration_render/narr_common.py`, used by `asr_check.py` and `final_asr.py` (English narration QA: per-take WER against the script, whole-file diff, ASR aliases such as "clawed" for Claude).

## Trial: RAWI CLI, 2026-12-11 (CPU only)
RAWI (Apache-2.0, v0.1, `pip install rawi-speech`) runs many local Arabic TTS and ASR models behind an OpenAI-compatible server (default 127.0.0.1:11435). It is brand new and mostly single-author. Sample: 80 s of Egyptian Arabic mixed with English tech terms, 4 CPU threads, low priority, GPU hidden.

| Model | WER vs earlier model outputs | Result |
| :--- | :--- | :--- |
| `qwencleo-asr` (Egyptian fine-tune of Qwen3-ASR-1.7B, Apache-2.0) | about 0.20 (CER 0.12) | **Usable subtitle draft.** Keeps English words in Latin letters (winner, privacy, leaderboard, screenshot, recording). Still needs a human pass. |
| `whisper-dialectal` | about 0.78 (CER 0.59) | **Not usable** for mixed speech: writes English in Arabic letters and emits junk tokens. |

`qwencleo-asr` cost: about 10 GB RAM (fp32 on CPU), 65 s wall for 80 s of audio (53 s inference), 3.9 GB model, 2.2 GB venv. It returns **text only: no timestamps, no punctuation.** Take timings from a separate Whisper alignment pass and merge by words.

Caveats: WER is against other models' outputs (no human reference existed) and Latin-letter references penalise Arabized spelling, so read 0.20 vs 0.78 as direction only. Re-test on a human-marked clip before relying on it.

Practicalities: each RAWI model extra needs its own venv (dependencies clash); use `--format json` (no `verbose_json`); timings are per line, not per word. Only two of its Egyptian TTS voices were commercial-use; it has no voice cloning. Check each model's licence.

Other candidates on the 2026-12-06 licence check: faster-whisper with large-v3-turbo (MIT), Qwen3-ASR 0.6B/1.7B (Apache-2.0; Arabic included, Egyptian not listed separately; ships a forced aligner for 11 languages), whisperX for word alignment (BSD-2 code; each alignment model has its own licence). VRAM figures stay unverified until measured.

## Subtitles: owner default (2026-12-05)
- **One hardcoded set:** Egyptian Arabic as the speaker says it; English technical terms stay in English mid-sentence on the same line, with real spaces and without reordering words inside the sentence. One set only, no second track.
- Pipeline: dialect ASR draft, human pass (`python3 skills/subtitle-asr-draft/scripts/lint_deviations.py data/deviations.json` to flag imperative hamza slips like `وأفتكر`/`أسمع` -> `وافتكر`/`اسمع` and repeated ad-lib stems like `فاكر...فاكرها`), word times from a separate alignment step, burn in.
- QA on rendered frames: zoom-crop every overlay and check a shared baseline and spacing, so Latin text does not sit above the Arabic baseline or touch it.

<!-- BEGIN shorts-director-crosslink (added by Shorts Director; additive) -->
Related: for word-synced burned-in captions normalised to an approved script (onset snap, edit remap, RTL with inline LTR terms), see `skills/word-captions-arabic-english`.
<!-- END shorts-director-crosslink -->

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
