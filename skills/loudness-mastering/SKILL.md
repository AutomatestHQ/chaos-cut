---
name: loudness-mastering
description: Use when mastering or measuring a finished Short's loudness to the house integrated LUFS and true-peak targets.
---

# Loudness mastering and measurement

> **Rules and numbers live in the aspect card** [`cards/aspects/loudness-mastering.md`](../../cards/aspects/loudness-mastering.md) (REVAMP card restructure, 2026-12-11). This page keeps the scripts, templates and field lessons for that aspect; where it differs from the card, the card and `shared/house-standards.json` win.

## Use when
- The Remotion output (or any mix) must be mastered to -14 LUFS (house key loudness.integrated_lufs) / TP <= -1.5 dBTP (house key loudness.true_peak_max_dbtp).
- You need to know whether loudnorm went dynamic, where true peaks come from, or how loud the cold open, speech and outro are.

## Do not use when
- You need to clean or level the raw presenter voice: use `voice-cleanup-loudness`.
- You need to set the music level under the voice: use `bgm-vocal-pocket-mix`.
- You need the full visual QA pack: use `video-qa-gate` (it calls the measurement scripts here).

Inputs: the pre-master render (`renders/x_pre.mp4`) or an audio-only mix wav. Output: `renders/x_final.mp4` plus an ebur128 report.

## Files
`scripts/loudnorm_master.sh`, `scripts/master_linear.sh`, `scripts/measure_loudness.sh`, `scripts/segment_loudness.sh`, `scripts/peak_windows.sh` (all in this folder). `S=$VP/skills/loudness-mastering/scripts`.

## Master the final video (after Remotion render, see `remotion-vertical-short`)
```bash
bash $S/master_linear.sh renders/x_pre.mp4 renders/x_final.mp4 renders/qa_final/ebur128_final.txt
# Legacy two-pass loudnorm fallback (exits 2 if pass 1 switches to dynamic):
bash $S/loudnorm_master.sh renders/x_pre.mp4 renders/x_final.mp4 renders/qa_final/ebur128_final.txt
```
- Targets: **-14 LUFS (house key loudness.integrated_lufs) integrated (+/-1 LU accepted), true peak <= -1.5 dBTP (house key loudness.true_peak_max_dbtp)** (house target, owner decision 2026-12-11), LRA small for voice-led Shorts (1-3 LU measured is normal).
- Keep the limiter ceiling (`house key loudness.limiter_dbfs`) below `house key loudness.true_peak_max_dbtp` to absorb AAC encoder overshoot (`cards/aspects/loudness-mastering.md`).
- **Read `normalization_type` in the pass-1 JSON.** Two-pass loudnorm silently switches to `"dynamic"` when input true peak + needed gain exceeds the TP target (peak-to-loudness ratio > |I - TP|). Dynamic mode reshapes sections (one mix: outro -15.1 -> -12.8 while speech -15.3 -> -14.7). `loudnorm_master.sh` prints the type and **exits 2** if it is dynamic. Use `master_linear.sh` (house default: one linear gain plus a 4x-oversampled limiter, `cards/aspects/loudness-mastering.md`):
```bash
bash $S/master_linear.sh renders/x_pre.mp4 renders/x_final.mp4 renders/qa_final/ebur128_final.txt
# or: MASTER=linear bash .../render_short.sh ...
```
  Sections then keep the balance you mixed. `FORCE_DYNAMIC=1` applies loudnorm anyway (not the default).
- True peaks often come from **SFX landing on voice peaks** (shatter/fanfare/click), not from the music. Scan the mix (or the audio-only Remotion wav) before touching the master: `bash $S/peak_windows.sh work/mix.wav 0.25`.
- **Judge the report of the final encoded file**, never the pass-1 estimate. Video is stream-copied; do the pix-fmt fix first (`render_short.sh` does both in order). Report I, LRA, TP and the master type (loudnorm linear-mode / linear+limiter).

## Loudness by section (not only the whole file)
```bash
bash $S/segment_loudness.sh renders/x_final.mp4 cold:0:3.2 speech:3.2:43.1 outro:43.1:44.9
```
The whole file can read -14 while the no-voice sections (cold open, outro) drift hot (a cold open at BGM 0.5 read -12.4; at 0.36 still -13.1) and coin/SFX hits dominate a short section. Target every section at -14 +/-1 LU and the music under the voice at about -24...-26 LUFS (see `retro-bgm-sfx`); the whole-file master then lands where the voice is. Report all three numbers.

## Pitfalls
- Measuring a Remotion render before master: its level is arbitrary; always master then measure.
- Judging only the whole-file number (hot cold open / outro), or judging pass 1 instead of the final AAC file. Shipping a loudnorm master whose pass-1 `normalization_type` was `dynamic` without noticing.
- `loudnorm` single pass pumps; always the measured two-pass form.
- Do not normalise the BGM to -14 on its own; mix it about -25 LUFS (house key bgm.under_voice_lufs) under the voice with the vocal-pocket EQ (see `bgm-vocal-pocket-mix`).
- Clipping after the mix: check true peak with `ebur128=peak=true` (not just `volumedetect`).
- Cuts: 10 ms fades at every joint (`build_edit.py` does it) or you get clicks.
- Raw/intermediate wavs are big: list them in the notes for owner-approved cleanup, do not delete without the delete guard.
- Do not pause the final master encode. A stopped ffmpeg can leave the AAC true peak hotter than the limiter. If the encoded true peak misses the house ceiling, lower the limiter and remaster in one uninterrupted pass, then judge that encoded file.
- Whole-file BGM leveling is not enough when the loop is quieter at the start and louder at the end. Measure the cold-open and outro windows and level each window before the master.

## QA checklist
- [ ] Supplied "clean" audio measured, not assumed; voice raw kept.
- [ ] Demucs output listened to between words: no bed, no musical bleed, no watery artefacts on sibilants.
- [ ] Voice clean at about -14 LUFS (house key loudness.integrated_lufs), true peak within `cards/aspects/loudness-mastering.md` ceiling before mix.
- [ ] Final: `qa_gate.sh` loudness and true-peak PASS; master type recorded (not a silent dynamic loudnorm); `ebur128_final.txt` and `segment_loudness.txt` saved in the QA folder; peak windows inspected if TP was high.
- [ ] Human listen requested for the final (tell the owner it is not yet proven by ear).

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
