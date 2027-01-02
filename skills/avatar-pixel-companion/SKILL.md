---
name: avatar-pixel-companion
description: Use when a Short needs a 16-bit pixel-art mini-character acting beside the speaker in one-shot sprite states.
---
# Avatar family (c): pixel companion (pixel companion / pixel companion)

## Use when
- A 9:16 Short wants a small companion character that reacts (idle scan, explain, probe, easter eggs, signature point) in a 220x220 dock.
- Automatest Shorts (`pixel companion`) or retro Shorts (`pixel companion`, owned by the retro skills).

## Don't use when
- 16:9 `automatest-training` lectures: the controller refuses sprites there by design.
- The character must speak with mouth shapes: use family (b) anime rig, or (a) only if the owner chose it.

## Inputs
- A raw presenter frame for outfit, glasses and beard silhouette; the mode (`automatest-shorts` or `retro-shorts`).

## Outputs
- A sprite spec JSON (states, frame counts, palette, keying predicate, dock size) and, once drawn, chroma-keyed sprite frames placed by the Remotion composition.

## Steps
1. `python3 shared/scripts/video_producer_ctl.py compile-sprite-spec --mode automatest-shorts --outfit "..." --glasses "..." --beard "..."` and keep its JSON.
2. Draw or generate 8 to 12 frames per state on pure `#FF00FF`, 420x420 canvas, matching the presenter's silhouette (pixel companion: titanium + Automatest Blue `#0060A8`, `#FFB547` visor).
3. Key with connected-component exterior flood-fill (closing interior holes against background bleed) plus glow unmixing, boundary magenta despill (no `#FF00FF` fringe pixels), single opaque foreground component (zero severed islands), consistent foot baseline (`<= 2 px` drift), and optional 16-bit palette quantization (`ambient.retro_pixel.palette_max_colors`). Verify consecutive animation frames with `skills/video-qa-gate/scripts/sprite_motion_check.py --public-dir ...` (`IoU >= 0.75`, `RGB diff <= 35%`, `centroid jump <= 12 px`, `bbox delta <= 20 px`).
4. Play each state once at 6 fps, then settle into 0.5 Hz 2 px breathing, a blink every 3.2 s and a visor or glasses glint. Never 2-frame ping-pong loops.
5. Place in the 220x220 dock (`shared/remotion/AutomatestShortComposition.tsx`), clear of the face zone and captions.
6. One-shot hit reactions use `scripts/pixelfx_act.py`: seeded `draw(t, seed)`, separate color and light buffers, 12 fps pose holds, and an `.act` timing record.

## Detail references
`skills/brand-overlay-loader/SKILL.md` (pixel companion), `skills/shorts-producer/SKILL.md`, `skills/brand-overlay-loader/SKILL.md` (pixel companion, Coach), `shared/remotion-template/AnimatedPixelCharacter.tsx`.

## The three avatar families
| Family | Skill | Use for |
| :--- | :--- | :--- |
| (a) Realistic digital twin | `skills/avatar-realistic-digital-twin` | photoreal footage or a real photo that must talk |
| (b) Anime avatar | `skills/anime-portrait-talking-rig` | an illustrated portrait of the presenter that talks (approved v4) |
| (c) Pixel companion | `skills/avatar-pixel-companion` | a 16-bit sprite mini-presenter (pixel companion, pixel companion) that acts, not lip-syncs |

## Automatest stylized character roster and animation rules

Owner decision 2027-01-02 (Confirmed-by: Mohab (2027-01-02)). These rules apply to all new productions and supersede any earlier roster or idle-motion guidance that conflicts with them.

- **Retired:** cartoon Mohab (`cartoon-mohab`, `cartoon-mohab-v1` and all later versions) is **RETIRED** as of 2027-01-02 by owner decision. **DO NOT USE.** Do not select, render, regenerate or upload it for new content. Any remaining upstream copies are retained only as historical records and must not be reactivated.
- **Allowed stylized characters:** only pixel Mohab (`pixel-mohab-hd`, including `pixel-mohab-hd-v1`), chibi Mohab (`pixel-mohab-chibi`, including `pixel-mohab-chibi-v1`) and anime Mohab (`anime-mohab`, including `anime-mohab-v4final2`). The Voice P voice clone remains allowed for narration.
- **3D model:** the 3D Mohab model remains banned from content until it is good enough and the owner approves it. Studying and improving it is still allowed.
- **Already-published videos:** previously published videos that feature any likeness character may still be shared and reposted. The retirement applies to new productions.
- **Frame integrity:** every movement between poses must use genuinely drawn intermediate frames. Cross-fades, blends, morphs and hard cuts do not replace drawn in-betweens. In every keyframe and every intermediate frame, the whole body must remain complete and in proportion: no arm, hand or other body part may be cut off, disappear or deform. Inspect every intermediate frame before delivery and redraw any frame that fails.
- **Calm idle motion:** idle animation is limited to a slight, smooth neck sway, natural blinking, gentle breathing and a small back adjustment. Keep eyebrows and other facial features steady while idle. Nothing may move erratically, jump or jitter.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).

## Pixel presenter sprite: required or optional, and how it may move (owner the owner, 2026-12-12)

Numbers live in `shared/house-standards.json`, key `shorts_formula.sprite_motion` (owner card `cards/aspects/shorts-formula.md`).

- **Whose sprite:** the pixel-art sprite of **this video's own presenter**. In retro that is **pixel companion**. In Automatest and other projects it is that video's presenter, who may be the owner or someone else, not the presenter. The brand kit names it in `assets.character` (`name`, `presenter`, `dir`, `states`, optional `cycles`).
- **Required or optional:** the brand kit decides with `assets.character.required`. **retro: required**, pixel companion must appear in every retro video, and the QA gate fails a plan without it. **Automatest and other projects: optional add-on**, decided per video. A kit without the key is required only for the style packs in `shorts_formula.sprite_motion.required_style_packs`.
- **Exactly two allowed modes** (every brand), set per shot with `pixelMotion.mode`:
  - `pop` (static pop): an animated entrance (scale with overshoot, or a stepped pixel-step reveal, optional SFX), then **one** still pose (a subtle whole-sprite bob is OK while the pose stays the same), then a pop out.
  - `animated`: real movement (walk, run, jump, wave, talk) with at least `shorts_formula.sprite_motion.animated.min_unique_frames` distinct drawings per cycle and sensible holds at the pixel-art cycle rate (`cycle_fps_default`, at most `cycle_fps_max`).
- **Banned:** the sprite alternating between 2 frames (A-B-A-B) while on screen, for example pop up, loop the two frames, pop out. The owner rejected it because it looks bad. A shot without `pixelMotion` is `pop`.
- **Anti-glitch rule (Sonic v1 -> v2 lesson, owner 2026-12-13):** Never wire unrelated prop/action states (e.g. arms-down idle vs waving hand vs holding a large prop board) into a 6 fps `animated` loop, as that reads as violent glitching. Prefer `mode: "pop"` holding **one** clean, beat-matched pose per appearance (as in Mario v4), or if animating, use only close subtle variations (e.g. calm idle / blink) without abrupt silhouette or held-prop swaps.
- **Placement:** inside the safe zones (house `safe_zones_1080x1920`), clear of the tracked face keep-out and the captions.
- **Enforced by:** `PixelCharacter.tsx` / `SpriteTrack` (throws on a bad mode or cycle), `export_overlays.ts` (writes `plan.sprite`), and `skills/video-qa-gate/scripts/sprite_motion_check.py` in `qa_gate.sh` (plan check plus the rendered sprite pixels).
