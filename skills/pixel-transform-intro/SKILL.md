---
name: pixel-transform-intro
description: >-
  Use when an retro (or other 8-bit styled) Short opens with, or shifts topic through, the pixel transformation intro of the Control v4 render: a punch-in with shake, a 12-frame stepped 8-bit pixel dissolve that never covers the face, a typed retro title card with a sprite pop, and the same dissolve in reverse into the main plate.
---

# pixel-transform-intro (Level 3 skill; rules in the aspect card)

Rules and numbers: [`cards/aspects/pixel-transform-intro.md`](../../cards/aspects/pixel-transform-intro.md) and house key `pixel_transform`. Owner request pt91u (2026-12-12): the pixel transformation intro from the last v4 render of the retro "Control" video, as a reusable effect.

## Where it came from
The ACTUAL v4 code: the studio prototype `remotion/src/revamp-proto/RerenderV4.tsx` in the retro-studio workspace (components `PixelWipe`, `ColdOpen`, `KWord`, `Punch`; composition `RerenderV4`, index `index.ts`), rendered to `control_v4_revamp.mp4` (1158 frames at 30 fps). A verbatim copy is in `references/v4-RerenderV4.tsx.txt`; provenance, variants and measurements are in [`references/PROVENANCE.md`](references/PROVENANCE.md); frames 36 to 59 of the real render are in `references/v4-cold-open-frames-36-59.jpg`.

## The effect (30 fps, 1080x1920)
| Frames | What happens |
| --- | --- |
| 0 to 51 | A-roll under a spring punch-in (0.06, damping 14, stiffness 180, mass 0.6, origin 50% 22%) with a decaying shake from frame 22; an Arabic hook word pops at frame 6 and a Latin brand word at frame 22 |
| 40 to 51 | 12-frame **pixel dissolve** over the playing plate: 12 x 22 cells (pitch 90 x 87.3, cell 91 x 88.3), each with a threshold from Remotion `random("w{r}-{c}")`, drawn when the threshold is below frame/12; ink colour, with an accent cell wherever (r+c) is a multiple of 7; any cell touching the face box (grown by 12 px) is skipped |
| 52 | hard cut to the **title card**: backdrop at 35 %, scanlines, glitching title, subtitle typed at 1.1 characters per frame with a blinking cursor, Arabic line springing in at 62, **sprite** popping at 56 and cycling its frames every 5 |
| 90 to 101 | **reverse dissolve** (cells vanish) into the main plate, which starts at 96; it keeps the plate's own face box clear (pad 70, origin 540,0) |

All parameters are in `templates/pixel-transform-intro.v4.json`, the single source; `templates/pixel_math.ts` embeds the same constants (a test fails on drift).

## Files
| File | Purpose |
| --- | --- |
| `templates/PixelTransformIntro.tsx` | `PixelWipe`, `PixelTransformIntro` (the cold open), `PixelDissolveIn` (reverse dissolve); props for plate, texts, fonts, colours, sprite frames and the face-box callback |
| `templates/pixel_math.ts` | dependency-free maths: Remotion `random`, cell selection, keep-out |
| `templates/pixel-transform-intro.v4.json` | the v4 parameters |
| `scripts/pixel_transform.py` | reference model (cells, mask, timeline) and the **check** of a rendered dissolve |
| `scripts/pixel_math_eval.mjs` | run the TS twin in plain Node |
| `references/` | verbatim v4 source, provenance, frames |
| `qa.yaml` | QA items |

## Use
```tsx
import { PixelTransformIntro, PixelDissolveIn, COLD_OPEN_FRAMES, COLD_SEQUENCE_FRAMES } from "./PixelTransformIntro";
<Sequence durationInFrames={COLD_SEQUENCE_FRAMES}>
  <PixelTransformIntro plate={<OffthreadVideo muted src={...} />} keepoutAt={(f) => faceBoxAt(f)} title="..." typedLine="..."
    arabicLine="..." hookWord="..." brandWord="..." sprite={{ frames: [...] }} fonts={{ ar: AR_FONT, en: EN_FONT }} /></Sequence>
<Sequence from={COLD_OPEN_FRAMES}>{/* main plate */}</Sequence>
<PixelDissolveIn boxAt={(f) => plateFaceBox(f)} />
```
```bash
python3 skills/pixel-transform-intro/scripts/pixel_transform.py check final.mp4 --start 40 --keepout-json face_boxes.json --keepout-offset 560   # forward dissolve
python3 skills/pixel-transform-intro/scripts/pixel_transform.py check final.mp4 --start 90 --reverse --keepout-json face_boxes.json          # reverse dissolve
```

## Use when / do not use when
- retro Shorts (style pack retro-8bit lists it as the 8-bit mosaic dissolve and pixel wipe). Other brands pass their own ink and accent and the owner's yes; Automatest uses its tech transitions by default.
- Not over the payoff line, not twice in a row, not title-area-only (a pixel wipe is full frame). Note: `short-cold-open` forbids a checkerboard block wipe in a cold open; the v4 intro supersedes it for the retro-8bit pack only, because the dissolve here is stepped, face-safe and 12 frames long. Owner to confirm (open question in the PR).

## Variants found (v4 is the one ported)
`Rerender.tsx` (v3: same wipe, no face keep-out, no title card), `Beats.tsx` `PixelDissolve` (10 frames, cells H/rows), `shared/remotion-template/PixelMosaicOutro.tsx` (14 frames, 12 x 20, one colour, outro reveal), the `SplitPanel` 12 x 10 panel reveal inside `RerenderV4.tsx` (parameters kept in the JSON as `panel_reveal`), and the cross-zoom `short-cold-open` card.
