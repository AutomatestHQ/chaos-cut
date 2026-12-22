---
name: subtitles
description: >-
  Use when a video needs sidecar subtitle files (SRT/VTT) for YouTube: Arabic and English tracks, cue timing and reading speed, RTL-correct files, multi-language upload, and no double text with burned-in captions.
owns: [publish_gate.sidecar]
owner: Shorts Director
---
# Aspect card: subtitles

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value.

## Inputs
- Approved script and word-level ASR (house ASR profile: `captions-ar-en` card, key `asr`)
- Final cut timeline (cues follow the FINAL edit)

## Params (house keys)
| Key | What |
| --- | --- |
| `publish_gate.sidecar.max_chars_per_s` | reading speed, characters per second |
| `publish_gate.sidecar.max_lines` | lines per cue |
| `publish_gate.sidecar.max_chars_per_line` | characters per line |
| `publish_gate.sidecar.cue_s_range` | cue length range, seconds |
| `publish_gate.sidecar.min_gap_frames` | gap between cues, frames |

## Rules
- Sidecar subtitles are text tracks the viewer toggles; captions-ar-en is burned into the picture. Keep them separate decisions per video.
- Cue numbers are the `publish_gate.sidecar` house keys; `skills/publish-gate` exports (`export_sidecar_srt.py`) and checks them. Change them in `shared/house-standards.json` only.

## Commands
```bash
# draft from ASR, then normalise to the approved script (skills/subtitle-asr-draft, skills/word-captions-arabic-english scripts)
ffmpeg -v error -i subs.ar.srt -f srt -   # parses? repeat for subs.en.srt / .vtt
```

## Do not use when
- Burned-in word captions: captions-ar-en card.
- Dub audio itself: `cards/media-types/dub-localization.md`.

## QA checks
- [ ] reading speed at most 17 characters per second (Arabic and English), at most 2 lines, at most 42 characters per line
- [ ] cue duration 1.0-7.0 s, gap at least 2 frames between cues, no cue across a hard cut
- [ ] UTF-8 without BOM; Arabic lines wrapped in RLE/PDF or start with RLM where a line opens with a Latin term or number; punctuation at the visual end of the RTL line
- [ ] one track per language (`ar`, `en`) uploaded as its own language, title/description translations set; auto-translate only as a fallback, never for the main Arabic/English tracks
- [ ] with burned-in captions on screen, the same-language sidecar track is not set to default-on (no double text); the other language is offered

## Level 3 detail (scripts, templates, field lessons)
- `skills/subtitle-asr-draft` (Orchestrator)
- `skills/word-captions-arabic-english`
- `skills/meaning-first-dub-localization` (fitting lines to timing)
- `skills/word-captions-arabic-english` (Arabic/mixed-script bidi isolation, punctuation-by-script `?` vs `؟`, and 2x zoom-crop glyph-shape QA consolidated from `arabic-rtl-copy-and-render-qa`)
