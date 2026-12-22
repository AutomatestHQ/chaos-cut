---
name: lighting-capture
description: >-
  Use when a presenter is about to shoot on a phone or webcam, or footage arrives noisy, flat-lit or with mixed colour temperature: send the capture brief; relight in post only as low-frequency gain.
owns: [ingest, post_light]
owner: Shorts Director
---
# Aspect card: lighting-capture

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value.

## Inputs
- Presenter's room, light and phone
- Language of the presenter (translate the brief)

## Params (house keys)
| Key | What |
| --- | --- |
| `post_light.lock`, `post_light.pipeline`, `post_light.pinned` | the pinned low-frequency light gain, arm A0 (owner blind two-way A/B) |
| `post_light.qa` | low-frequency light gain QA: no-darkening gate and motion-immune face-jitter limits |

## Rules
- **Light:** one soft key (LED panel with diffusion, softbox or window) 45 deg off-axis, slightly above eye level; glasses: raise and angle the key more. Lower bounce fill on the shadow side (white foam-board / reflector, keeping shadow side within ~1 stop of key so deep shadow chroma mottle never builds up). Overhead ceiling light off. Ring light only as low fill. Warm practical lamp behind for depth.
- **Place:** tripod or static mount (`<= 6 px` frame-to-frame head bob), `>= 10%` headroom above the hair so `framing.headroom` and `split_headroom` never clip, at least 1.5 m from the wall; eyes on the upper-third line.
- **Phone:** 30 fps locked, shutter 1/60 s, ISO 400 or less, exposure and focus locked on the face, HDR video off, capture at `>= 30 Mbps` (or 10-bit camera original when supported) to avoid macroblocking on skin and walls.
- **Sound:** soft room, mic 20-30 cm from the mouth, 10 s of room silence first.
- **No relight app:** EffectCraft and the other ArtCraft Crafting Apps are removed (owner decision 2026-12-11). Relight is low-frequency gain with ffmpeg (`eq`, `curves`) as described here; no rim light. No coloured rim (see `matting-cutout`).
- **Post relight:** low-frequency gain only, at most 6 %; no fake Fresnel rim on a noisy plate. Sources [19][20][21] in the findings.
- **Light-gain lock (2026-12-12):** the A0 low-frequency light gain is pinned (`post_light.lock`): the current low-frequency gain with the BT.709 colour-matrix fix, no added flood light and no added shadows. The owner picked it in a blind two-way A/B over the flood arm; directional key, fill and rim rigs were rejected because they added shadows on the face. Replace the pin only after another blind two-way A/B (`post_light.replace_rule`). Evidence: retro-studio research folder `pro-relight-2026-12-12`.

## Commands
```bash
# no command: copy the brief below into a message for the presenter (the owner sends it)
```

## Do not use when
- Footage is already shot: denoise, colour-correction, matting-cutout cards.
- Screen recordings or game capture.

## QA checks
- [ ] Brief sent before the shoot
- [ ] first frames show key light off-axis, overhead light off, no ring reflections in glasses
- [ ] low-frequency light gain no-darkening gate: no face area darker than before the gain (`post_light.qa.face_min_ratio`, `post_light.qa.lightmap_min`)
- [ ] low-frequency light gain: motion-immune face jitter no worse than before the gain (`post_light.qa.face_jitter_metric`, `post_light.qa.face_jitter_delta_max_pt`)

## Level 3 detail (scripts, templates, field lessons)
- `skills/capture-brief-presenter` (stub)
- `skills/presenter-plate-cleanup` (post relight history)

## Source ingest (house key ingest)
- Check every raw take on arrival, before transcription, speech trimming or matting: `skills/source-ingest/scripts/ingest_probe.py`. Thresholds are the `ingest.*` keys. They are provisional (ingest.provisional, 2026-12-12) until two real takes and the owner confirm them. Also scan the whole take for headroom, eye line, and head bob, and write the shoot note before any restore. Framing thresholds stay unchanged.
- Ask for the original camera file, not a messenger copy: `skills/source-ingest/references/capture-guide-originals.md`.
- Default source is a Drive job folder: `skills/source-ingest/references/drive-folder-source.md`.
