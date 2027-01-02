---
name: anime-motion-expression-timeline
description: Use when a 2D portrait rig needs head motion, life cues and expressions at 60 fps.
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
