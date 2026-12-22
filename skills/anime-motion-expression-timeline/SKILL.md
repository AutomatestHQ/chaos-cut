---
name: anime-motion-expression-timeline
description: Use when a 2D portrait rig needs head motion, life cues and expressions at 60 fps; gentle tilt and nod (owner-approved default, no yaw), blinks, glances, glints, breathing, hair lag and a phrase-matched expression cue JSON.
---
# Anime motion and expression timeline (60 fps springs)

## Inputs
- `words.json` (word times), the mastered WAV, an expression timeline JSON (`skills/anime-portrait-talking-rig/templates/expressions.example.json`).

## Outputs
- A rendered 1080x1080, 60 fps clip plus `<clip>.timeline.json` with pose and expression tracks.

## Steps
1. Write the expression cues: each names a phrase (matched case- and punctuation-insensitively to the word times) or gives start and end seconds. `expr`: `smile`, `see` (asymmetric raised brow), `focus` (brows down and in, lash line lowered); `lead`, `hold`, `amount`. List stressed words in `nods`.
2. Motion `--motion tilt` (default): 2D rotation about the chin pivot. Tilt `0.85 sin(2 pi t/5.3+0.4) + 0.35 sin(2 pi t/2.3+1.3) + 0.25 env`, nod `0.4 sin(2 pi t/3.1) + 1.3 env + 0.5 brow`, springs omega 30. Expect tilt about +-1.2 deg.
3. Life: blinks (75 ms close, 40 ms hold, 130 ms open; `--blinks auto` every 3 to 5 s), glances placed in pauses (`--glances t:gx:gy`), glasses glint sweeps (`--glints`), brow raise and 3 px shoulder lift on stressed words, 0.6% breathing, hair on an underdamped spring (omega 8 to 9, zeta 0.5).
4. 60 fps: critically damped springs sampled at 960 Hz (mouth) and 240 Hz (head); no held 30 fps frames.
5. Check pose curves and smoothness plots from `skills/anime-portrait-talking-rig/scripts/qa.py`.

## Owner decisions
- 30 fps v1 looked "choppy"; 60 fps with springs fixed it.
- **Yaw turns rejected:** "I don't really like the turns. I love the sharper art and the expressions." `--motion yaw` stays opt-in only.

## Related
Whole rig: `skills/anime-portrait-talking-rig`. Mouth: `skills/anime-drawn-mouth-set`.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
