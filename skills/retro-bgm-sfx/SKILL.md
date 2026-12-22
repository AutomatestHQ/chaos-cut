---
name: retro-bgm-sfx
description: >-
  Use when a Short needs an original chiptune/retro background loop without licensing risk, self-synthesised with numpy.
---

# Retro BGM synthesis (chiptune loop)

## Use when
- You need a licence-free background loop that matches a pixel/8-bit brand.
- The video length changed (cold open added) and the loop must be regenerated.

## Do not use when
- You need 8-bit sound effects: use `retro-sfx-synth`.
- You need to place the music under the voice (level, EQ, mutes): use `bgm-vocal-pocket-mix`.
- You need licensed royalty-free music instead: log it with `asset-licences-log`.


Why synthesise: no samples means no licence, no claim risk and the style matches pixel branding. Log the files as "own work, treat as CC0/channel-owned" with the script path in `notes/licences.md`. If you use royalty-free tracks instead, log URL + licence + date.
Inputs: target length (voice seconds + end card), mood (BPM, key). Outputs: `audio/bgm.wav` (48 kHz stereo), `audio/sfx/sfx_*.wav`.

## Files
`scripts/synth_chiptune.py` (in this folder). `S=$VP/skills/retro-bgm-sfx/scripts`.

## BGM
```bash
S=$VP/skills/retro-bgm-sfx/scripts
python3 $S/synth_chiptune.py remotion/public/audio/bgm.wav --seconds 26 --bpm 112 --prog 38,34,31,33   # dry run first: add --dry-run
```
- Reference loops: dark sci-fi 112 BPM, 12 bars = 25.7 s, MIDI roots `38,34,31,33` (D minor-ish); bright/playful (shipped): `--seconds 42.3 --bpm 132 --prog 48,53,55,48 --mode major`. `--seconds N` picks the bar count to cover N seconds; a loop slightly longer than the video is fine (fade-out handles the end).
- Layers: triangle bass on 8ths (NES style), 25% pulse arpeggio on 16ths (minor or `--mode major`), noise hats + sine-sweep kick from bar 4 (so the first 4 bars stay sparse under the hook), slow pad following each bar's root. Soft-clip with `tanh`, peak about 0.9, 4 ms stereo offset.
- It is a loop **bed**: keep it quiet and simple so it never competes with Arabic/English speech.

## Pitfalls
- Hat/kick start (bar 4) landing on the end-card chord: check the tail by ear.
- Copying commercial game/music snippets "for style": do not.

## QA checklist
- [ ] Provenance logged. Dry-run printed expected seconds >= video length.
- [ ] Listen: BGM bed does not mask speech.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
