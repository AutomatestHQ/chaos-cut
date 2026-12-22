---
name: end-card-stinger
description: >-
  Use when a vertical Short needs its end card or outro plate (brand stinger, contrast plate, credit line), placed after the voice and video end.
---

# End card / outro plate

> **Rules and numbers live in the aspect card** [`cards/aspects/retention-editing.md`](../../cards/aspects/retention-editing.md) (REVAMP card restructure, 2026-12-11). This page keeps the scripts, templates and field lessons for that aspect; where it differs from the card, the card and `shared/house-standards.json` win.

## Use when
- You build or fix the end card, its keyed stinger or its contrast plate.
- The outro overlaps the voice or captions.

## Do not use when
- You choose the freeze frame before the end card: use `short-ending-freeze`.
- You set up or render the project: use `remotion-vertical-short`.

## Files
Template (copy, do not edit in place): `templates/EndCard.tsx`; script `scripts/key_stinger.sh` (both in this folder).

- **Placement:** the end card starts only **after** the last voice/video frame (extra about 1.8 s, own SFX, BGM fades out, **no captions, no presenter audio**). Never put the full brand intro at 0:00.

1. Fetch the brand's own short stinger (1.0-1.5 s) and crop to 9:16 30 fps: `ffmpeg -ss <t> -t 1.4 -i intro.mp4 -vf "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30" -c:v libx264 -pix_fmt yuv420p stinger_9x16.mp4`.
2. The stinger's flat grey plate fought the backdrop and made the brand name hard to read. **Key it out**: `bash $VP/skills/end-card-stinger/scripts/key_stinger.sh stinger_9x16.mp4 stinger_keyed_9x16.mp4 80` (levels-stretch to black; sample the plate first to pick LO) and lay it on the backdrop with `mixBlendMode: "screen"`.
3. Render the end card over `AnimatedStudioBg` (**never a frozen static backdrop still**, enforced by `no_static_plate` in `qa_gate.sh` via `qa_thresholds.background_motion_min_mean_abs_diff`) using a **frameless kinetic lockup** behind a soft radial contrast vignette instead of a rigid dark bordered card box. Keep symmetric centering (`left: 144, width: 792`).
4. Credit line below (kit `creatorCredit`), springs in at frame 8. Default is the `KIT.brand.*` lockup (`retro` + `the retro gaming channel`) and `creatorCredit` (`- the presenter -`) only, with no hardcoded Arabic or English taglines (never render an Arabic "Game Story" subtitle on any End Card). An explicit `ctaQuestion` (passed via storyboard `cta_question` or `KIT.brand.ctaQuestion`) is permitted ONLY when the end-card duration satisfies the word/CPS dynamic hold check in `skills/video-qa-gate/scripts/end_card_check.py` (using `qa_thresholds.end_card_min_s`, `explainer.words_per_s`, `publish_gate.sidecar.max_chars_per_s`, and `delivery.short_max_s`). No captions. Stinger audio muted; use the end-card chord SFX.

## QA checklist
- [ ] End card after the last speech frame, no captions on it, brand name readable on a soft vignette over an animated backdrop (`no_static_plate` passes).

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).

## Spoken brand stingers & baked template subcaptions (2026-12-21)
- **Erase baked template subcaptions:** before compositing an official brand clip that carries a leftover template subcaption (such as `"NEW ROUND"` beneath the brand wordmark), clean the subcaption band with `scripts/conform_spoken_stinger.py` and verify residual luma contrast is `<= 3.0 / 255` across the entire stinger span.
- **Vocal-pocket BGM hold over spoken brand name:** when the brand stinger speaks the brand name (e.g. `"Automatest"`), keep background music ducked at `bgm.under_voice_lufs` across the spoken brand window before swelling or fading on the instrumental tail.
