---
name: bgm-vocal-pocket-mix
description: Use when background music must be mixed under a voice in a Short.
---

# Mixing BGM under the voice (vocal pocket)

> **Rules and numbers live in the aspect card** [`cards/aspects/loudness-mastering.md`](../../cards/aspects/loudness-mastering.md) (REVAMP card restructure, 2026-12-11). This page keeps the scripts, templates and field lessons for that aspect; where it differs from the card, the card and `shared/house-standards.json` win.

## Use when
- The music masks speech, or you are setting music level and EQ before the master.
- You need mute windows or a fade into the end card.

## Do not use when
- You need to synthesise the loop or the SFX: use `retro-bgm-sfx` or `retro-sfx-synth`.
- You need to master the finished file: use `loudness-mastering`.

## Files
`scripts/bgm_vocal_pocket.sh` (in this folder). `S=$VP/skills/bgm-vocal-pocket-mix/scripts`.

## Mixing and ducking
- **Explicit stereo layout and constant-power mono pan (`pan=stereo|c0=0.707107*c0|c1=0.707107*c0`):** Upmix every mono voice or SFX input explicitly with `pan=stereo|c0=0.707107*c0|c1=0.707107*c0` (`G = 1/sqrt(2)`) and pass stereo inputs through `aformat=channel_layouts=stereo` before `amix` (`shared/scripts/build_continuous_audio_bus.py`); measured on ffmpeg `ebur128`, this keeps a mono voice at `loudness.integrated_lufs` (0.0 LU shift) and a stereo bed at `bgm.under_voice_lufs` with stereo width intact, whereas unity duplication (`G = 1.0`) is +3.0 LU hot and `volume=0.707107` without explicit `pan=stereo` collapses `amix` to mono and double-attenuates voice by -3.0 LU.
- **Vocal pocket (outside-review confirmed):** under the voice the music is EQ'd and set to about **-25 LUFS (house key bgm.under_voice_lufs)** (range -24...-26, about 11 LU under a -14 voice; -22 with no EQ masked speech on phone speakers): `bash $S/bgm_vocal_pocket.sh bgm_raw.wav bgm_pocket.wav -25` = highpass 120 Hz + equalizer=f=2400:width_type=o:width=1.8:g=-4.5 (house key bgm.vocal_pocket_eq), then a linear gain (no loudnorm pumping). Use the **raw** stem only where nobody speaks (cold open, outro swell) and crossfade the two sample-aligned stems in Remotion. Read the real under-voice level as stem LUFS + volume dB + master gain, and confirm with `segment_loudness.sh` on the final (speech window); never normalise BGM to -14.
- SFX 0.4-0.9, voice 1.0; coin/SFX hits dominate short no-voice sections: measure those separately. **True peak in a voice-led Short usually comes from SFX (shatter/fanfare/click) landing on a voice peak, not from the music.** Scan the mix with `peak_windows.sh` (0.25 s hops) before touching the master; lower or offset those hits rather than tightening the limiter first. Tune levels on an audio-only Remotion render (`npx remotion render ... out.wav --codec=wav`, then `segment_loudness.sh` / `peak_windows.sh`) and only then render video (`remotion-vertical-short`). Regenerate/extend the loop whenever a cold open changes the length. Master to -14 LUFS (house key loudness.integrated_lufs) afterwards (`voice-cleanup-loudness`).
- **Hard mute windows** for drama: `DUCK = [[from, to]]` seconds -> volume 0 (we used 0.25 s on the "silence" beat, synced to a click SFX).
- **Fade-out** over the last 24 frames (0.8 s) of the timeline so the end card chord lands clean.
- Voice-activity ducking, if the loop is too busy: `ffmpeg -i bgm.wav -i voice.wav -filter_complex "[0:a][1:a]sidechaincompress=threshold=0.05:ratio=8:attack=20:release=300[o]" -map "[o]" bgm_ducked.wav` (not used on the reference Short; verify by ear).

## Pitfalls
- BGM so loud the captions' words are masked: lower the loop, do not raise the voice past the master target.
- Blaming the music for a high true peak when an SFX sits on a voice peak.
- Do not chain `afade=t=in` onto a full raw bed to open the outro. That fade-in zeros every sample before its start, including the cold open. Use a volume envelope that leaves the cold open and outro audible and ducks only the speech window.
- When the voice stem is mixed below the delivered master loudness, set the pre-master pocket quieter by that same gain. Otherwise the later master gain lifts the bed and the music-to-voice gap falls under the house floor.

## QA checklist
- [ ] Music under the voice about -25 LUFS (house key bgm.under_voice_lufs) with the pocket EQ; mute window audible and exact; per-section loudness about -14 (`loudness-mastering`).

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
