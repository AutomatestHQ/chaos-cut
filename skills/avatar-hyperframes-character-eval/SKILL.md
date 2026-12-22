---
name: avatar-hyperframes-character-eval
description: Use when a 2D character explainer (character plus cards, captions and a voice-over, rendered from HTML) is proposed with HyperFrames, and you need the 2026-12-04 hands-on evaluation; what works on the box, caveats, and why no spec was filed. Related to the pixel companion family.
---
# HyperFrames 2D character explainer: evaluation (2026-12-04)

Family (c) neighbour: `skills/avatar-pixel-companion` (owned by Shorts Director and Course Producer). Acceptance: `skills/avatar-likeness-voice-acceptance`.

## Use when
- You want a simple 2D character with a two-mouth amplitude flap, cards and captions over a cloned-voice clip, built as HTML/CSS/JS (GSAP) and rendered frame by frame in Chrome to MP4.

## Don't use when
- You need lip-synced or expressive talking (use `skills/anime-portrait-talking-rig`) or a photoreal result.
- You need a branded Shorts pipeline: use the repo's Remotion path.

## Findings
- HyperFrames (Apache-2.0, npm package `hyperframes`) installs with `npx`, `doctor` passed on the box (Node 22.19+, FFmpeg, Chrome). A 5 s hands-on render (1080x1920, 30 fps, H.264 + AAC) used a stand-in pixel sprite, a card and a caption, with mouth-open frames triggered by audio amplitude events; stills matched the events.
- Caveats: compositions must register a paused GSAP timeline on `window.__timelines` (or set `data-no-timeline`); do not call `play()` or `currentTime` on media (the renderer owns seeking); wait for `document.fonts.ready` before registering the timeline when loading web fonts. Lint gave 0 errors and 2 structure warnings on the sample.
- Verdict then: a recommendation only. No skill spec was filed because the brand kit, character art and approved voice were missing; the other repos in that comparison did not produce a likeness character.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
