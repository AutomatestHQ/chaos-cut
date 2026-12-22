---
name: qa-gate
description: >-
  Use when before showing or delivering any render: QA pack plus the mechanical gate on the final file (format, loudness, colour, safe zones, picture speckle/boil/face luma, matte shimmer).
owns: [qa_thresholds, qa_review, input_limited, launch_video]
owner: Shorts Director
---
# Aspect card: qa-gate

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value.

## Inputs
- Final file
- Face and static-wall ROIs
- Optional alpha + source

## Params (house keys)
| Key | What |
| --- | --- |
| `qa_thresholds.face_speckle_pct_max` | face speckle ceiling |
| `qa_thresholds.static_boil_tdiff_hp_max` | static boil ceiling |
| `qa_thresholds.face_mean_y` | face luma window |
| `qa_thresholds.alpha_edge_shimmer_max` | matte shimmer ceiling |
| `qa_thresholds.cfr_max_jitter_frames` | largest allowed frame-time jitter (CFR check) |
| `input_limited.applies_to` | the presenter framing gates (headroom, framing_stability, alpha_vs_render) that become a non-blocking WARN INPUT-LIMITED when a source-feasibility scan proves the take cannot pass them (owner 2026-12-13) |
| `qa_thresholds.max_lossy_generations` | lossy generations allowed from the lossless plate |
| `qa_thresholds.generation_rule` | how generations are counted and tagged |
| `qa_thresholds.matte_flicker` | flicker, flash, interior hole, room fog, and enclosed eyeglass/face hole gate (`matte_flicker.py`) |
| `qa_thresholds.background_motion_min_mean_abs_diff` | minimum mean frame-to-frame motion on cold open and end card so no frozen static background plate ships (`no_static_plate` in `qa_gate.sh`) |
| `qa_thresholds.face_keepout_overlap_px_max` | largest allowed overlay overlap with the face keep-out (0) |
| `qa_thresholds.split_headroom_min_px_gt` | per-frame minimum split headroom must be above this |
| `qa_thresholds.edge_halo` | edge-halo (coloured rim) metric and ceiling; interim threshold set without a measurement (post hoc, not tuned to v4) until FINDINGS 8.11 |
| `qa_thresholds.alpha_align` | geometric check that the presenter alpha lines up with the presenter in the final (YuNet face box on the final covered by the alpha, alpha top at the expected distance above the face-box bottom); more misaligned frames than the allowed share fails `alpha_vs_render` |
| `qa_thresholds.dub_audio_qa` | HF click/glitch, non-speech gap-bed burst, and digital-zero dropout thresholds for dubbed/mixed audio (`shared/scripts/english_dub_chain/audio_qa.py`) |
| `qa_thresholds.character_detail_retention_min` | minimum eye, brow, lip, and beard/stubble detail retention ratio after character-focused denoising (`selfie_restore_qa.py`) |
| `qa_thresholds.presenter_freeze_max_s` | hard maximum static/frozen stretch allowed on any presenter-visible segment (`0.15` s / `qa_thresholds.presenter_freeze_max_frames` frames; never freeze presenter frames) |
| `qa_thresholds.presenter_freeze_max_frames` | maximum consecutive near-identical frames allowed on any presenter-visible segment |
| `qa_thresholds.presenter_freeze_noise_tol` | frame-diff noise tolerance (`0..1`) for presenter zero-freeze detection |
| `qa_review.max_rounds_then_escalate` | fix/review rounds before escalating to the owner |
| `qa_review.seam_window_s` | frames grabbed either side of every cut |
| `qa_review.approval_frames` | frames on the pre-render approval sheet |
| `qa_review.note_format` | how review notes are written |
| `qa_review.preview_stills` | the preview-stills gate before any long encode (what, when, evidence, tool) and its optional 2x2 contact sheet |
| `launch_video.static_gate` | graphics-only (`qaMode`) freezedetect thresholds (noise 0.002, min dur 0.5 s, max frozen span <= 4.0 s, frozen total <= 3%) for 16:9 launch videos (#61, #73) |
| `launch_video.pacing` | not-a-presentation pacing and layout shares: layout events <= 10 s apart (mean <= 8 s), single state <= 12 s, avatar visible >= 55%, S1+S2 >= 40%, S1 <= 35%, full-bleed S3+S5 >= 25%, terminal dock >= 300 px and >= 96 px above bottom (#61) |
| `launch_video.video` | 1920x1080 60/1 CFR, avatar unique-frame hold limit (<= 4 frames), MG >= 90% unique, A/V drift <= 40 ms, chunk-seam SSIM ratio <= 1.0 (#62) |
| `launch_video.text` | contrast >= 4.5:1 against actual pixels, glyphs >= 40 px, <= 5 words per graphic, on-screen >= 1.0 s + 0.3 s/word (#62) |
| `launch_video.audio` | integrated loudness and true peak (`loudness.integrated_lufs`, `loudness.true_peak_max_dbtp`) on both WAV and MP4, music >= 15 LU under voice, <= 3 SFX per 5 s (#62) |
| `launch_video.rights_and_brand` | last 20 s YouTube end-screen keep-out zones clear, official logo SHA-256 + SSIM >= 0.92 + no glow, brand CIEDE2000 <= 3.0 (#62) |

### agy anime-broadcast lesson: preview stills before a long encode (evidence in `references/house/agy-anime-lessons.md`)
- This extends the approval sheet (`qa_review.approval_frames`), it does not add a second one: before an encode longer than a minute, render one real still per layout and beat type with the real renderer (`--preview`, written under the project's logs folder, never `/tmp`), run the overlap and safe-zone checks on them (`qa_review.preview_stills`), and only then start the encode. In the reference job the stills took seconds and a reviewer spotted overlapping HUD text on them before a long encode; the overlap check can now be mechanical.
- Optional contact sheet: `bash skills/video-qa-gate/scripts/preview_sheet.sh OUT_PREFIX still1.png still2.png ...` lays the stills out four to a sheet (2x2, labelled with the file name) so one look covers four layouts (`qa_review.preview_stills`, `contact_sheet`). It is a viewing aid for the approval sheet: the overlap and safe-zone checks still run on each still.
- Loop clips (living backgrounds, listening loops) also pass `loop_seam_check.py` (`motion-graphics-beats`).

### Text alignment and symmetry (owner rule 2026-12-12; rules and numbers in the captions-ar-en card, keys `text_alignment.*`)
- `qa_gate.sh` runs `text_alignment.py` when `TEXT_REGIONS_JSON` is given (required in the short profile): baseline, centring, padding, word gaps, line pitch and balance, highlight shift and safe zone, measured on the final frames and cross-checked against the renderer's layout export (`TEXT_LAYOUT_JSON`). `TEXT_ALIGN_ANNOTATE=dir` writes annotated crops (ink boxes, baselines, axis) into the QA pack. Landscape frames use the 16:9 margins (`safe_zones_1920x1080`).
- `qa_gate.sh` runs `matte_flicker.py` (skill video-matting-flicker-free; house `qa_thresholds.matte_flicker`) whenever `ALPHA_VIDEO` is set: `MATTE_ALPHA` + `MATTE_SOURCE` (+ optional `MATTE_FACE_BOXES`) are required in the short profile; `render_short.sh` exports the first two from the storyboard.

### Top-10 repo lessons (adopted; evidence in `references/house/repo-study-top10.md`)
- Approval sheet before the final render: `qa_review.approval_frames` (ghost-editor approval_sheet.py; claude-shorts never renders an unapproved segment). Before that full render, run the same audio, caption, B-roll, selfie-restore, matte, and framing checks on the plate, stems, clips, and plan. A full render is not the first time those checks run. Thresholds stay unchanged.
- Seam check: grab frames `qa_review.seam_window_s` either side of each cut and the start/middle of each scene, plus a 360 px phone sheet (HyperFrames `snapshot --review`).
- Review notes use `qa_review.note_format`; at most `qa_review.max_rounds_then_escalate` rounds, then stop and escalate (HyperFrames review.md, ghost-editor).
- Mechanical file checks every time: exact 1080x1920, h264, audio present and not silent, duration inside the platform limit, size under the platform cap (claude-shorts validate.sh). Previews keep a GOP of one second (`-g <fps>`) so seeking does not freeze (HyperFrames overlays.md).

## Commands
```bash
VQ_ROIS="face:X:Y:W:H wall:X:Y:W:H" ALPHA_VIDEO=alpha.mkv SOURCE_VIDEO=plate.mkv \
  SOURCE_PLATE=a_roll_cfr.mkv GEN_REQUIRED=1 \
  bash skills/video-qa-gate/scripts/qa_gate.sh final.mp4
# face keep-out: python3 skills/video-qa-gate/scripts/overlay_face_overlap.py overlays.json --face X:Y:W:H ; split headroom: python3 skills/video-qa-gate/scripts/split_headroom.py alpha.mkv --panel Y0:Y1
# overlap of any boxes (HUD text included) on a preview still: same tool, one item per box; loops: python3 skills/video-qa-gate/scripts/loop_seam_check.py clip.mp4
# preview stills, four to a sheet: bash skills/video-qa-gate/scripts/preview_sheet.sh logs/preview/sheet still1.png still2.png ...
# VFR source and generation count: python3 skills/video-qa-gate/scripts/cfr_check.py FILE ; python3 shared/scripts/lossy_generation.py get|next FILE
# dub audio glitch & gap-bed QA: python3 shared/scripts/english_dub_chain/audio_qa.py WAV [--spans-json spans.json]
# 16:9 launch-video not-a-presentation & technical QA (#61, #62): python3 skills/video-qa-gate/scripts/launch_video_qa.py --help
```

## Do not use when
- Judging an intermediate: gate the file you will upload.

## QA checks
- [ ] the FINAL file and the plate entering denoise (`SOURCE_PLATE`) are constant frame rate (`cfr_check.py`; phone VFR must be conformed first)
- [ ] the final's `comment` tag `retro_lossy_generations=N` is within the house maximum (set by `render_short.sh` via `lossy_generation.py`; `GEN_REQUIRED=1` enforces the tag)
- [ ] `QA_PROFILE=short` (default) for every Short: a missing presenter input (`OVERLAYS_JSON`, `ALPHA_VIDEO`, `CLEAN_RENDER`, `CAPTIONS_JSON`, `PLAN_JSON`, `SPLIT_PANEL`) is a FAIL, never a skipped check; a check that crashes is a FAIL
- [ ] face keep-out, split headroom and framing stability pass (rules in `framing-safe-zones`); mascot and B-roll density pass from `PLAN_JSON` (rules in `shorts-formula`)
- [ ] headroom band and golden-ratio eye line pass (`headroom.py`, rules in `framing-safe-zones`; `SOURCE_CROPPED_HAIR` is a reshoot WARN)
- [ ] SFX density from `PLAN_JSON` within `sfx_mix` (overall, 10 s burst, dialogue and B-roll beats; `sfx_density.py`)
- [ ] music under the voice within `bgm.under_voice_lu_range` on the delivered `VOICE_STEM`/`MUSIC_STEM` (`bgm_under_voice.py`)
- [ ] video bitrate at or under `qa_thresholds.video_bitrate_bps_max_30fps` / `..._60fps`
- [ ] no black, frozen or silent stretch longer than the house limits; presenter-visible segments pass the zero-freeze gate (`<= qa_thresholds.presenter_freeze_max_s` / `qa_thresholds.presenter_freeze_max_frames`, zero declared presenter freeze holds)
- [ ] all B-roll clips pass `>= broll.min_height_px` (`>= broll.min_fps`) and uncropped `broll.fit_mode` (`contain`, `broll.allow_cropping = false`)
- [ ] edge halo: no coloured rim on the cutout edge. Metric and threshold are a placeholder (`qa_thresholds.edge_halo`, FINDINGS 8.11 pending); until they land, review 2x edge crops over a dark and a light background and fail any coloured rim. The gate prints `NOTE edge_halo` while the threshold is unset
- [ ] gate exit 0 (including `split_caption_seam`, `no_static_plate`, and `matte_flicker` enclosed eyeglass hole checks)
- [ ] QA pack (contact sheets, 2x caption crops) reviewed
- [ ] outside review triaged (`skills/external-review-triage`)
- [ ] approval sheet exists and was approved before the final render; for long encodes the preview stills passed first (`qa_review.preview_stills`)
- [ ] seam frames reviewed; notes ranked P0/P1/P2

## Level 3 detail (scripts, templates, field lessons)
- `skills/video-qa-gate`
- `skills/external-review-triage`
