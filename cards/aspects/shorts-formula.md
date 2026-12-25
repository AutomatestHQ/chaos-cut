---
name: shorts-formula
description: >-
  Use when producing any vertical Short or TikTok with a presenter, for any brand: the shared formula (B-roll density, top/bottom split layout, mandatory mascot, face keep-out and headroom, cold open, captions, motion graphics) with the brand style set only by the brand kit's style_pack.
owns: [shorts_formula]
owner: Shorts Director (shared; Automatest media card owned by Course Producer)
---
# Aspect card: shorts-formula

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value.

One formula for every Short and TikTok with a presenter (retro, Automatest, unbranded, any future brand). Brands differ only by the brand kit's `style_pack` (look and effects) and its mascot; the formula never forks.

## Inputs
- Brand kit with `style_pack` and `assets.character` (the mascot or its equivalent)
- Presenter plate, beat sheet, real B-roll clips

## Params (house keys)
| Key | What |
| --- | --- |
| `shorts_formula.scope` | who the formula applies to |
| `shorts_formula.broll` | B-roll source, density reference (Control v2), minimum clips, split layout |
| `shorts_formula.mascot` | the mascot or sprite equivalent is mandatory |
| `shorts_formula.style` | how the brand style is chosen |
| `shorts_formula.sprite_motion` | presenter sprite: whose it is, required per brand kit (retro required), modes pop/animated, minimum distinct frames, banned 2-frame alternation |
| `shorts_formula.rapid_catalog` | rapid-catalog (`N`-in-`40s`) archetype: symmetric 2-column progressive index, odd-`N` centering, pre-cue `"Notice the ___"` pill, demo stage clearing the companion alcove, companion allowlist, HB1..HB6 bans |

## Rules
- **B-roll density:** at least Control v2's level (`shorts_formula.broll`), always real clips that obey the `broll-licensing` card. No filler.
- **B-roll layout:** every B-roll beat uses the top/bottom split in `shorts_formula.broll`: presenter on top, clip below, brand divider between. The presenter's full head and hair stay in the top panel with headroom, and no overlay touches the face keep-out: both rules and numbers are in the `framing-safe-zones` card (keys `framing.*`).
- **Mascot:** present in every Short (`shorts_formula.mascot`): never dropped, never over the face keep-out or the captions. The brand kit names it in `assets.character`. Since 2026-12-12 the pixel presenter sprite follows the brand kit instead: see the next rule (`shorts_formula.sprite_motion`).
- **Pixel presenter sprite motion (owner 2026-12-12, `shorts_formula.sprite_motion`):** the sprite shows the video's own presenter (retro: pixel companion; Automatest and other projects: that video's presenter, who may be the owner or someone else). Whether it is required is the brand kit's `assets.character.required`; without that key it is required only for the style packs in `shorts_formula.sprite_motion.required_style_packs` (retro: required), otherwise an optional add-on. It has exactly two allowed modes: `pop` (animated entrance, ONE still pose, a subtle bob allowed, pop out) or `animated` (real movement with at least `animated.min_unique_frames` distinct drawings per cycle, cycle rate `cycle_fps_default` and at most `cycle_fps_max`). Alternating between 2 frames (A-B-A-B) while on screen is banned: `banned_two_frame_alternation.why`. It stays inside the safe zones, clear of the face keep-out and captions. Gate: `sprite_motion_check.py` in `qa_gate.sh`.
- **Style layer:** read `style_pack` from the brand kit and apply that pack from `style_packs` as the `motion-graphics-beats` card describes. Never copy pack rules into a media card.
- **Cold open, captions, retention, safe zones:** follow `retention-editing`, `captions-ar-en` and `framing-safe-zones`.

## Commands
```bash
python3 shared/scripts/house_standards.py get shorts_formula
python3 shared/scripts/house_standards.py get style_packs
```

## Do not use when
- Long-form story videos (no vertical formula), or a video with no presenter.

## QA checks
- [ ] B-roll count and density at least the house reference, all real clips, all in the top/bottom split with the brand divider
- [ ] the mascot appears in the Short (a missing mascot fails delivery)
- [ ] `sprite_motion_check.py PLAN.json` passes: sprite present where the brand kit requires it, every appearance pop or animated, no 2-frame alternation
- [ ] face keep-out overlap is 0 and split headroom is above 0 on every frame (gate: `qa-gate` card)
- [ ] the brand kit's `style_pack` exists in `style_packs` and no other brand's effects are used

## Level 3 detail (scripts, templates, field lessons)
- `skills/shorts-producer`, `skills/brand-overlay-loader/SKILL.md`, `skills/brand-overlay-loader/SKILL.md` (brand flavours, history)
- `skills/brand-kit-manifest`
- Bilingual RTL+LTR `N`-pill progress stepper (`01..N`, max 9 pills, `x in [64, 936]` aligned to `safe_zones_1080x1920.right`, `y in [220, 1500]`, Unicode isolate marks for RTL Arabic badge beside LTR token): `shared/scripts/collage_explainer_engine.py` `compute_bilingual_stepper_hud` (keys `shorts_formula.rapid_catalog.n_pill_stepper`).
- [ ] bilingual `N`-pill stepper stays strictly inside safe zone (`x <= 936`, `y in [220, 1500]`) with isolated RTL/LTR tokens
