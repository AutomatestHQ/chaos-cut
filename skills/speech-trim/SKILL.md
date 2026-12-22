---
name: speech-trim
description: >-
  Use when trimming pauses, filler words (um/uh, آآ/امم, يعني) and mistakes or retakes from recorded speech, audio-only or video, for any output (Shorts, long-form, course, podcast): intake and triage, word timestamps, an EDL with a reason for every cut, a human review pass, sample- and frame-accurate render with micro-crossfades and room tone, caption remap and QA.
---

# Speech trim: pauses, fillers, retakes

Cuts nobody feels: shorten pauses to a target instead of deleting them, keep intentional pauses, cut only inside silence, crossfade every joint, keep the room tone continuous, keep picture and sound frame-locked. Research and sources: [research/speech-trim-2026-12-12/RESEARCH.md](../../research/speech-trim-2026-12-12/RESEARCH.md). Numbers: `shared/house-standards.json` → `speech_trim` (never hard-code them).

## Use when
- A take has dead air, ums, false starts or repeated lines, before captions, matting or composition.
- Any source type: audio-only (voice-over, podcast) or video (presenter take, screen recording with voice).

## Do not use when
- You need a speed-up of a slow greeting or a creative re-order: write those segments into the EDL by hand and conform with `skills/aroll-edit-conform`.
- You are dubbing or translating: `skills/meaning-first-dub-localization`.

## Files
`scripts/trimlib.py` (core), `propose_edl.py`, `review_edl.py`, `render_trim.py`, `trim_qa.py`; QA items in `qa.yaml`; tests in `tests/test_speech_trim.py`.

## The EDL (single source of truth)
`data/edl.json`, schema `video-producer/speech-trim-edl/v1`:
- `segments`: the house shape `{id, srcStart, srcEnd, speed, outDur}`, so `aroll-edit-conform/build_edit.py` and `word-captions-arabic-english/remap_timeline.py` read it unchanged. Always derived from `decisions`; never edit it by hand.
- `decisions`: every removal (`kind: cut`, `reasons` from pause / filler / retake / mistake / lead / trail, source span, snapped `cut0/cut1`, removed and kept seconds, text, detail) and every kept intentional pause (`kind: keep`). Status: `proposed` (active), `suggested` (inactive until accepted: ambiguous discourse markers, possible emphasis repeats), `accepted`, `rejected`.
- `review`: pending/approved, by, at, hash of the decisions. Any change after approval resets it to pending; `render_trim.py` refuses a pending EDL (`--allow-unreviewed` is logged).
- `joints`: per video joint, output time and the cover plan (punch-in on every other cut at `common.punch_in_scale`, B-roll when 3+ joints fall in 10 s). Remotion reads it.
Non-destructive: originals are only read; change a decision and re-render.

## Stage 0: shared intake and triage (every source)
| # | Step | Input → output | Tool and defaults | Pass / fail |
|---|---|---|---|---|
| 0.1 | Freeze the original | source → `inputs/<name>` read-only, sha256 in `data/source.json` | `sha256sum`, `chmod a-w` | hash recorded; nothing writes to inputs/ |
| 0.2 | Probe and classify | source → `data/probe.json`; type `audio` (no video stream, or only cover art) or `video` | `ffprobe -show_streams -show_format` | exactly one type; sample rate, channels, duration, fps recorded |
| 0.3 | Pick the profile | content → `shorts` / `longform` / `course` / `podcast` | house `speech_trim.profiles` | profile written in the plan |
| 0.4 | Room tone check | source → a clean gap of at least `room_tone_min_s` | the renderer picks the quietest clean window; record 10 s of room tone at capture (voice-cleanup card) | a clean window exists, or a room-tone file is supplied |

Then follow ONE branch.

## Audio branch (audio-only source)
| # | Step | Input → output | Tool and defaults | Pass / fail |
|---|---|---|---|---|
| A1 | Extract working audio | source → `audio/voice_src.wav` (48 kHz, original channels) | `ffmpeg -i SRC -ar 48000 -c:a pcm_s24le` | duration equals the source within 1 ms |
| A2 | Clean the voice | voice_src → `audio/voice_clean.wav` | `skills/voice-cleanup-loudness` (denoise only; loudness comes after trimming) | its checks; same length |
| A3 | Word timestamps | voice_clean → `data/words.raw.json`, `words.source.json` (+ `deviations.json` with a script) | `skills/transcription` (faster-whisper large-v3 through its GPU gate; CPU only with explicit `--device cpu`), `normalize_words.py`; a filler-dense `initial_prompt` (Whisper drops fillers otherwise); English or mixed lines: `ctc_align.py` | asr_qa pass; punctuation present (intentional-pause detection needs it) |
| A4 | Propose the EDL | words.source + voice_clean → `data/edl.json` | `propose_edl.py --profile P [--deviations data/deviations.json]`: word edges refined on the energy contour (speech = floor + `speech_above_floor_db`); cuts snapped to the lowest energy within ±`snap_window_s`, then the nearest zero crossing (±`zero_cross_window_s`); a kept pause is split `tail_share` after the word and the rest before the next onset, never under `tail_guard_s` / `onset_guard_s` | exit 0; summary printed; no active cut inside a word |
| A5 | Review the EDL (human) | edl → reviewed edl + `data/edl_review.md` | `review_edl.py show --md data/edl_review.md`; `set --id ID --status accepted/rejected [--cut0 S --cut1 S]` or `apply --decisions FILE`; `approve --by NAME` | review approved; every suggested row ruled on |
| A6 | Render | edl + voice_clean → `audio/voice_trim.wav` | `render_trim.py --edl --audio --out-audio`: equal-power crossfade `xfade_s` centred on each joint from source handles (`retake_xfade_s` at retake joints); looped room tone into any stretch more than `room_tone_hole_db` below the floor | output length = sum of segments; log `unreviewed: false` |
| A7 | Captions remap (if captions) | words.source + edl → `words.json` (edited timeline) | `skills/word-captions-arabic-english` steps 3-4 (onset snap on the source, then `remap_timeline.py --edl data/edl.json`) | captions_remapped check |
Then Common QA and export.

## Video branch (video source)
| # | Step | Input → output | Tool and defaults | Pass / fail |
|---|---|---|---|---|
| V1 | CFR conform | source → `work/take_cfr.mp4` at the delivery fps (30 or 60) | `skills/video-qa-gate/scripts/cfr_check.py`; if VFR: `ffmpeg -i SRC -vf fps=FPS -c:v libx264 -crf 12 -c:a copy` | cfr_check pass (phone takes are usually VFR; cuts drift otherwise) |
| V2 | Extract audio | take_cfr → `audio/voice_src.wav` | as A1 | duration equals the video within 1 frame |
| V3 | Clean the voice | as A2 | `skills/voice-cleanup-loudness` | as A2 |
| V4 | Word timestamps | as A3 | `skills/transcription` | as A3 |
| V5 | Propose the EDL on the frame grid | → `data/edl.json` | `propose_edl.py --profile P --fps FPS`: each cut moves to the nearest frame boundary inside its pause (no zero-crossing snap: the crossfade handles clicks, per Jay Rose); a kept piece shorter than `min_segment_video_s` is merged away or its pause restored (no flash frames) | every segment on the frame grid |
| V6 | Review the EDL (human) | as A5, plus the `joints`: move a cut a frame or two before a blink or off a gesture with `set --cut0/--cut1` (stay on the grid) | `review_edl.py` | approved |
| V7 | Render picture and sound together | edl + take_cfr + voice_clean → `work/aroll_trim.mp4` + `audio/voice_trim.wav` | `render_trim.py --video work/take_cfr.mp4 --out-video work/aroll_trim.mp4` (frame-number select; audio cut at the same frame-aligned instants) | exit 1 if video and audio differ by 1 frame or more |
| V8 | Hide or show the joints | joints → composition | Shorts/YouTube: jump cuts may show, with the punch-in alternation (house camera zoom cap, interim 1.12); course/long-form: cover every visible joint (punch-in, B-roll per `skills/broll-fair-use-sourcing`, screen); J/L cuts with room tone under them when B-roll covers a joint | joints plan applied in Remotion |
| V9 | Captions remap | as A7 | `skills/word-captions-arabic-english` | captions_remapped |
Then Common QA and export. Matting, framing and composition work on `aroll_trim.mp4`, so no CPU or GPU is spent on cut frames.

## Common QA and export
| # | Step | Tool | Pass / fail |
|---|---|---|---|
| Q1 | Mechanical trim QA | `trim_qa.py --edl --out-audio [--video] [--words-edited] --report data/trim_qa.json` | exit 0: no cut in a word, no click, no floor jump or hole, pauses in range, intentional pauses intact, no hard filler left unless a reviewer kept it, A/V under 1 frame, captions remapped |
| Q2 | Listen to and watch every joint | headphones, 2 s around each `joints[].t_out` | no clipped consonant, swallowed breath, rushed rhythm, blink or half gesture at a cut |
| Q3 | Speech content QA | `skills/transcription/references/speech-clip-content-qa.md` (rescan the trimmed transcript: nothing cut mid-thought, still publishable) | its checklist |
| Q4 | Loudness | `skills/loudness-mastering` on the final mix (house keys loudness.integrated_lufs and loudness.true_peak_max_dbtp); never before trimming | its gate |
| Q5 | Final gate | `skills/video-qa-gate` (video) | exit 0 |
Export: audio-only → master wav plus the delivery format; video → hand `aroll_trim.mp4`, `voice_trim.wav` and `words.json` to composition. Keep `edl.json`, `edl_review.md` and `trim_qa.json` with the episode. QA items: `qa.yaml` (feature tag `speech_trim`).

## Defaults (house `speech_trim`) and why
| Key | Shorts / longform / course / podcast | Why | A/B? |
|---|---|---|---|
| `pause_target_s` (hesitation kept) | 0.16 / 0.22 / 0.28 / 0.25 s | AcuAudio: solo 0.10-0.15, interview 0.15-0.25, lecture 0.20-0.35; retention card 0.14-0.24; Descript example 0.2 | yes |
| `pause_trigger_s` (shorten only above) | 0.30 / 0.45 / 0.60 / 0.70 s | pauses under 200-250 ms are not heard as pauses (Goldman-Eisler, Butterworth); AcuAudio starts at 0.5-0.8 s | yes |
| `comma_target_s` / `sentence_target_s` | 0.22/0.30, 0.28/0.40, 0.32/0.50, 0.30/0.45 s | medium pauses peak at 430-600 ms (Campione & Véronis); list rhythm needs a beat | yes |
| `dramatic_max_s` (question, punchline, reveal: kept whole up to) | 0.70 / 1.0 / 1.2 / 1.2 s | rend.ai keeps a 0.8 s line-selling pause; CastCut keeps the beat before a punchline | yes |
| `xfade_s` / `retake_xfade_s` | 10 / 30 ms | Pristine: 5-10 ms same take, 20-40 ms across takes; house 10 ms fades | 10 vs 20 ms on video |
| `tail_guard_s` / `onset_guard_s` | 40 / 50 ms | keep the decay and soft onsets (Siri2Moon pads 80 ms) | no |
| `snap_window_s`, `zero_cross_window_s` | 40 ms, 2 ms | trough inside the pause; zero-point editing (Jay Rose) | no |
| `min_segment_audio_s` / `min_segment_video_s` | 0.12 / 0.30 s | Siri2Moon 120 ms; 0.30 s avoids a flash between two jump cuts (house choice) | video: yes |
| `room_tone_min_s`, `room_tone_hole_db` | 0.5 s, 6 dB | Frame.io: loops under ~10 frames are a problem; never digital silence | no |
| soft filler isolation | 0.15 s pause on both sides, else suggested only | discourse markers carry meaning (Marmorstein; Arabic for Nerds) | no |
| retake detection | restart with the same first 2 words within 12 s | keep the last take (CastCut, Descript) | no |
| `punch_in_scale` | 1.12 on every other cut | Orbicut 105-115 %; house interim cap 0.12 | yes |
| breaths | kept, never removed | SoundGirls, Voquent | keep vs -6 dB |

## Known limits (2026-12-12)
- Fillers Whisper never wrote are not cut: prompt for fillers, and read the review table for voiced gaps. An unlabelled voiced-gap detector (low spectral flatness inside a gap) and Silero VAD (MIT, CPU) are the next candidates; neither is locked.
- Blinks and gestures are a manual check (V6, Q2); no face-landmark detector is wired in.
- Room tone is looped without loop-seam crossfades: fine for the short holes it fills; listen if a fill runs longer than 1 s.
- J/L offsets are a composition step (V8), not done by the renderer.
- Defaults marked A/B are research defaults, not owner-verified.

## Standard way of working
Shared invariants: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
