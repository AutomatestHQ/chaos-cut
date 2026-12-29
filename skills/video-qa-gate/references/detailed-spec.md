# video-qa-gate - Detailed Specification

# Video QA gate

> **Rules and numbers live in the aspect card** [`cards/aspects/qa-gate.md`](../../../cards/aspects/qa-gate.md) (REVAMP card restructure, 2026-12-11). This page keeps the scripts, templates and field lessons for that aspect; where it differs from the card, the card and `shared/house-standards.json` win.

## Use when
- You are about to show or deliver any rendered Short.
- A fix was applied and the whole QA pack must be regenerated on the new file.

## Do not use when
- Outside review notes must be judged first: use `external-review-triage`.
- You only need loudness numbers: use `loudness-mastering`.


Run it on every draft (cheap, shows problems early) and again on the final. Output goes in `renders/qa_<tag>/`. Related existing skills: `video-production` (storyboard gate, privacy rescan), `captions-subtitles`, `voice-qc`. `qa_gate.sh` computes `presenter_track.py` once (`alpha_track.json`), runs single-pass frame decode in `caption_contrast.py`/`text_alignment.py`, ROI dilation in `edge_halo.py`, bounded `QA_WORKERS<=3` workstation-safe parallelism with deterministic output ordering, and optional studio voice dereverb/SNR/lag gating (`VOICE_RAW` + `VOICE_STEM` -> `voiceqa.py --check-studio`).

## 1 - Mechanical gate (exit 1 on any FAIL)
```bash
S=$VP/skills/video-qa-gate/scripts
bash $S/qa_gate.sh renders/x_final.mp4 1080 1920 30 -14 1.0 -1.5 60     # W H FPS LUFS TOL TP_MAX MAX_SEC
```
Checks: size, fps, `pix_fmt == yuv420p` (a `yuvj420p` Remotion raw fails: re-encode), duration <= max, AAC 48 kHz, integrated loudness within tolerance, true peak <= -1.5 dBTP (house key loudness.true_peak_max_dbtp) (house target, owner decision 2026-12-11), `presenter_zero_freeze` (hard failure on any declared presenter freeze or static presenter stretch > `qa_thresholds.presenter_freeze_max_s` / `qa_thresholds.presenter_freeze_max_frames`), per-panel freeze scan (`panel_freeze`: presenter and split B-roll regions scanned separately so moving captions or presenter never mask frozen B-roll), and `split_broll_luma_hud` (HUD/luma/contrast + `--check-freeze` + `--check-quality` enforcing `>= 720p` (`broll.min_height_px`), `>= broll.min_fps`, and uncropped `broll.allow_cropping = false` via `broll_frame_check.py`). Judge the **file you will upload**. Also state file size (`house key encode.final`, ~30-48 MB for ~45 s).

Text alignment and symmetry (captions, name plates, chapter and title cards, HUD labels; house `text_alignment.*`): declare the regions and run it standalone or through the gate (`TEXT_REGIONS_JSON=regions.json qa_gate.sh ...`):
```bash
python3 $S/text_alignment.py check regions.json --video renders/x_final.mp4 --annotate renders/qa_final/text_alignment   # exit 1 = misaligned; annotated crops show ink boxes, baselines, axis
```
Region format and checks: the docstring of `text_alignment.py`; a sample for a 16:9 broadcast layout is `references/text_regions.example.json`. Pillow renderers lay text out with `shared/scripts/text_layout.py` so the gate passes by construction.

INPUT-LIMITED presenter framing gates (owner rule, the owner, 2026-12-13: do the best with the footage we have, never reject a video for input quality; a fail caused by our own processing still blocks). Three gates measure how the presenter sits in the take, not how we processed it: `headroom` (eye line + headroom), `framing_stability` (head-top jitter) and `alpha_vs_render` (face-box coverage by the alpha). When one of them FAILS and the footage cannot satisfy it, the gate prints `WARN INPUT-LIMITED <check>` with the measured numbers and shoot feedback, and the exit code is not affected. Thresholds are never changed. It needs proof, so scan the whole take with the REAL matte (a dark-hair proxy overstated the hair top by about 30 px) and pass the report to the gate:
```bash
python3 $S/source_feasibility.py scan --plate take_10fps.mp4 --alpha take_10fps.alpha.mkv --window-s 6.0 --out renders/x.source_feasibility.json --source TAKE.mp4
SOURCE_FEASIBILITY_JSON=renders/x.source_feasibility.json QA_PROFILE=short ... bash $S/qa_gate.sh renders/x_final.mp4 ...
```
A check is input-limited only when the report says `feasible: false` (no window of the take as long as the Short's longest presenter run passes, with a constant upward shift of the crop as the only allowed reframing and no scale-down) AND the gate's own output shows only the framing failure. A window that can pass, a frame-count mismatch, a missing presenter, a vertical alpha misalignment on more than house frames_fail_pct_max of the judged frames, a face not found, a crash, a missing report and every other gate stay FAIL (decision logic: `input_limited.py`, shell glue: `input_limited.sh`, tests: `tests/test_input_limited.py`, house key `input_limited`). Put the report's `feedback` lines in the hand-off so the next shoot fixes the cause.

**Pinned source window (decision 2026-12-13 05:47, following the owner's instruction of 2026-12-13: do the best with what we have, never reject on input quality).** When the owner or editor has fixed which source window the edit uses, that window is the input. Record the pin as a JSON file (schema `retro.source_window_pin.v1`: `source`, `start_s`, `end_s`, `pinned_by` (owner or editor), `reason`, optional `decided`), scan only that window, and give both files to the gate:
```bash
python3 $S/source_feasibility.py scan --plate take_10fps.mp4 --alpha take_10fps.alpha.mkv --window-s 6.0 --pin pin.json --out renders/x.pinned_feasibility.json --source TAKE.mp4
SOURCE_FEASIBILITY_JSON=renders/x.pinned_feasibility.json SOURCE_WINDOW_PIN_JSON=pin.json QA_PROFILE=short ... bash $S/qa_gate.sh renders/x_final.mp4 ...
```
Without a recorded pin the whole-take scan is used as above. A pinned report is honoured only when the recorded pin matches it (same start, end and source); a pinned report without a pin, a pin with a whole-take report, or a pin for another window leaves the FAIL standing. The warning then says the window was pinned for content and gives the shoot feedback. A saved `--series-out` file can be rescanned with `source_feasibility.py series --series F --fps 10 ...` without decoding video. Pipeline failures still block, pinned or not.

The gate does not see loudness by section or dead frames; run both:
```bash
bash $VP/skills/loudness-mastering/scripts/segment_loudness.sh renders/x_final.mp4 cold:0:3.2 speech:3.2:43.1 outro:43.1:44.9   # no-voice sections drift hot
bash $S/luma_scan.sh renders/x_final.mp4 25 renders/qa_final/luma.txt   # min luma, frames < 25 (black/dead), biggest jumps (flashes)
```

## 2 - QA pack
```bash
TIMES="0.30 1.00 2.60 4.80 7.00 9.20 11.50 13.40 15.20 17.60 20.90 22.60" COLS=4 \
  FACE_BANDS="1.00:520:940 4.80:760:1165 7.00:0:0" \
  bash $S/qa_sheets.sh renders/x_final.mp4 renders/qa_final            # TOP=180 BOTTOM=420 RIGHT=144 LEFT=64 are defaults
bash $S/preview_sheet.sh logs/preview/sheet still1.png still2.png still3.png still4.png   # optional 2x2 contact sheet of preview stills (viewing aid only)
bash $S/grid_frame.sh renders/x_final.mp4 5.0 renders/qa_final/grid_t5.jpg   # measure the band of this take/layout; no face cascade required
bash $S/caption_crop.sh renders/x_final.mp4 2.60 renders/qa_final/caption_crops/crop2x_01_inline_ltr_t2.60.jpg
bash $VP/skills/loudness-mastering/scripts/measure_loudness.sh renders/x_final.mp4 renders/qa_final/ebur128_final.txt
```
The face-exclusion band is **per take and per layout**, not a constant (210-860 is only a chest-up-selfie default). Measure it (`grid_frame.sh` or a head track; do not assume OpenCV ships a CascadeClassifier) and pass `FACE_BANDS="t:top:bottom ..."` (0:0 = no band: cold open / B-roll / outro). A generic guide PNG or a single `FACE_TOP/FACE_BOTTOM` on every frame can pass or fail the wrong things.
Pack shape (reference): `contact_sheet_noguide`, `contact_sheet_safezone` (red = platform UI zones), `contact_sheet_face_guide` (red + the **measured** pink band per frame; includes every presenter frame with a callout, title or card), `frames/fNN_tT.jpg` (12 stills), `caption_crops/crop2x_NN_<what>_t<time>.jpg` (7: inline LTR phrase, mixed-script phrase, each emphasis colour, last caption, end-card lockup), `ebur128_final.txt`.
Choose `TIMES` deliberately: frame 0 (hook), each layout change, each emphasis-colour word, the mixed-script caption, the last spoken word, mid and late end card. Look at the images yourself (Read the contact sheets); do not claim a pass from numbers alone.

## 3 - Human checklist (all must be ticked, or listed as open in the hand-off)
- [ ] **Safe zones:** nothing important in the red areas (top 180, bottom 420, right 144) on the safe-zone sheet; captions in x 64..936, bottom edge <= 1490.
- [ ] **Face zone:** the pink band on the face-guide sheet is the **measured** band of that take/layout (not a copied default); no callout, badge, title or card enters it on any presenter frame; callouts sit in the dock below the face, or in the headroom above the hair when there is no lower dock; mascot not duplicating the presenter. Headroom: the head is not cropped more than the source (say if the source itself clips); after a top-anchor change, the chin still clears splits, docks and captions.
- [ ] **Hook / cold open:** frame 0 shows the title (not a blank/covered cell-reveal); cold open at least 3 s (house key cold_open.min_s) with >= 2 s readable hold, no voice, no checkerboard/block wipe, no second title box afterwards.
- [ ] **Ending:** cut cleanly on the last live moving presenter frame (no look-down, no hand reaching, zero frozen/held presenter frames), no cut word, clean transition into the end card.
- [ ] **Arabic:** letters joined (2x crop), correct RTL order, inline LTR terms clean with shared baseline and a gap, negations intact, word gaps not collapsed.
- [ ] **Emphasis colours** on the right words (storyboard keys); colours readable on the shot behind.
- [ ] **Caption sync & zero `[:2]` truncation:** snap stats known; spot-check emphasis words and the last word on frames around their times; report that un-snapped words are about +/-100 ms. Confirm zero silent `[:2]` burned-in caption truncation (proportional sentence/clause chunking keeps every spoken word across `<= 2` lines per cue) and canonical script display acronym normalization in captions and `.srt` sidecars when phonetic TTS text spaces acronyms (`CHB1`, `ES256`, `AG-UI`, never phonetic TTS-only spellings; verbatim ad-libbed presenter speech stays intact per `captions.text_source`).
- [ ] **Live-UI header clearance:** zero synthetic phone camera-notch dots overlapping Android `TopAppBar` titles, and zero redundant corner badges overlapping live app headers when a top chapter rail already displays the chapter (`overlay_face_overlap.py` `header_chrome_collisions`).
- [ ] **End card:** starts after the last voice/video frame; no captions; brand name readable on its contrast plate; stinger keyed (no grey plate).
- [ ] **Audio:** -14 LUFS (house key loudness.integrated_lufs) (+/-1), TP <= -1.5 dBTP (house key loudness.true_peak_max_dbtp), **each section** (cold open, speech, outro) within +/-1 LU of -14, music under the voice about -24...-26 LUFS with the vocal-pocket EQ for Shorts (`bgm.under_voice_lufs`, or `bgm.long_dialogue.bgm_stem_lufs` for long-dialogue beds), no background bleed, mute/SFX cues land. When using Cybernetic Zen BGM, confirm `shared/scripts/generate_cybernetic_zen_bgm.py` ran with `--out-dir`, `--archetype`, `--short-duration-s`, `--full-duration-s`, `--skip-mp4` (never `--out`/`--duration`; linear `ebur128`+gain+limiter produces `bgm_short_pocket_48k.wav` at `bgm.under_voice_lufs` and `bgm_full_pocket_48k.wav` at `bgm.long_dialogue.bgm_stem_lufs`) and the final voice+BGM mix mastered via two-pass linear `loudnorm` / `master_linear.sh` targeting `-14.0 LUFS (house key loudness.integrated_lufs)` / `-1.5 dBTP (house key loudness.true_peak_max_dbtp)`. **A human listen is still required** - say it.
- [ ] **Rights:** B-roll spans within 3 s (house key broll.max_clip_s), muted, logged; music/fonts/tools logged; Remotion licence status stated.
- [ ] **Script fidelity:** every deviation from the approved script/title text listed (e.g. ASR vs script spelling, title not spoken verbatim).
- [ ] No black, frozen, or silent stretch; `presenter_zero_freeze` passes (`<= qa_thresholds.presenter_freeze_max_s`), `panel_freeze` passes on presenter and split B-roll panels separately, and `split_broll_luma_hud` passes freeze, `>= broll.min_height_px`, and uncropped `broll.allow_cropping = false` checks.
- [ ] No debug text, file names or production labels on screen.

### Sprite and typography QA items (owner 2026-12-12)
Machine-readable list with id, description, command, house keys and severity: `references/qa-items.sprite-typography.json`.
- [ ] **Sprite present when required** (`sprite.present_when_required`): retro requires pixel companion; other brands optional. Gate check `mascot`.
- [ ] **Sprite motion mode** (`sprite.motion_mode`): every appearance is `pop` or `animated`. `sprite_motion_check.py`.
- [ ] **No 2-frame alternation** (`sprite.no_two_frame_alternation`): plan sequence and rendered sprite pixels.
- [ ] **Sprite placement** (`sprite.placement`): inside safe zones, clear of face keep-out and captions.
- [ ] **Kit fonts and licences** (`typography.kit_fonts_and_licences`): `brand_typography_check.py`.
- [ ] **Palette contrast** (`typography.palette_contrast`): `brand_typography_check.py`.
- [ ] **Font pairing** (`typography.font_pairing`): each run renders in the kit font for its script. `caption_typography_check.py`.
- [ ] **Mixed-line alignment** (`typography.mixed_line_alignment`): shared baseline and matched size. `text_alignment.py` with `runs`.
- [ ] **No script mixing** (`typography.no_script_mixing`): no Arabic in the Latin font or vice versa, no tofu, no silent fallback. `caption_typography_check.py`.
- [ ] **Direction** (`typography.direction`): RTL order, inline LTR terms and numbers in order and place, connected joins. `caption_typography_check.py`, plus a human look at the 2x mixed-script crop.

### 16:9 launch-video "not a presentation" and technical gates (#61, #62, #73)
Script: `skills/video-qa-gate/scripts/launch_video_qa.py` (all thresholds in `shared/house-standards.json` under `launch_video.*`, owned by `cards/aspects/qa-gate.md`):
- [ ] **Graphics-only static gate:** `freezedetect` run with `-v info` (never `-v error`) on a graphics-only (`qaMode`) pass where presenter is hidden and background drift is frozen (`launch_video.static_gate.*`); proven by failing a deliberately static clip.
- [ ] **Pacing & state shares:** layout event gaps, single-state duration cap, avatar visibility share, hosting (`S1+S2`) and `S1` host cap, full-bleed (`S3+S5`) share, and terminal dock size + bottom clearance (`launch_video.pacing.*`).
- [ ] **60/1 CFR, unique frames, A/V drift & chunk seams:** constant frame rate, avatar crop duplicate-hold cap, motion-graphics uniqueness share, cross-correlation A/V drift at start/middle/end, and chunk-seam SSIM jump vs median neighbour jump (`launch_video.video.*`).
- [ ] **Text, audio, end-screen & brand:** WCAG contrast against behind-text pixels, glyph height, word count/duration (`launch_video.text.*`); WAV+MP4 loudness/true peak, music-under-voice headroom and SFX density (`launch_video.audio.*`); last-20 s YouTube end-screen keep-out, official logo hash/SSIM/no-glow, and CIEDE2000 brand delta (`launch_video.rights_and_brand.*`).

## Iterate
Draft -> pack -> fix list -> next draft; show the owner QA frames **before** the final render when practical. After the final, regenerate the whole pack (do not reuse the draft's). Keep older draft renders and `qa/` folders unless the owner approves deletion.

## Pitfalls
- Checking a draft's loudness and shipping a re-rendered final unmeasured.
- Contact sheets from the wrong file (old render). Use the exact final path and re-run.
- Judging face overlap on a generic 210-860 guide when this take's band is different.
- Safe-zone guide drawn on the final video itself (guides only in the QA images, never in the render; the `guide` prop exists for Remotion previews only).
- Believing an AI video-review tool or a person about a defect ("camera goes black", "font is not X", "headroom") without evidence: such reviews can hallucinate. Verify on frames and measurements first (`luma_scan.sh`, 2x crop vs a font reference, `matte_headroom.py`, head-track) and log the verdict (`external-review-triage`).
- Re-reading a changed still by the same filename (viewers cache by path): write each new crop/sheet to a new name. Run the QA scripts one at a time with renders (shared box).
- Infinite-loop FFmpeg renders: never pair `-loop 1` / `-stream_loop -1` with multi-input filters (`maskedmerge`, `overlay`, `alphamerge`, etc.) without `shortest=1:eof_action=endall`, explicit `-t`/`-frames:v`, and a bounded `timeout`; use `shared/scripts/ffmpeg_safe.py` instead of raw ad-hoc `maskedmerge` commands and verify output duration via `ffprobe` (`shared/scripts/shift_left_preflight.py`).
- A held still whose zoom reaches its cap and then stops will fail `freezedetect` a few seconds later. Keep a continuous pan, or another motion that never settles, for the whole hold.
- Silent `[:2]` burned-in caption truncation drops spoken clauses off screen, spaced phonetic TTS text (`C H B 1`, `E S 2 5 6`, `A G U I`) leaks into captions/`.srt` without display acronym normalization, and synthetic phone camera-notch dots or redundant corner badges overlap Android `TopAppBar` / live app headers when a top chapter rail already labels the chapter.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../../shared/house-standards.json).
