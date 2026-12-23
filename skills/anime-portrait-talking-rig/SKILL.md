---
name: anime-portrait-talking-rig
description: Use when animating a still portrait with Rhubarb visemes, springs, blinks, and synced voice.
---

# Anime portrait talking rig (local; Vulkan x4 prep + CPU rig)

Use when animating a still portrait with Rhubarb visemes, springs, blinks, and synced voice.

## Progressive Disclosure

- Full specification: [references/detailed-spec.md](references/detailed-spec.md).
- Preview and animatic route only; deliverables use `skills/anime-character-package` (or `avatar-pixel-companion` for pixel companion states) unless explicitly overridden by the owner.
- NO neural/AI lip-sync. Instead they get full 60fps high-quality frame animation whose mouth shapes match the words.

## Linked Cards & Scripts

- [`cards/media-types/avatar-anime-cartoon.md`](../../cards/media-types/avatar-anime-cartoon.md)
- [<brand-overlay>/characters/<anime-presenter>](chaos://brand-overlay/characters/<anime-presenter>)
- [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md)
- [shared/house-standards.json](../../shared/house-standards.json)

## Referenced Files

`research/anime-acting/REPORT.md`, `skills/anime-character-package`, `skills/anime-character-package/templates/beats.example.json`, `check_anime_timeline.py`, `skills/avatar-realistic-digital-twin`, `skills/avatar-pixel-companion`, `portrait.json`, `skills/anime-art-upscale-x4`, `skills/anime-portrait-layer-split`, `skills/anime-viseme-timing`, `skills/anime-drawn-mouth-set`, `skills/anime-motion-expression-timeline`, `templates/portrait.example.json`, `<config>/portrait.json`, `measure_grid.py`, `docs/setup/ab-records/anime-upscale-x4-spdx-2026-12-20.json`, `words.py`, `render.py`, `make_clip.sh`, `templates/expressions.example.json`, `master_audio.sh`, `prep.py`, `qa.py`, `skills/anime-portrait-talking-rig/SKILL.md`, `references/commercial-license-matrix.md`, `references/avatar-voice-dub-license-addendum.md`, `references/approved-v4-recipe.md`, `references/digital-twin-cinema-and-presets.md`, `skills/brand-overlay-loader/SKILL.md`.

## Use when

Use for preview/animatic 2D portrait talking rigs driven by Rhubarb visemes and 60 fps springs.

## Don't use when

Do not use for final deliverables (use `skills/anime-character-package`) or photoreal digital twins.

## Inputs

Portrait config (`portrait.json`), clean voice WAV, exact script text, and optional expressions JSON.

## Outputs

60 fps rendered MP4 clip, synced audio master, and QA contact sheet.

## Steps

Follow the 4-stage prep, viseme timing, render, and QA workflow in [references/detailed-spec.md](references/detailed-spec.md).
