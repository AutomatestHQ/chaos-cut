---
name: ambient-background-package
description: Use when an retro, Automatest or school and course project video needs an alive background instead of a static still ("animate this still", "birds, fire flicker, smoke, parallax"); it holds the spec of the layered ambient background package (plates, sprites, loops, manifest, provenance, AI briefs), a validator, the looped motion timeline, the 60 fps fframes render path that never draws text, and the render QA (no static seconds, loop seam, photosensitivity).
---
# Ambient background package (spec, validate, timeline, render, QA)

Applies to Grok Bot, Claude Code, Cursor, agy, Grok CLI or a human. Everything needed is in this repository. Start with `references/SPEC.md` (self-contained).

## Rules in one breath
- **Scope (owner 2026-12-12, retro added by owner request pt87u; house key ambient.scope):** retro (the retro gaming channel), Automatest and school or course projects. In retro the matted presenter (pixel companion) is placed on a background that must be alive, like the WW2 background. Anime characters stay excluded from retro (`skills/anime-character-package`).
- **Real motion only (all brands):** real animated frames at 60 fps from discrete animated elements (sprite frames or procedural generators of drawn states) composited in layers. Banned: mesh or displacement warping of a still, liquify or ripple filters, AI frame interpolation or morphing of stills, Ken Burns zoom or stretch used as animation, depth-map 2.5D warps, upscaled or low-quality frames. Camera drift and parallax only translate whole layers (whole pixels for retro). House key ambient.motion_source.
- **retro style profile:** `style_profile: retro-pixel`, 8-bit pixel art from the retro brand palette or the featured game's palette, integer-pixel movement, limited palette, hard edges, stepped animation where declared (house key ambient.retro_pixel).
- **Presenter composite:** salient motion stays out of the dilated presenter silhouette, the face zone and the headroom band above the eye line (house key ambient.presenter).
- **Subtle:** the background stays in the background; motion energy, speed, size, count and contrast of moving elements are capped (house key ambient.subtle).
- **Optional light depth-of-field blur** of the background layers while a presenter, character, text card or B-roll overlay is in front: declared per foreground interval in `dof_blur`, eased ramps, radius under the cap (house key ambient.dof_blur). It is not a warp; undeclared blur fails the edge-smear check.
- **Open decisions:** see `references/OPEN_DECISIONS.md` (team first, then the owner's blind A/B).
- Alive, subtle, natural: parallax and camera drift, birds on random paths, fire flicker from random noise, smoke, foliage sway, dust, clouds, water. Never metronomic. Nothing competes with the character or the captions; salient motion stays out of the safe strips and the reserved zones.
- fframes (CPU, 1.4.4) renders the background at 60 fps and NEVER renders text. Captions and text cards stay on Remotion or cairo and are composited on top (house key ambient.renderer).
- Art: AI image tools generate plates and sprites and the owner approves them (primary); a human artist is secondary. Every asset has a provenance record. An agent never sets `approved_by_owner` or `status: approved`.
- QA: no static seconds, loop seam, flicker within the WCAG 2.3.1 limits (stricter house limit), true 60 fps real frames, warp detector, edge smear and source resolution, subtle-motion ceiling. The discrete QA items are in `qa.yaml`. Present results "for your approval", never final. Never publish.

## Use when
- A video for retro, Automatest or a school or course project has a still background, or a presenter placed on a background, and the owner wants it moving.
## Don't use when
- Anime characters (`skills/anime-character-package`). Plain looped video B-roll (`skills/video-qa-gate/scripts/loop_seam_check.py`).

## Flow
1. **Find or make the package** (SPEC sections 3, 10, 11): plates (sky, far, mid, near), sprites, `ambient.json`. `scripts/make_placeholder_ambient.py` makes a shape-only package to smoke-test the flow; it is never a deliverable.
2. **Validate:** `python3 skills/ambient-background-package/scripts/validate_ambient_package.py <package> --qa --for-brand <retro|automatest|school>` (add `--strict` before sending to the owner).
3. **Timeline:** `scripts/build_ambient_timeline.py <package> timeline.json` (one loop, gated).
4. **Render:** `scripts/render_fframes_ambient.sh <package> timeline.json out.mp4 --seconds N` (toolchain and rebuild: `skills/anime-character-package/references/FFRAMES-BUILD.md`). Stills and strips: `scripts/preview_ambient_frames.py`.
5. **Gate the render:** `scripts/check_ambient_render.py out.mp4 --package <package>`.
6. **Composite** the character and the captions on top with the existing Remotion or cairo path, then run `skills/video-qa-gate`. Say "for your approval".

## Files
- `references/SPEC.md`, `schemas/ambient-manifest.schema.json`, `templates/ambient.manifest.example.json`.
- `scripts/`: `validate_ambient_package.py`, `ambient_motion.py` (generators and timeline gate), `ambient_qa.py` (energy, zones, seam, flashes), `ambient_rules.py` (scope, real-motion declarations, pixel profile, presenter zones, blur, subtle caps, resolution), `ambient_motion_qa.py` (60 fps real frames, warp detector, edge smear, subtle ceiling), `build_ambient_timeline.py`, `check_ambient_render.py`, `codegen_fframes_ambient.py`, `render_fframes_ambient.sh`, `preview_ambient_frames.py`, `make_placeholder_ambient.py`. `fframes-template/` is the crate skeleton.
- `qa.yaml` (QA items for the dynamic checklist), `references/OPEN_DECISIONS.md`.
- Tests: `python3 -m unittest tests.test_ambient_background_package tests.test_ambient_real_motion_and_scope`.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json) (keys under ambient).
