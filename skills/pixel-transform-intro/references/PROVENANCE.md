# Provenance of the pixel transformation intro

Found 2026-12-12 on the shared box while building skill `pixel-transform-intro` (owner request pt91u).

| Item | Where | Notes |
| --- | --- | --- |
| v4 source (ported) | `retro-studio/remotion/src/revamp-proto/RerenderV4.tsx`, sha256 `f6fbe4e6ccf4338670c2bc1c150f1e39195e0e79de449f7ba80cb058c239623c` | verbatim copy: `v4-RerenderV4.tsx.txt` here |
| v4 composition ids | `retro-studio/remotion/src/revamp-proto/index.ts`: `RerenderV4`, `RerenderV4Clean` (clean = no wipes, captions or panels) | 1158 frames = 96 cold + 1002 plate + 60 outro |
| v4 render | `retro-studio/.chaos-engine-state/logs/revamp/agy_review_bundle/render/control_v4_revamp.mp4` | 1080x1920, 30 fps, 38.6 s |
| face keep-out boxes | `retro-studio/remotion/src/revamp-proto/rr_keepout.json` (1002 boxes, one per plate frame) | input of the dissolve; produced by the matting step |
| v3 variant | same folder, `Rerender.tsx` (sha256 `84b8d7df35a95246452ac248e3b7cd08a08a4ea368d634bbb71cc5c72cd81e7d`) | same wipe grid and order, no keep-out, no title card |
| prototype | same folder, `Beats.tsx` (sha256 `4116d380af1bfc8e6f4c47ca81d4bf2bcdfed4c9b8f5e3b96678a55c7db3d387`), repo `skills/motion-graphics-beats/templates/Beats.tsx` `PixelDissolve` | 10 frames, cell size H/rows |
| outro mosaic | repo `shared/remotion-template/PixelMosaicOutro.tsx` | 14 frames, 12 x 20, order (idx*37)%100, one colour |
| drafts | `retro-studio/skill-drafts/remotion-vertical-short/templates/ColdOpen.tsx` | cross-zoom cold open, no block wipe (different effect) |

## Fidelity evidence (2026-12-12)
- **Against the real render** (`pixel_transform.py check` on `control_v4_revamp.mp4` with the real face boxes): forward dissolve, frames 40 to 51: 1159 predicted cells, all found (recall 1.000), 183 of 183 accent cells accent-coloured, 0 stray cells, 0 cells on the face box. Reverse dissolve, frames 90 to 101: recall 0.999 of 1387 cells, accent 0.995 of 183, 0 cells on the face box.
- **Against Remotion 4.0.548 rendering this repo's TSX** (synthetic plate, frames 40 to 51 at full size): 1134 of 1134 cells found, 8 978 413 painted pixels compared with the model mask, 2 866 differ by more than 2 levels (0.032 %, cell edge anti-aliasing at the fractional 87.3 px pitch).
- **Remotion maths**: `remotion_math.py` and the TS twins match values recorded from the real package (`tests/fixtures/camera_fx/remotion_goldens.json`): 984 random seeds exactly, 10 spring configs times 151 frames to 2e-16.
- What is NOT claimed: the title card typography (fonts, sprite art and backdrop are brand assets passed as props) is ported by value from the source but was not pixel-compared against the real render; the card is checked by the manual QA items.
