---
name: anime-portrait-layer-split
description: Use when one still portrait must be split once into rig layers (figure alpha, clean background plate, clean-lip plate, eyes, brows, glasses, hair) so a 2D puppet can move it without halos.
---
# Anime portrait layer split (prep, once per portrait)

## Inputs
- `portrait.json`: every coordinate in ORIGINAL-image pixels (lip line, mouth corners, eye and brow boxes, glasses box, head centre and radii, chin pivot, shirt line, cheeks). Template: `skills/anime-portrait-talking-rig/templates/portrait.example.json`.
- The original portrait.

## Outputs
- `assets/` with figure alpha, background plate, clean-lip plate, eye masks, per-column lid geometry and `geom.json`.

## Steps
1. Measure the portrait once with grid crops: `python3 skills/anime-portrait-talking-rig/scripts/measure_grid.py art.jpg x0 y0 x1 y1 scale step out.png` (for example `560 360 730 420 8 10 mouth_grid.png`); write the numbers into `portrait.json`. Scripts hold no coordinates.
2. `python3 skills/anime-portrait-talking-rig/scripts/prep.py portrait.json art.jpg assets/`.
   - Figure alpha from a background colour model.
   - Background plate filled by multi-scale normalised convolution (no halo when the head moves).
   - Clean-lip plate: the drawn lip line inpainted from nearby skin, beard pixels kept.
3. Check the layers at 2x: no leftover lip-line tick at the corners, no stretched lip-tone patch on wide vowels (widen the erase band), no hair-edge halo.
4. Colour thresholds assume warm skin on a light background; tune them for other art.

## Layered no-warp lessons (#59, locked in anime-presenter-v4)
- **Never build a static body layer by eroding the moving head mask:** eroding leaves a 10-15 px ghost rim of ears/hair behind the tilting head. Remove a generously dilated head silhouette above the jaw line, keep collar pixels below the jaw, and fill under the beard with a shaded neck colour (`check_ghost.py` asserts 0 ghost pixels at timeline extremes and +/-3 deg / 8 px stress poses).
- **Edge-preserving matte and beige-in-hair cleanup:** do not inpaint over the outer ink or choke alpha aggressively (erases hair strands and T-shirt outlines). Unmix background-coloured gaps inside hair curls to transparency, re-mix beard/moustache gaps over local skin colour (guarding eye whites, glasses glints and neutral shirt), and edge-extend foreground RGB under alpha 0 (`finalize_layers.py`) so resamplers never pull old background colour in. Gate on `check_edges.py` (Canny >= 0.99, ink >= 0.99, halo <= 0.5%, whole-layer beige-in-hair <= 0.05%) and `check_transparency.py` over black, white, green (`#00FF00`), magenta and brand backgrounds.
- **Moustache-safe lip-line erase:** erase only lip-line pixels with visible skin above them (never the moustache bottom edge), dilate 1 px and Navier-Stokes inpaint radius 3, then regenerate mouths against the fixed plate because jaw/chin-tuft patches cut from the plate (`integrate_mouths.sh`).
- **No-warp rigid gate:** verify every rendered frame's head transform is rigid (`R^T R = I`, `det = 1`) and matches the exact logged mouth drawing (`check_nowarp.py`, proven by failing stretch, sine-warp and wrong-id negative tests).

## Related
Whole rig: `skills/anime-portrait-talking-rig`. Next steps: `skills/anime-viseme-timing`, `skills/anime-drawn-mouth-set`.

## Locked character archive
The approved anime presenter package (v4final2, locked 2026-12-14; transparent masters) with its rebuild-and-verify scripts, gates, MANIFEST and PROVENANCE is in [<brand-overlay>/characters/<anime-presenter>](../../<brand-overlay>/characters/<anime-presenter>). Binaries: download this zip [anime-presenter-avatar-v4final2-2026-12-14-1820.zip](https://drive.google.com/file/d/1aHXNZTIHwHVh8cEnTLR5ndHYaoSBHl4G/view) (private Drive, owner account only), verify the sha256 `e61ae6e9f565a86c7ad54081ff75ff085b075f4d35f3fa095f4f7c0528148aaf`, unzip, run rebuild.sh (see that README).

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
