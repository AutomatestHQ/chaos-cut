# Template: OMG Short (vertical, Pixel Ahmed required)

For one 9:16 YouTube Short or TikTok of the channel "One More Game" (OMG): Ahmed's real voice and take, game B-roll, Arabic captions with inline English terms, the Pixel Ahmed sprite, retro music. **Never** use an anime character here (owner rule 2026-12-12); OMG keeps its pixel companion.

Nothing in this folder renders or publishes anything. Nothing is published, uploaded or posted without Mohab's explicit yes naming the channel and the final text.

## Files
| File | Use |
| --- | --- |
| `plan.yaml` | fill-in plan (every `FILL` must go). Copy this folder to the episode workspace first; never edit the template in place |
| `plan.example.yaml` | a complete synthetic plan that passes the validator (shape reference) |
| `plan.schema.json` | JSON Schema of the plan (contract for other tools; the numeric rules are enforced by the validator) |
| `BEAT_SHEET.md` | the timeline: cold open, hook, beats, payoff, end card, with the timing rules |
| `RUN_CHECKLIST.md` | step by step, each step names the skill to open |
| `QA_CHECKLIST.md` | how the QA checklist is **generated** from the skills in the plan (never hand-written) |
| `../check_plan.py` | validator: `python3 templates/check_plan.py <plan.yaml>` (exit 0 ok, 1 rule broken, 2 FILL left) |

## Quick start
1. Harness entry first (`chaosengine-bot-entry`), then `export VP=$PWD` in the checkout.
2. `cp -r templates/omg-short <episode-workspace>/plan` and fill `plan.yaml` (timings from [BEAT_SHEET.md](BEAT_SHEET.md)).
3. `python3 templates/check_plan.py <episode-workspace>/plan/plan.yaml` until it says `plan: ok`.
4. Walk [RUN_CHECKLIST.md](RUN_CHECKLIST.md) top to bottom; build the checklist with `python3 shared/scripts/build_qa_checklist.py --plan <plan.yaml>` (see [QA_CHECKLIST.md](QA_CHECKLIST.md)) and pass it; say "for your approval", never "final".

## Skills and the generated QA checklist
`skills_used` in the plan lists the skills this video uses; `features` adds tags the plan cannot derive (matte, denoise, colour_grade, outside_review). The checker resolves every name against the skill tree and builds the checklist, so a plan that names a skill with no QA declaration fails. Sprite, mixed-script caption and matte items appear only when the plan has those features.

## Brand kit and sprite
- Brand kit: `shared/brand/brand.json` today (palette, Handjet and Press Start 2P fonts, zones, series badge OMG // GAME STORY with no episode number, outro). After the skill-tree move it lives in `brands/omg/kit/`. The kit manifest is checked with `skills/brand-kit-manifest`; the OMG playbook and owner lessons are `skills/omg-shorts`.
- **Pixel Ahmed is REQUIRED in every OMG video** (`sprite.required: true`). Two allowed motion modes only: **real movement** (at least 3 distinct frames, settles into breathing and blinks) or a **clean pop in, hold, pop out**. A two-frame loop that pops up, flips between two frames and pops out is banned; the validator fails it. Details: `skills/avatar-pixel-companion` (spec and frames). TODO-link: the sprite motion rule text and its gate script land with branch `ChaosEngine/sprite-motion`.
- For other brands a sprite of that video's presenter is optional (see the Automatest template); Pixel Ahmed is never used outside OMG.

## The standards this template enforces (all values read from `shared/house-standards.json`)
Format: width 1080 (house key delivery.short_width), height 1920 (house key delivery.short_height), 30 fps (house key delivery.short_fps), at most 60 s (house key delivery.short_max_s).

- **Cold open:** at least 3 s (house key cold_open.min_s), house default 3.2 s (house key cold_open.house_s), no voice from frame 0, something moving by 0.5 s (house key retention.visual_hook_by_s).
- **End card:** at least 1.8 s (house key qa_thresholds.end_card_min_s), starting after the last spoken frame, no captions and no presenter audio on it.
- **B-roll:** every clip 3 s or less (house key broll.max_clip_s), muted, transformative, with source and licence in the log (`skills/asset-licences-log`); at least 5 clips per 38 s (house key shorts_formula.broll.min_clips_per_38s); every B-roll beat is a top/bottom split (presenter on top, clip below, brand divider between). Speaker-only stretches at most 8 s (house key retention.speaker_only_max_s).
- **Music:** royalty-free or self-synthesised (`skills/retro-bgm-sfx`), mixed 11 LU under the voice (house key bgm.under_voice_lu) with the vocal-pocket EQ (`skills/bgm-vocal-pocket-mix`).
- **SFX density caps** (an instance within 100 ms of another counts as one hit):
  - at most 5 hits per 10 s (house key sfx_mix.hits_per_10s_max)
  - at most 18 hits per minute overall (house key sfx_mix.hits_per_min_max)
  - 12 per minute on dialogue beats (house key sfx_mix.dialogue_beat_hits_per_min_max)
  - 24 per minute on transition or B-roll beats (house key sfx_mix.transition_broll_beat_hits_per_min_max)
  - the same sample at least 1.5 s apart (house key sfx_mix.same_sample_min_gap_s)
- **Loudness:** master to -14 LUFS (house key loudness.integrated_lufs) with true peak at or below -1.5 dBTP (house key loudness.true_peak_max_dbtp), with `skills/loudness-mastering/scripts/master_linear.sh` only; never a single-pass loudnorm.
- **Voice cleanup:** DeepFilterNet with an attenuation limit of 24 dB (house key denoise.deepfilternet_atten_lim_db) through `skills/voice-cleanup-loudness`.
- **Safe zones at 1080x1920:** top 180 px (house key safe_zones_1080x1920.top), bottom 420 px (house key safe_zones_1080x1920.bottom), right 144 px (house key safe_zones_1080x1920.right). Nothing that matters outside them.
- **Face keep-out:** graphics, callouts, sprite and captions overlap the tracked head box by 0 px (house key framing.face_keepout.overlap_px_max), with a margin of 30 px (house key framing.face_keepout.margin_px).
- **Golden-ratio headroom band:** the eye line sits at 0.382 of the panel height (house key framing.eye_line.target_frac), kept between 0.33 (house key framing.eye_line.min_frac) and 0.42 (house key framing.eye_line.max_frac). Headroom above the hair in a full-frame shot: at least 96 px (house key framing.headroom.full_frame.min_px), at most 442 px (house key framing.headroom.full_frame.max_px); in a split panel at least 4 % (house key framing.headroom.split.min_pct_of_panel_h) and at most 0.23 of the panel (house key framing.headroom.split.max_frac). More headroom is not better.
- **Captions:** word-synced Arabic with inline English terms; letters connected (real shaping, never isolated forms), LTR terms isolated inline in one run; at least 48 px at 1080 wide (house key captions.min_px_1080); contrast at least 3 (house key captions.min_contrast_ratio) against the plate; text is what was actually spoken (verbatim ASR, corrected to the script spelling only where the speaker followed the script). **Alignment and symmetry are a hard rule:** one shared baseline per line, even word slots, the line block centred by its ink on the declared axis, equal padding left and right, a highlight that changes colour or a pill but never size, padding or position, and the same for every text card (series badge, title, callout chips). TODO-link: numbers and the measuring gate come with branch `ChaosEngine/text-align` (`references/house/text-alignment-symmetry.md`, `skills/video-qa-gate/scripts/text_alignment.py`, house keys under text_alignment).
- **Encode (final):** libx264 CRF 18 (house key encode.final.crf), rate cap maxrate 11.8M (house key encode.final.maxrate_30fps) with bufsize 20M (house key encode.final.bufsize_30fps) at 30 fps, audio aac 192k 48 kHz (house key encode.final.audio); the full argument string is the house key `encode.final.ffmpeg_args`. At most 2 lossy generations (house key qa_thresholds.max_lossy_generations): the Remotion raw render is generation 1, the single final x264 is generation 2. Presenter punch-in at most 1.2 (house key qa_thresholds.presenter_zoom_max).
- **Hardware:** any GPU step runs through `skills/rog-gpu-session` with the render fan preset (`skills/rog-fan-control`); thermal limits are the house `rog.thermal` keys; llama-coder stays off.

## Where the rules live
Rules and numbers: `cards/media-types/omg-short.md` (ordered aspect cards) and `cards/aspects/`. The OMG playbook, field lessons and owner gates: `skills/omg-shorts/references/owner-preferences-and-gates.md` and `field-lessons-ep01-ep02.md`. If a card and this file differ, the card and the house file win; fix this file.
