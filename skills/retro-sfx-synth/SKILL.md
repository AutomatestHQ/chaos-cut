---
name: retro-sfx-synth
description: >-
  Use when a Short needs a small set of original 8-bit sound effects (blip, whoosh, chime, shatter, click, fanfare, stinger) without licensing risk, self-synthesised with numpy.
---

# Retro SFX kit synthesis

## Use when
- Storyboard cues need short 8-bit SFX.
- The end card needs its own chord SFX.

## Do not use when
- You need the background loop: use `retro-bgm-sfx`.
- SFX sit on voice peaks and push the true peak up: use `bgm-vocal-pocket-mix` and `loudness-mastering` (`peak_windows.sh`).

Log the files as "own work, treat as CC0/channel-owned" with the script path in `notes/licences.md` (`asset-licences-log`).

## Files
`scripts/synth_sfx.py` (in this folder). `S=$VP/skills/retro-sfx-synth/scripts`.

## SFX kit
```bash
python3 $S/synth_sfx.py remotion/public/audio/sfx            # blip, whoosh, chime, shatter, click, fanfare, stinger
```
Typical cue map: chime at frame 0 (hook), blip x3 for typed dialogue, whoosh on hard cuts, shatter on a "break" word, click on a toggle/mute beat, fanfare on an achievement banner, stinger chord on the end card's first frame. Cue times come from the storyboard/`words.json`; put them in the `SFX` list in `Short.tsx` as `[seconds, name, volume]` with volumes 0.4-0.9.

## QA checklist
- [ ] Hook SFX audible; each cue matches the storyboard; end-card chord lands on the end card's first frame.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
