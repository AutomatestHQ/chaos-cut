---
name: transcription
description: Use when transcribing speech with word timestamps and sentence segments via Whisper ASR.
---

# Transcription (ASR to caption-ready words)

Use when transcribing speech with word timestamps and sentence segments via Whisper ASR.

## Progressive Disclosure

- Full specification: [references/detailed-spec.md](references/detailed-spec.md).

## Linked Cards & Scripts

- [`cards/aspects/captions-ar-en.md`](../../cards/aspects/captions-ar-en.md)
- [INSTALL.md](INSTALL.md)
- [docs/setup/models.lock.json](../../docs/setup/models.lock.json)
- [MANIFEST-ENTRY.md](MANIFEST-ENTRY.md)
- [references/gpu-gate-contract.md](references/gpu-gate-contract.md)
- [references/code-switching-and-qa.md](references/code-switching-and-qa.md)
- [references/output-format.md](references/output-format.md)
- [references/speech-clip-content-qa.md](references/speech-clip-content-qa.md)
- [references/audit-2026-12-12.md](references/audit-2026-12-12.md)
- [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md)
- [shared/house-standards.json](../../shared/house-standards.json)
- [qa.yaml](qa.yaml)

## Referenced Files

`skills/word-captions-arabic-english`, `skills/subtitle-asr-draft`, `words.raw.json`, `transcribe.py`, `scripts/gpu_gate.py`, `skills/gpu-watch/scripts/gate.py`, `skills/workstation-gpu-session`, `word-captions-arabic-english/scripts/transcribe_words.py`, `asr_profile.py`, `templates/prompt.example.txt`, `normalize_words.py`, `templates/glossary.example.json`, `words_schema.py`, `ctc_align.py`, `caption_sync.py`, `spoken_vs_script.py`, `asr_qa.py`.

## Use when

Use when transcribing Arabic/English speech to word-timed JSON via GPU-gated faster-whisper (`VP_GPU_*` policy in [references/detailed-spec.md](references/detailed-spec.md)).
