---
name: pixel-transform-intro
description: >-
  Use when an 8-bit styled Short (retro) opens with, or shifts topic through, the Control v4 pixel transformation intro: stepped pixel dissolve that never covers the face, typed retro title card with a sprite pop, reverse dissolve into the plate.
owns: [pixel_transform]
owner: Shorts Director
---
# Aspect card: pixel-transform-intro

The ONLY place this aspect's rules live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get pixel_transform`); the v4 effect parameters themselves are data in `skills/pixel-transform-intro/templates/pixel-transform-intro.v4.json`. Workflow and files: [`skills/pixel-transform-intro`](../../skills/pixel-transform-intro/SKILL.md).

## Inputs
- The A-roll plate and its tracked face boxes per frame (frame pixels).
- Texts (title, typed line, Arabic line, hook and brand words), brand fonts, ink and accent colours, sprite frames (required for retro).
- For the check: the render, the dissolve start frame and the face boxes.

## Params (house keys)
| Key | What |
| --- | --- |
| `pixel_transform.dissolve_len_frames` | allowed dissolve length range (the repo's own variants span it) |
| `pixel_transform.grid` | the cell grid |
| `pixel_transform.inset_px`, `palette_tol`, `cell_std_max` | how a drawn cell is recognised in a render |
| `pixel_transform.cell_recall_min`, `accent_match_min`, `stray_cells_max` | fidelity limits against the model |
| `pixel_transform.face_tol`, `face_std_max` | tight colour match for the face-clear check |
| `framing.face_keepout` | the face keep-out rule this effect obeys (owned by the framing card) |
| `safe_zones_1080x1920`, `cold_open` | keep-out strips for the title card, minimum cold-open length (owned elsewhere) |

## Rules
- **Same effect as v4.** Stepped cells in a seeded order, ink with the diagonal accent pattern, hard edges, no blur or fade, one effect per beat. Parameters are not tuned per video; a new look is a new variant with its own params file and an A/B.
- **Never over the face.** Every cell touching the grown face box is skipped; the face stays visible through the dissolve.
- **Full frame, short, once.** The dissolve is full frame (a title-area-only re-cover reads as a stray box), within the allowed length, on the cold open or one topic shift, never over the payoff.
- **Title card.** Text inside the safe zones on one centre axis; Arabic one isolated RTL run with connected letters; the sprite pops with real frames (retro: pixel companion required).
- **Brand.** The v4 ink and accent are the retro defaults; other brands pass their own colours and need the owner's yes. Automatest keeps its tech transitions by default.
- **Frame-driven.** Everything from `useCurrentFrame()`, Remotion `random` and `spring`; no CSS transition, no filter.

## Commands
```bash
python3 skills/pixel-transform-intro/scripts/pixel_transform.py check FINAL.mp4 --start N --keepout-json FACE_BOXES.json --keepout-offset K
python3 skills/pixel-transform-intro/scripts/pixel_transform.py cells FRAME [--reverse] [--box x0,y0,x1,y1]
python3 skills/pixel-transform-intro/scripts/pixel_transform.py timeline FRAME
```

## Do not use when
- The brand is Automatest and the owner did not ask for it; the video has no face to protect and no title card (use a plain cut); a payoff line plays under the planned dissolve.
- You need a cross-zoom cold open without blocks: `short-cold-open`.

## QA checks
- [ ] `pixel_transform.py check` passes on the forward and the reverse dissolve (cells match the model, accent pattern, no stray cells, coverage monotone)
- [ ] no dissolve cell on the face box
- [ ] title card text inside the safe zones, aligned, Arabic joined; sprite pops with real frames
- [ ] dissolve not over the payoff, once per beat
