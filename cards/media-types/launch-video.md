---
name: launch-video
description: >-
  Use when producing a horizontal 16:9 launch or teaching video with motion graphics with a brand supplied by an optional private brand overlay, or with the neutral defaults when no overlay is configured.
owner: shared
---
# Media card: launch-video

Ordered links only; rules live in the aspect cards. Overrides below are the only differences for this media type.

## Steps
1. [Brand kit and optional brand overlay](../../skills/brand-overlay-loader/SKILL.md)
2. [Brand kit manifest](../../skills/brand-kit-manifest/SKILL.md)
3. [Shorts formula (Shorts only)](../aspects/shorts-formula.md)
4. [Lighting and capture](../aspects/lighting-capture.md)
5. [Voice cleanup](../aspects/voice-cleanup.md)
6. [Retention editing](../aspects/retention-editing.md)
7. [Colour correction](../aspects/colour-correction.md)
8. [Denoise](../aspects/denoise.md)
9. [Matting and cutout](../aspects/matting-cutout.md)
10. [Colour grading](../aspects/colour-grading.md)
11. [Framing and safe zones](../aspects/framing-safe-zones.md)
12. [Captions (burned-in)](../aspects/captions-ar-en.md)
13. [B-roll and licensing](../aspects/broll-licensing.md)
14. [Loudness and mastering](../aspects/loudness-mastering.md)
15. [Encoding and delivery](../aspects/encoding-delivery.md)
16. [QA gate](../aspects/qa-gate.md)

## Overrides
| Aspect | Override | Why |
| --- | --- | --- |
| Brand kit | load the overlay brand kit when `CHAOSCUT_BRAND_OVERLAY`, `AUTOMATEST_BRAIN_DIR` or `CHAOSCUT_BRAND_OVERLAY_PATH` points at one; otherwise the neutral kit | brand rules live outside this repo |
