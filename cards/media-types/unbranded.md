---
name: unbranded
description: >-
  Use when producing an unbranded Short or long-form video that must carry neither retro nor Automatest branding (issue #18).
owner: shared
---
# Media card: unbranded

Ordered links only; rules live in the aspect cards. Overrides below are the only differences for this media type.

## Steps
1. [Neutral brand kit](../../skills/brand-kit-manifest/SKILL.md)
2. [Shorts formula (Shorts only)](../aspects/shorts-formula.md)
3. [Lighting and capture](../aspects/lighting-capture.md)
4. [Voice cleanup](../aspects/voice-cleanup.md)
5. [Retention editing](../aspects/retention-editing.md)
6. [Colour correction](../aspects/colour-correction.md)
7. [Denoise](../aspects/denoise.md)
8. [Matting and cutout](../aspects/matting-cutout.md)
9. [Colour grading](../aspects/colour-grading.md)
10. [Upscaling and resize](../aspects/upscaling-resize.md)
11. [Framing and safe zones](../aspects/framing-safe-zones.md)
12. [Captions (burned-in)](../aspects/captions-ar-en.md)
13. [B-roll and licensing](../aspects/broll-licensing.md)
14. [Motion-graphics beats](../aspects/motion-graphics-beats.md)
15. [Camera moves (zoom, punch-in, angle cuts)](../aspects/camera-moves.md)
16. [Loudness and mastering](../aspects/loudness-mastering.md)
17. [Encoding and delivery](../aspects/encoding-delivery.md)
18. [Subtitles (sidecar)](../aspects/subtitles.md)
19. [QA gate](../aspects/qa-gate.md)

## Overrides
| Aspect | Override | Why |
| --- | --- | --- |
| Brand kit | neutral kit; `brand_isolation_check.py` must PASS before the QA gate | #18 |
| Shorts | `style_pack` neutral; the mascot is an original sprite from the neutral kit, never retro or Automatest assets | brand isolation |
