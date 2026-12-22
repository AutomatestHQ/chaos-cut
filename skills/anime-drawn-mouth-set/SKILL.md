---
name: anime-drawn-mouth-set
description: Use when an illustrated portrait needs a drawn mouth that matches its line art for every Rhubarb shape (A-H, X), including a distinct F/V lip tuck, an O lip ring and whole-layer swap timing (no jaw warp on deliverables).
---
# Anime drawn mouth set and kuchipaku timing standard (#66, #59)

Reusable standard for drawing and timing mouths on any drawn or anime avatar in this repository (realistic-anime, anime, or pixel-art mini the owner). Deliverables use **whole drawn mouth layers swapped on timing with rigid head motion only** (no jaw warp, no neural lip-sync). The legacy v4 parametric jaw-warp rig (`skills/anime-portrait-talking-rig/scripts/render.py`) stays preview-only unless the owner explicitly exempts a clip.

First adopter: [<brand-overlay>/characters/<anime-presenter>](../../<brand-overlay>/characters/<anime-presenter>) (locked 2026-12-14).

## Inputs
- Approved clean head-plate RGBA PNG from `skills/anime-portrait-layer-split`.
- `mouth-spec/v1` JSON (`schemas/mouth-spec-v1.schema.json`) naming canvas size, mouth anchor, lip half-width, mouth box and facial-hair offsets.
- Rhubarb viseme cues (`skills/anime-viseme-timing`) and `mouth-timing/v1` config (`schemas/mouth-timing-v1.schema.json`).

## Outputs
- 10 whole-layer swap RGBA PNGs (`mouth_X.png`, `mouth_X_smile.png`, `mouth_A.png` .. `mouth_H.png`) at exact canvas size and registration.
- Per-frame mouth timeline (`scripts/mouth_timing.py`), old-vs-new contact sheet and no-warp identity report (`scripts/mouth_qa.py`).

## Steps
1. Validate or author the avatar's `mouth-spec/v1` JSON from the approved head plate.
2. Run `python3 skills/anime-drawn-mouth-set/scripts/generate_mouth_set.py --plate head_plate.png --spec mouth_spec.json --out mouths/` (CPU only, 4x supersampled).
3. Map Rhubarb cues with `python3 skills/anime-drawn-mouth-set/scripts/mouth_timing.py --cues rhubarb.json --out frames.json` and confirm 0 holds under minimum and 0 protected cues dropped.
4. Build the old-vs-new contact sheet and run the per-frame no-warp identity gate (`scripts/mouth_qa.py`), then run a blind two-option A/B with the owner before adopting.

## Drawing standard (technique only, no copied art)
1. **3-mouth kuchipaku core vs full Rhubarb A-H/X set:** TV anime lip flaps use 3 shapes (closed / half / open) and timing carries the read; add vowel shapes (F, G, H, E) for close-ups and stressed vowels. Sources: [CGWORLD](https://cgworld.jp/terms/%E5%8F%A3%E3%83%91%E3%82%AF.html), [fantasist G-03](https://fantasist.org/anime-techniques/g-03/), [Sakuga Wiki: Serifu](https://sakuga.fandom.com/wiki/Serifu), [WEB Anime Style (Tsujita)](http://www.style.fm/as/05_column/tsujita/tsujita46.shtml).
2. **Only the lower jaw moves:** the upper edge of every open mouth stays pinned on the closed lip line while the lower edge and chin drop. Source: [egaco](https://en.egaco.com/guide/20090/).
3. **Closed mouth line:** one tapered ink line with a subtle centre break, heavier at the corners, and no drawn full lips. Sources: [CLIP STUDIO TIPS (LizStaley)](https://tips.clip-studio.com/ja-jp/articles/6752), [iPentec](https://www.ipentec.com/document/manga-illust-tips/design-2d-draw-mouth).
4. **Line hierarchy:** strong tapered upper edge, thin or broken lower edge, and a lower lip suggested only by a short colour-traced hint with soft cel shadow. Sources: [GVAAT](https://gvaat.com/blog/how-to-draw-anime-lips-and-mouths-with-expressions-step-by-step/), [DailyDrops Color Trace](https://daily-drops.com/articles/anime-color-trace).
5. **Teeth and tongue:** one clean off-white upper teeth band (no individual tooth dividers), a low tongue hill inside a two-tone interior, and raised tongue tip for L (H). Sources: [CLIP STUDIO TIPS (Cheishiru)](https://tips.clip-studio.com/ja-jp/articles/5934), [Rhubarb README](https://github.com/DanielSWolf/rhubarb-lip-sync/blob/master/README.adoc).
6. **Facial-hair occlusion:** the moustache sits in front of the mouth (knock out mouth pixels above the moustache edge), and the goatee or soul patch starts below the lower lip and drops as the jaw. Source: [AnimeOutline](https://www.animeoutline.com/how-to-draw-anime-facial-hair-beards-mustaches/).
7. **Size order, smiles and asymmetry:** keep strict opening order (D biggest, B smaller than C); draw D for loud/stressed vowels; give `X_smile` a subtle corner asymmetry so rest frames feel alive. Source: [Drawn Films](https://drawnfilms.com/blog/lip-sync-animation/).
8. **Animate mouths on 2s (~83 ms = 5 frames at 60 fps):** swapping mouths every 60 fps frame reads as jitter, while head, brow and blink motion stay smooth at 60 fps. Sources: [Brian Lemay](https://brianlemay.com/Pages/animationschool/animation/lipsyncbook/timing.html), [P.A.WORKS](https://www.pa-works.jp/blog/20051022-22/).
9. **Lead sound by 1-2 frames (at 24 fps, ~50 ms) and never trail:** protect M/B/P closures (A), F/V lip tucks (G), and OO/W puckers (F) so they are never dropped and steal frames from neighbours to meet the minimum hold. Sources: [Sune Watts](https://sunewatts.dk/lipsync/lipsync/article_01.php), [Escape Studios](https://escapestudiosanimation.blogspot.com/2025/02/why-animators-hold-ms-bs-ps-for-two.html).
10. **In-betweens:** insert C as the tween from closed shapes into D, and E as the tween from open shapes into F, when the target hold is long enough. Sources: [Rhubarb README](https://github.com/DanielSWolf/rhubarb-lip-sync/blob/master/README.adoc), [Live2D standard parameters](https://docs.live2d.com/en/cubism-editor-manual/standard-parameter-list/), [Sally Slade](https://sallyslade.medium.com/an-approach-to-live2d-viseme-rigging-a791301bf603).

## Viseme table (Preston Blair -> Rhubarb -> kuchipaku)
| Preston Blair | Phonemes | Rhubarb | Kuchipaku 3-mouth | Notes |
| --- | --- | --- | --- | --- |
| Rest | silence | `X` / `X_smile` | closed | tapered lip line with centre break |
| M / B / P | bilabials | `A` | closed | protected, never dropped |
| E / K / S / T | clenched / tight | `B` | half | smaller than C, upper teeth band |
| E / Eh / Ae | mid open | `C` | half | tween into D |
| A / I (loud) | wide open | `D` | open | biggest shape, soul patch drops |
| O | rounded mid | `E` | half/open | tween into F |
| U / OO / W | pucker | `F` | half | protected, subtle pucker creases |
| F / V | labiodental | `G` | half | protected, upper teeth on tucked lower lip |
| L | lateral | `H` | half/open | raised tongue tip behind teeth |

## Schemas, scripts and QA
- **Timing schema (`mouth-timing/v1`):** `schemas/mouth-timing-v1.schema.json`; mapper and stats checker `scripts/mouth_timing.py` (verifies 0 holds under minimum and 0 protected cues dropped).
- **Mouth spec schema (`mouth-spec/v1`):** `schemas/mouth-spec-v1.schema.json`; CPU-only procedural generator `scripts/generate_mouth_set.py` (samples palette/ink from the approved head plate PNG and writes all 10 shapes at exact canvas and registration).
- **QA:** `scripts/mouth_qa.py` builds the old-vs-new contact sheet and full-face composites and runs the per-frame no-warp identity gate (passes rigid composites, fails warped/stretched mouths). Always run a blind two-option A/B with the owner before adopting a new mouth set.

## Related
Timing: `skills/anime-viseme-timing`. Motion and expressions: `skills/anime-motion-expression-timeline`. Whole rig (preview-only): `skills/anime-portrait-talking-rig`. Layered package contract: `skills/anime-character-package`.

## Locked character archive
The approved anime presenter package (v4final2, locked 2026-12-14; transparent masters) with its rebuild-and-verify scripts, gates, MANIFEST and PROVENANCE is in [<brand-overlay>/characters/<anime-presenter>](../../<brand-overlay>/characters/<anime-presenter>). Binaries: download this zip [anime-presenter-avatar-v4final2-2026-12-14-1820.zip](https://drive.google.com/file/d/1aHXNZTIHwHVh8cEnTLR5ndHYaoSBHl4G/view) (private Drive, owner account only), verify the sha256 `e61ae6e9f565a86c7ad54081ff75ff085b075f4d35f3fa095f4f7c0528148aaf`, unzip, run rebuild.sh (see that README).

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
