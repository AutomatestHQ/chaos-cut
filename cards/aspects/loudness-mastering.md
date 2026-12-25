---
name: loudness-mastering
description: >-
  Use when a mix or final file must hit the house loudness and true peak with one linear gain and an oversampled limiter, and music must sit under the voice.
owns: [loudness.integrated_lufs, loudness.true_peak_max_dbtp, loudness.limiter_dbfs, loudness.limiter_oversample_hz, loudness.method, loudness.alimiter_auto_level, loudness.alimiter_limit_linear_2dbtp, loudness.alimiter_attack_ms, loudness.alimiter_release_ms, loudness.alimiter_latency, loudness.master_lufs_tol_strict, bgm.under_voice_lufs, bgm.under_voice_mode, bgm.under_voice_lu, bgm.under_voice_lu_range, bgm.no_voice_music_lufs_range, bgm.under_voice_note, bgm.vocal_pocket_eq, bgm.highpass_hz, bgm.long_dialogue, bgm.fade_out, sfx_mix]
owner: Shorts Director
---
# Aspect card: loudness-mastering

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value.

## Inputs
- Mixed video or WAV

## Params (house keys)
| Key | What |
| --- | --- |
| `loudness.integrated_lufs` | integrated target |
| `loudness.true_peak_max_dbtp` | true-peak gate |
| `loudness.limiter_dbfs` | limiter ceiling |
| `loudness.limiter_oversample_hz` | limiter oversampling |
| `loudness.method` | mastering method |
| `loudness.alimiter_auto_level` | mandatory `level=0` auto-makeup disable lock for linear mastering |
| `loudness.alimiter_limit_linear_2dbtp` | linear limiter threshold corresponding to `-2.0 dBFS` |
| `loudness.alimiter_attack_ms` | oversampled limiter attack (ms) |
| `loudness.alimiter_release_ms` | oversampled limiter release (ms) |
| `loudness.alimiter_latency` | lookahead latency flag for oversampled limiter |
| `loudness.master_lufs_tol_strict` | strict integrated LUFS tolerance for Formula v9.3 linear bus |
| `bgm.under_voice_lufs` | music level under voice |
| `bgm.vocal_pocket_eq` | vocal pocket EQ |
| `bgm.highpass_hz` | music high-pass |
| `bgm.long_dialogue` | the quieter bed and its own pocket EQ for multi-minute dialogue (gap under the voice, bed level, cold-open level, filter chain, when it applies) |
| `bgm.fade_out` | provisional outro fade start offsets, fade lengths and synthesis tail pad for the Cybernetic Zen BGM stems (issue #48) |
| `sfx_mix.role_offset_db_vs_voice_p95` | SFX level per role vs the voice p95 (50 ms windows) |
| `sfx_mix.duck_lead_s` | bed starts ducking this long before speech |
| `sfx_mix.duck_release_s` | bed recovers this long after speech |
| `sfx_mix.hits_per_min_max` | subtle SFX hits per minute, maximum |
| `sfx_mix.first_transient` | where the SFX transient sits vs the picture event |

### agy anime-broadcast lesson: long dialogue needs a quieter bed (evidence in `references/house/agy-anime-lessons.md`)
- A bed that sits well under a 40-second Short monologue (`bgm.under_voice_lufs`) felt heavy over 4.8 minutes of two-speaker dialogue (owner 2026-12-11: "make sure the background music is not too overpowering"). For that kind of video use `bgm.long_dialogue`: the bed sits `under_voice_lu` below the voice stem, with its own pocket EQ (`vocal_pocket_af`), and returns to `cold_open_outro_lufs` only where nobody speaks. The two profiles coexist; the media card picks one (`avatar-anime-cartoon` and long dialogue use `bgm.long_dialogue`, Shorts keep the Shorts bed). The bed level is the music stem BEFORE the final linear gain to `loudness.integrated_lufs`, so state the gap in LU rather than an absolute LUFS.

### Top-10 repo lessons (adopted; evidence in `references/house/repo-study-top10.md`)
- SFX levels by role against the voice: `sfx_mix.role_offset_db_vs_voice_p95` (ghost-editor sound-and-memes.md); at most `sfx_mix.hits_per_min_max` subtle hits per minute, never the same meme sound twice, never on a word.
- Bed ducking leads speech by `sfx_mix.duck_lead_s` and releases over `sfx_mix.duck_release_s` (ghost-editor motion.mjs); first SFX transient `sfx_mix.first_transient` (HyperFrames sound.md).
- Always measure loudness on the encoded deliverable, not the mix stem; a mono meter reads about 3 dB low (Herk playbook). Every repo agrees on the delivery integrated target; we keep the stricter house true peak and limiter (claude-shorts and HyperFrames allow -1 dBTP: rejected). Before the full render, also measure outro music against `bgm.no_voice_music_lufs_range` and confirm the voice telemetry hash matches the voice file.

## Commands
```bash
bash skills/loudness-mastering/scripts/master_linear.sh mix.mp4 final.mp4 work/master.txt
bash skills/loudness-mastering/scripts/measure_loudness.sh final.mp4
```

## Known fallback: long speech files and the true-peak ceiling (2026-12-14)
A single-line chain master passes the house true-peak ceiling of -1.5 dBTP (house key `loudness.true_peak_max_dbtp`) at the default limiter target, but a 3 minute 16 second narration missed it by 0.1 dB (more inter-sample peaks over a longer file). The accepted fix is another leveling pass from the denoised file with the limiter target lowered by 0.8 dB per retry, up to three retries (0.8, 1.6, 2.4 dB). The 2026-12-14 smoke run showed the first pass can also miss on a 12.5 s file (-1.4 dBTP), so the retry is not only for long files; the file then passed (about 0.6 dB of true-peak margin, loudness unchanged within tolerance). Record the retry as a fallback in the report (key `fallback`; the ceiling is not relaxed) (`shared/scripts/narration_render/finish_chain.py` does). Do not relax the ceiling or the target for long files.

## Do not use when
- Cleaning a raw voice: voice-cleanup card.
- Never a single-pass dynamic loudnorm.

## QA checks
- [ ] integrated within tolerance of `loudness.integrated_lufs` and true peak at or under `loudness.true_peak_max_dbtp` on the FINAL file
- [ ] section spread checked with `SECTIONS=` in the QA gate
- [ ] SFX roles inside `sfx_mix.role_offset_db_vs_voice_p95` +/- 4 dB; no SFX louder than the voice
- [ ] music sits `bgm.under_voice_lu` (band `bgm.under_voice_lu_range`) under the voice, measured on the delivered stems; cold open and outro music inside `bgm.no_voice_music_lufs_range`
- [ ] SFX density within the `sfx_mix` caps (count rule `sfx_mix.count_rule`)
- [ ] loudness measured on the final encoded file

## Level 3 detail (scripts, templates, field lessons)
- `skills/loudness-mastering`
- `skills/bgm-vocal-pocket-mix`
- `skills/voice-cleanup-loudness`
