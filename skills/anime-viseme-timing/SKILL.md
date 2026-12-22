---
name: anime-viseme-timing
description: Use when a drawn or 2D avatar mouth must be timed to a voice clip offline; Rhubarb Lip Sync visemes from the exact text, gated by faster-whisper word times and audio energy so the mouth closes in pauses.
---
# Anime viseme timing (Rhubarb + word gating)

## Inputs
- The final voice WAV (mastered, never sped up) and the exact spoken text.
- Rhubarb Lip Sync 1.14 (MIT, offline binary); faster-whisper (MIT).

## Outputs
- `mouth.json` (Rhubarb cues A-H and X), `words.json` (`[{w,s,e}]`), used by the renderer.

## Steps
1. `rhubarb -q -f json -d dialog.txt --extendedShapes GHX -o mouth.json voice.wav` with `dialog.txt` = the exact text. For non-English speech add `--recognizer phonetic` (less accurate; Arabic untested).
2. `python3 skills/anime-portrait-talking-rig/scripts/words.py voice.wav words.json [small.en] [en]` (faster-whisper on CPU **float32**; int8 garbled the cloned voice).
3. Gating rules applied by the renderer:
   - 120 ms or more of silence (38 dB under peak) forces the rest shape X, so the mouth closes between phrases.
   - Minimum hold 95 ms per shape so short vowels stay visible.
   - Mouth targets lead the audio by 30 ms (measured lag about -17 ms, mouth slightly ahead, reads natural).
   - Loudness scales the opening by about +-15%.
4. Verify with the sync plot from `skills/anime-portrait-talking-rig/scripts/qa.py` (mouth opening under the waveform, cross-correlation lag).

## Related
Mouth drawing: `skills/anime-drawn-mouth-set`. Whole rig: `skills/anime-portrait-talking-rig`.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
