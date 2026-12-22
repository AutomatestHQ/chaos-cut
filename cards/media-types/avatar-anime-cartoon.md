---
name: avatar-anime-cartoon
description: >-
  Use when an anime or cartoon avatar of a presenter or character must talk on screen.
owner: Course Producer (moved; the owner's rule added)
---
# Media card: avatar-anime-cartoon

Ordered links only; rules live in the aspect cards. Overrides below are the only differences for this media type.

## Steps
1. [Provenance](../../skills/ai-generated-asset-provenance/SKILL.md)
2. [Character package: spec, validate, timeline, render, QA](../../skills/anime-character-package/SKILL.md)
3. [Anime pipeline parts (see overrides)](../../skills/anime-portrait-talking-rig/SKILL.md)
4. [Drawn mouth set](../../skills/anime-drawn-mouth-set/SKILL.md)
5. [Viseme timing](../../skills/anime-viseme-timing/SKILL.md)
6. [Motion and expressions](../../skills/anime-motion-expression-timeline/SKILL.md)
7. [Character animation](../aspects/character-animation.md)
8. [Voice cleanup](../aspects/voice-cleanup.md)
9. [Captions (burned-in)](../aspects/captions-ar-en.md)
10. [Motion-graphics beats and loops](../aspects/motion-graphics-beats.md)
11. [Loudness and mastering](../aspects/loudness-mastering.md)
12. [Thermal and GPU session](../aspects/thermal-gpu-session.md)
13. [Encoding and delivery](../aspects/encoding-delivery.md)
14. [Acceptance](../../skills/avatar-likeness-voice-acceptance/SKILL.md)
15. [QA gate](../aspects/qa-gate.md)

## Overrides
| Aspect | Override | Why |
| --- | --- | --- |
| Deliverable | 60 fps from real animated frames: drawn or generated keyframes plus in-betweens, frame-by-frame mouth shapes, blinks and secondary motion | the owner 2026-12-11 |
| Do not use / acceptance | NO mouth-warp lip-sync of a still as the deliverable (no jaw/mouth warp on one portrait, no Wav2Lip/MuseTalk/SadTalker-style patch) | the owner 2026-12-11 |
| anime-portrait-talking-rig v4 | single-still puppet with jaw warp = preview/animatic only, not a deliverable; its timing, mouth set and QA steps stay usable | conflicts with the owner's rule (flagged, not deleted) |
| Captions | text is what the character actually says (verbatim ASR), starts from CTC forced alignment | the owner 2026-12-11 |
| Music bed | long dialogue uses `bgm.long_dialogue`, not the Shorts bed | the owner 2026-12-11 |
| Branding | non-retro work carries no retro mark on any layer (cold open, HUD, speaker plates, end card, renderer defaults); run `brand_isolation_check.py` on the render scripts too | the owner 2026-12-11 |
