---
name: word-captions-arabic-english
description: Use when rendering word-timed Arabic, English, or mixed RTL/LTR captions in Remotion Shorts.
---

# Word captions: Arabic + English, onset-snapped

Use when rendering word-timed Arabic, English, or mixed RTL/LTR captions in Remotion Shorts.

## Progressive Disclosure

- Full specification: [references/detailed-spec.md](references/detailed-spec.md).

## Linked Cards & Scripts

- [`cards/aspects/captions-ar-en.md`](../../cards/aspects/captions-ar-en.md)
- [`skills/transcription`](../transcription/SKILL.md)
- [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md)
- [shared/house-standards.json](../../shared/house-standards.json)

## Referenced Files

`skills/meaning-first-dub-localization`, `skills/subtitle-asr-draft`, `data/edl.json`, `data/words.raw.json`, `data/words.source.json`, `data/words.json`, `data/onset_snap_report.json`, `transcribe.py`, `transcribe_words.py`, `skills/transcription/scripts/normalize_words.py`, `normalize_words.py`, `notes/production-notes.md`, `onset_snap.py`, `ctc_align.py`, `jonatasgrosman/wav2vec2-large-xlsr-53-arabic`, `onset_snap_report.json`, `words.json`, `remotion-vertical-short/templates/PhraseCaption.tsx`, `words.raw.json`, `shared/scripts/text_layout.py`, `skills/video-qa-gate/scripts/text_alignment.py`, `fonts-manifest.json`, `skills/brand-kit-manifest/scripts/fetch_fonts.sh`, `PhraseCaption.tsx`, `bidiRuns.ts`, `templates/brand-kit.retro.example.json`, `templates/brand-kit.automatest.example.json`, `skills/video-qa-gate/scripts/caption_typography_check.py`, `text_alignment.py`, `skills/video-qa-gate/references/qa-items.sprite-typography.json`, `cards/aspects/retention-editing.md`.

## Use when

Use when building word-timed Arabic, English, or mixed RTL/LTR captions; supports `--merge-hyphens` (`merge_hyphens=False` default) and `captions.hyphen_merge_max_gap_s` per [references/detailed-spec.md](references/detailed-spec.md).
