---
name: character-animation
description: >-
  Use when an anime or cartoon character talks on screen at 60 fps from real animated frames: expressive cue coverage, listening loops for silent co-hosts, pause glances, living 60 fps backgrounds and the long-composite render path.
owns: [anime, ambient]
owner: Coach
---
# Aspect card: character-animation

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value. Evidence: `references/house/agy-anime-lessons.md` (agy anime-broadcast job, WWII BBC lesson video, verified against its source on the GPU workstation).

## Inputs
- Aligned words of what was actually spoken (card `captions-ar-en`, `captions.forced_alignment`)
- Layered portrait rig (`skills/anime-portrait-talking-rig`), expression cue JSON per beat, mastered voice

## Params (house keys)
| Key | What |
| --- | --- |
| `anime.fps` | frame rate of every animated layer (character, loops, background) |
| `anime.cue_coverage_pct_min` | least share of each beat's time that carries an expression cue |
| `anime.cue_coverage_pct_target` | the range the reference job hit |
| `anime.pause_glance_min_gap_s` | shortest pause that gets an eye glance |
| `anime.pause_glances_per_beat_min` | glances per beat, floor |
| `anime.pause_glances_per_beat_max` | glances per beat, ceiling |
| `anime.listen_loop_s` | length of a silent co-host listening loop |
| `anime.living_background_fps` | frame rate of animated B-roll plates |
| `anime.nod_wiring` | how stressed words drive the head |
| `anime.ambient` | ambient life where the scene allows |
| `anime.gate` | the fail-fast cue gate |
| `anime.measured` | what the reference job measured |
| `anime.mouth_min_hold_frames` | fewest frames a mouth drawing is held (drawings swap, never morph) |
| `anime.mouth_inbetween_frames` | frames of the mid-open drawing on a closed to wide jump |
| `anime.mouth_lead_ms` | how far mouth targets lead the audio |
| `anime.mouth_close_silence_ms` | silence after which the mouth rests |
| `anime.mouth_silence_db_below_peak` | what counts as silence |
| `anime.mouth_sync_offset_ms_range` | allowed mouth offset window, positive means the mouth is late (provisional) |
| `anime.mouth_sync_corr_min` | least mouth-openness to audio-energy correlation (provisional) |
| `anime.beat_pause_ms` | pause that starts a new acting beat |
| `anime.blink_interval_s` | blink cadence while talking |
| `anime.blink_gap_max_s` | longest allowed gap between blinks |
| `anime.blink_sequence` | the drawing sequence of one blink |
| `anime.nod_top_n_words` | how many of the loudest words get a nod |
| `anime.nod_px` | nod depth in delivery pixels |
| `anime.head_step_max_deg` | largest head rotation step per frame |
| `anime.head_step_max_px` | largest head offset step per frame |
| `anime.package` | validator limits for a character package (canvas, registration, palette, line weight) |
| `anime.renderer` | the renderer decision: fframes for the rig, never text |
| `ambient.scope` | where ambient backgrounds may be used (retro, Automatest, school and course projects; anime characters stay excluded from retro) |
| `ambient.renderer` | fframes renders the background and never any text |
| `ambient.art_source` | AI image tools primary with owner approval, human artist secondary |
| `ambient.fps`, `ambient.loop_length_s_range`, `ambient.loop_default_s` | frame rate and loop length of an ambient background |
| `ambient.parallax_depth`, `ambient.camera_drift_pct_of_width_max`, `ambient.camera_speed_px_per_s_max_at_1080w`, `ambient.camera_harmonics` | slot parallax and camera drift limits |
| `ambient.bird_count_max`, `ambient.bird_speed_px_per_s_range`, `ambient.bird_wingbeat_hz_range` | bird flock limits |
| `ambient.flicker_band_hz`, `ambient.flicker_depth_max`, `ambient.flicker_components_min`, `ambient.metronome_autocorr_max`, `ambient.metronome_lag_window_s` | fire and light flicker limits (random, never metronomic) |
| `ambient.sway_angle_deg_max`, `ambient.sprite_step_px_max_at_1080w` | foliage sway and per-frame step limits |
| `ambient.motion_energy_min_per_s`, `ambient.motion_energy_max`, `ambient.zone_energy_ratio_max`, `ambient.loop_seam_ratio_max`, `ambient.energy_grid_px` | render QA: no static seconds, nothing competing, loop seam |
| `ambient.flash_luminance_delta`, `ambient.flash_dark_luminance_below`, `ambient.flash_max_per_second`, `ambient.flash_house_max_per_second`, `ambient.flash_area_pct_max`, `ambient.flash_standard` | photosensitivity screen (WCAG 2.3.1, stricter house limit) |
| `ambient.provisional` | which ambient numbers still need calibration on real renders |
| `anime.scope` | where anime characters may be used (Automatest, school and course projects; never retro) |
| `anime.art_source` | AI image tools primary with owner approval, human artist secondary |

## Rules
- **Deliverable (owner 2026-12-11):** real animated frames at `anime.fps`, synchronised to the audio frame by frame. Mouth-warp lip-sync of a still (Ditto, LivePortrait, Wav2Lip style) was rejected as "really poor" and is never the deliverable. Always wait for the owner's eye and ear acceptance (`avatar-likeness-voice-acceptance`). O12 resolved (owner 2026-12-12): for anime characters the rule is NO neural/AI lip-sync. Instead they get full 60fps high-quality frame animation whose mouth shapes match the words.
- **Cues are timed on aligned words, and the gate fails fast.** Every cue phrase must resolve to consecutive aligned words or the build stops (`anime.gate`); cue windows must cover at least `anime.cue_coverage_pct_min` of each beat. Stressed words feed the head spring (`anime.nod_wiring`). The existing rig already stops on an unresolved phrase (`render.py`); `cue_check.py` adds the coverage and glance checks and runs without rendering.
- **Reactions must be visible and frequent** (owner 2026-12-11: "the anime characters should show more reactions"): smile, see and focus cues on the key phrases, plus per-beat pause glances (`anime.pause_glance_min_gap_s`, `anime.pause_glances_per_beat_min` to `anime.pause_glances_per_beat_max`, spaced apart), `anime.ambient`.
- **Silent co-hosts get a listening loop, never a frozen still.** Render one `anime.listen_loop_s` loop per character (mouth closed, slow blinks, small nods, glances) and play it under the speaker in split or podcast layouts; dim it slightly so the speaker leads. Loop seam check: `motion-graphics-beats` card, `loop_seam_check.py` (the agy loops were hand-built to look continuous and were not measured, so measure them).
- **Backgrounds live too.** A static B-roll plate beside a 60 fps character feels dead (owner 2026-12-11). Animate the plate's sky, smoke, steam, birds and reflections at `anime.living_background_fps` as seamless loops (loop maths in `motion-graphics-beats`), never changing what the plate shows.
- **Long multi-beat composites** use the sequential raw-video path in `encoding-delivery` (`encode.rawvideo_pipe`); render beats as separate clips first, so one bad beat re-renders alone.
- **Character packages and the renderer (owner 2026-12-12):** scope is Automatest and school or course projects, never retro channel videos (`anime.scope`). An anime character is a layered resource package (`skills/anime-character-package/references/SPEC.md`: layers, 8 mouth drawings in three sets, manifest, provenance, validator). Mouths are drawings swapped on Rhubarb timing with `anime.mouth_min_hold_frames`, the closing rule `anime.mouth_close_silence_ms` and the offset window `anime.mouth_sync_offset_ms_range`; blinks follow `anime.blink_interval_s`. **fframes (`anime.renderer`) renders the character rig only and never any text; captions and text cards stay on Remotion or cairo and are composited on top.** Build and per-line codegen: `skills/anime-character-package/references/FFRAMES-BUILD.md`. Art comes from AI image tools approved by the owner (`anime.art_source`); a human artist is the secondary route. Live2D automatic audio-to-mouth is an open owner decision (pending, not used).
- **Ambient backgrounds (owner 2026-12-12):** scope (`ambient.scope`: retro, Automatest and school or course projects, retro added by owner request pt87u; anime characters stay excluded from retro). Real motion only (`ambient.motion_source`), retro pixel profile (`ambient.retro_pixel`), presenter-composite zone (`ambient.presenter`), subtle caps (`ambient.subtle`), optional declared light blur (`ambient.dof_blur`) and the same renderer rule (`ambient.renderer`: fframes never renders text). Depth plates move by `ambient.parallax_depth`, loops close by construction, and the render gate (`ambient.motion_energy_min_per_s`, `ambient.loop_seam_ratio_max`, `ambient.flash_max_per_second`) is `skills/ambient-background-package/scripts/check_ambient_render.py`.
- **Shared workstation:** several beats at once only with the worker cap in `workstation.thermal`, under the thermal guard (`thermal-gpu-session`).

## Automatest stylized character roster and animation rules

Owner decision 2027-01-02 (Confirmed-by: Mohab (2027-01-02)). These rules apply to all new productions and supersede any earlier roster or idle-motion guidance that conflicts with them.

- **Retired:** cartoon Mohab (`cartoon-mohab`, `cartoon-mohab-v1` and all later versions) is **RETIRED** as of 2027-01-02 by owner decision. **DO NOT USE.** Do not select, render, regenerate or upload it for new content. Any remaining upstream copies are retained only as historical records and must not be reactivated.
- **Allowed stylized characters:** only pixel Mohab (`pixel-mohab-hd`, including `pixel-mohab-hd-v1`), chibi Mohab (`pixel-mohab-chibi`, including `pixel-mohab-chibi-v1`) and anime Mohab (`anime-mohab`, including `anime-mohab-v4final2`). The Voice P voice clone remains allowed for narration.
- **3D model:** the 3D Mohab model remains banned from content until it is good enough and the owner approves it. Studying and improving it is still allowed.
- **Already-published videos:** previously published videos that feature any likeness character may still be shared and reposted. The retirement applies to new productions.
- **Frame integrity:** every movement between poses must use genuinely drawn intermediate frames. Cross-fades, blends, morphs and hard cuts do not replace drawn in-betweens. In every keyframe and every intermediate frame, the whole body must remain complete and in proportion: no arm, hand or other body part may be cut off, disappear or deform. Inspect every intermediate frame before delivery and redraw any frame that fails.
- **Calm idle motion:** idle animation is limited to a slight, smooth neck sway, natural blinking, gentle breathing and a small back adjustment. Keep eyebrows and other facial features steady while idle. Nothing may move erratically, jump or jitter.

## Commands
```bash
python3 skills/anime-motion-expression-timeline/scripts/cue_check.py expr/B01.json beats_aligned/B01_words.json 51.0
python3 skills/anime-motion-expression-timeline/scripts/cue_check.py expr/listen.json - 12 --listen
python3 skills/video-qa-gate/scripts/loop_seam_check.py listen_loop.mp4
python3 skills/anime-character-package/scripts/validate_anime_package.py <package>
python3 skills/anime-character-package/scripts/check_anime_timeline.py --timeline timeline.json --package <package>
```

## Do not use when
- Real-person digital twins: `avatar-digital-twin` media card.
- Pixel mascots: `avatar-pixel-companion`.

## QA checks
- [ ] `cue_check.py` exits 0 on every beat (all phrases resolved, coverage at or above `anime.cue_coverage_pct_min`)
- [ ] every silent character has a listening loop and the loop seam check passes
- [ ] backgrounds animate at `anime.living_background_fps` and their loops pass the seam check
- [ ] the character package validates and its timeline passes `check_anime_timeline.py` (hold, closing, offset, blinks, safe zones)
- [ ] the fframes render contains no text; captions are composited on top
- [ ] owner eye and ear acceptance recorded before delivery

## Level 3 detail (scripts, templates, field lessons)
- `skills/anime-character-package` (spec, validator, timeline, fframes render)
- `skills/ambient-background-package` (alive backgrounds: spec, validator, loop timeline, fframes render, render QA)
- `skills/anime-motion-expression-timeline`
- `skills/anime-portrait-talking-rig`
