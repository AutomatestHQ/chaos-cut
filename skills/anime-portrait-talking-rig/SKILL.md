---
name: anime-portrait-talking-rig
description: Use when a still portrait (anime, cartoon or illustrated character of a real person) must talk and move with a given voice clip using local commercial-safe tools (Vulkan libplacebo for one-time x4 supersample; CPU-only rig render); Rhubarb visemes gated by word timings, a drawn mouth set, layer split, one-time x4 upscale, blinks, glances, glints, 60 fps springs, an expression timeline and -14 LUFS (house key loudness.integrated_lufs) audio, plus its QA pack. Preview and animatic route only; deliverables use skills/anime-character-package.
---
# Anime portrait talking rig (local; Vulkan x4 prep + CPU rig)

> **the owner's rule (2026-12-11), flagged by Shorts Director:** no mouth-warp lip-sync of a still as the deliverable. Anime/cartoon deliverables are 60 fps from real animated frames (keyframes plus in-betweens, frame-by-frame mouth shapes, blinks, secondary motion): see [`cards/media-types/avatar-anime-cartoon.md`](../../cards/media-types/avatar-anime-cartoon.md). This v4 single-still rig (jaw warp + drawn mouth on one portrait) is therefore **preview/animatic only, not a deliverable**, until the owner decides otherwise. Its timing, mouth-set and QA steps stay usable. Nothing below was deleted.

## Update 2026-12-12: deliverables use the layered package route
Owner decisions of 2026-12-12 (research: `research/anime-acting/REPORT.md` in the retro-studio workspace, section 7): this single-still rig stays a preview and animatic. **Anime deliverables come from `skills/anime-character-package`**: a layered character package (body, head, hair back/front/pieces, eyes, brows, 8 mouth drawings in neutral, smile and shout sets, manifest, provenance), validated, then a 60 fps acting timeline rendered by fframes (character only, never text; captions on Remotion or cairo composited on top). What carries over from this rig: Rhubarb timing, word gating, mastering, 120 ms close, QA crops. What changes:
- **Mouths are drawing swaps, not parametric morphs.** Map X to rest, A to m, B to i, C to e, D to a, E to o, F to u, G to fv, H to l (or e). Hold each drawing at least `anime.mouth_min_hold_frames`, put `anime.mouth_inbetween_frames` of the mid-open drawing on closed to wide jumps, lead the audio by `anime.mouth_lead_ms`, close after `anime.mouth_close_silence_ms` of silence, keep word gating. The old 95 ms hold below is the v4 preview value.
- **Cadence:** drawings (mouth, eyes, brows) on anime cadence; transforms, breath and hair every frame at 60 fps.
- **Acting from beats:** keyposes per beat on an underdamped spring (anticipation, overshoot), nods on the loudest words (`anime.nod_top_n_words`), brows by intent, blinks in pauses at `anime.blink_interval_s`. Template `skills/anime-character-package/templates/beats.example.json`.
- **Arabic:** Rhubarb `--recognizer phonetic` is the default route; a text-driven mapper is planned; accuracy on Egyptian Arabic is unverified. Bilabials ب م must show closed lips, ف shows fv.
- **QA additions:** mouth and blink strip, minimum-hold check, bilabial check, mouth/audio offset window (`anime.mouth_sync_offset_ms_range`, provisional), no-morph rule (mouths are only swapped layers). All in `check_anime_timeline.py`.
- **Other rigs** (Live2D, Spine, Inochi2D, VRM, Blender) are future, owner-approved alternatives only. Live2D's automatic audio-to-mouth is an open owner decision: pending, not used.

Avatar family (b) of three. Owner-approved route for the presenter's anime avatar (v4, "Perfect").

## Use when
- An illustrated or anime portrait of the presenter must talk to a given voice clip, fully local (one-time Vulkan `libplacebo` x4 supersample, CPU rig render).
- Short presenter clips (intros, promos, lesson hooks) with a calm, VTuber-lite look.

## Don't use when
- The source is real footage or a photoreal still: use `skills/avatar-realistic-digital-twin` (owner's choice only).
- A small acting sprite companion is wanted: use `skills/avatar-pixel-companion`.
- Big head turns or full-body motion are needed (yaw was rejected by the owner).

## Inputs
One still portrait (original kept), its measured `portrait.json`, the final voice WAV (never sped up) and the exact text, optional expressions JSON.

## Outputs
A 1080x1080, 60 fps H.264 talking clip at -14 LUFS (house key loudness.integrated_lufs), its timeline JSON and a QA pack.

Granular steps: `skills/anime-art-upscale-x4`, `skills/anime-portrait-layer-split`, `skills/anime-viseme-timing`, `skills/anime-drawn-mouth-set`, `skills/anime-motion-expression-timeline`.

A 2D puppet rig in Python (numpy + OpenCV + ffmpeg). No cloud, no ML lip-sync in the render path (one-time x4 supersample uses Vulkan `libplacebo`; rig render itself is CPU). It turns one portrait plus one voice WAV into a 1080x1080, 60 fps talking clip in about 25 s of CPU time for a 9 s clip. Related skills: `avatar-likeness-voice-acceptance` (acceptance rules), `ai-generated-asset-provenance` (the portrait's licence), `video-qa-gate` (general render QA), `voice-cleanup-loudness` (mastering details), `tts-voice-clone-ab-tuning` (the voice).

## When it fits (art requirements)
- Front-facing bust, flat light background, clean line art. A beard or moustache helps: it hides the mouth edges, so simple shapes read well.
- Short presenter clips (intros, promos, lesson hooks) where a calm "VTuber-lite" look is wanted.
- Not for realistic footage. Not for big head turns or full-body motion.

## Steps (recipe, scripts in `scripts/`)
1. **Provenance first.** Record where the portrait came from and its terms before any work (`ai-generated-asset-provenance`). Keep the original file untouched.
2. **Measure the portrait once.** Copy `templates/portrait.example.json` to `<config>/portrait.json`. Use `measure_grid.py` crops to read the lip line, mouth corners, eye boxes, brow boxes, glasses box, head centre and radii, chin pivot, shirt line and cheeks, all in ORIGINAL-image pixels. Every coordinate lives in this file; the scripts hold none.
3. **One-time x4 upscale.** `upscale_x4.py art.jpg art_x4.png` (dataset-clean `libplacebo` Vulkan `ewa_lanczos4sharpest`, `LGPL-2.1+`, zero pretrained weights; A/B `docs/setup/ab-records/anime-upscale-x4-spdx-2026-12-20.json`; CPU threads capped `<= 7`). Legacy `RealESRGAN_x4plus_anime_6B.pth` is gated behind `--allow-unverified-dataset-weights` (`DIV2K`/`Flickr2K`/`OST` taint, `#176`). The render samples the crop DOWN from the x4 image (`INTER_AREA`).
4. **Layer split once.** `prep.py portrait.json art.jpg assets/`: figure alpha from a background colour model, a background plate filled by multi-scale normalised convolution (no halo when the head moves), a clean-lip plate (drawn lip line inpainted from nearby skin, beard pixels kept), eye masks and per-column lid geometry. The colour thresholds assume warm skin on a light background; tune them for other art.
5. **Mouth timing.** Rhubarb Lip Sync (MIT, offline) with the exact text: `rhubarb -f json -d dialog.txt --extendedShapes GHX`. For non-English speech add `--recognizer phonetic` (less accurate). Word times come from faster-whisper (`words.py`, CPU float32; int8 garbled a cloned voice).
6. **Render.** `make_clip.sh <config> voice.wav "exact text" out.mp4 [expressions.json] [--glances t:gx:gy,... --glints t1,t2]` runs Rhubarb, word times, mastering and `render.py`. What the render does:
   - **Mouth:** a parametric vector mouth (jaw drop, width, roundness, upper and lower teeth, tongue, F/V lip tuck, lip ring) drawn at 4x supersampling, with ink colour and weight matched to the art. Shapes A-H and X map to parameters. F/V (G) shows upper teeth over a tucked lower lip, clearly unlike clenched B. O/OO (F) is a pursed lip ring. A 95 ms minimum hold keeps very short vowels visible (fixed "I'm").
   - **Jaw:** a backward-map warp drops the lower lip, beard and chin with the opening, fading toward the neck, so the beard opens like a jaw.
   - **Energy gate:** 120 ms or more of silence (38 dB under peak) forces the rest shape, so the mouth closes between phrases. Loudness scales the opening by about +-15%. Mouth targets lead the audio by 30 ms (measured lag about -17 ms, mouth slightly ahead, which reads as natural).
   - **Life:** blinks (75 ms close, 40 ms hold, 130 ms open; `--blinks auto` = every 3-5 s), glances placed in pauses, a glint sweep across the glasses, brow raise and a 3 px shoulder lift on stressed words, 0.6% breathing, hair as its own layer trailing the head through an underdamped spring.
   - **Motion (default `--motion tilt`):** a gentle 2D tilt (about +-1.2 deg) and small nod about the chin pivot, driven by slow sines plus speech energy. `render.py --motion yaw` gives 2.5D depth-warp turns (opt-in; see lessons before using it). Through `make_clip.sh` the flag goes AFTER the 5th argument (the expressions JSON): `make_clip.sh CFG voice.wav "text" out.mp4 expressions.json --motion yaw` (the later `--motion` overrides the script's default `--motion tilt`; put as the 5th argument, `--motion` would be read as the expressions file).
   - **Expressions:** `smile`, `see` (asymmetric raised brow) and `focus` (brows down and in, lash line lowered) from an expression timeline JSON (`templates/expressions.example.json`). Cues name a phrase that is matched to the word times, or give start and end seconds.
   - **60 fps:** every parameter runs through critically damped springs sampled at 960 Hz (mouth) or 240 Hz (head), so there are no held 30 fps frames and no pops.
   - **Audio:** `master_audio.sh` brings the voice to -14 LUFS (house key loudness.integrated_lufs) with true peak at or below -1.5 dBTP (house key loudness.true_peak_max_dbtp) (-1.5 dBTP (house key loudness.true_peak_max_dbtp) house gate, owner decision 2026-12-11, Shorts Director) by gain plus a limiter. There is no speed or pitch change.
7. **QA pack.** `qa.py portrait.json out.mp4 mouth.json words.json master.wav 0.4 qa/` writes a contact sheet (time, cue and word per frame), 2x head-tracked mouth crops, a sync plot (mouth opening from the video under the waveform, plus the cross-correlation lag), smoothness (phase-correlation head speed and jerk, frame-difference max/p99), pose and expression curves, and tilt extremes. Look at every image. Check that the mouth closes in every pause, that bilabials (M/B/P) close, that F/V and O are distinct, that there are no halos at the hair edge, and that the shoulders stay put. Then run `video-qa-gate` and let the owner judge on a phone.
8. **Hidden provenance markers (optional stamp, never a gate).** Place no visible credit on avatar shots, end cards, or burned-in text (owner decision 2026-12-14 18:40, replacing the 2026-12-07 on-screen rule). Keep the original portrait file with its C2PA manifest untouched. Per owner decision 2026-12-15 09:52, hidden provenance markers are an optional non-gate stamp applied once at delivery (`skills/publish-gate/scripts/hidden_markers.py stamp` on the first and last ~2 s only, plus C2PA manifest and container/XMP metadata; no full-video re-encode, no thresholds). The platform AI-disclosure checkbox at upload stays a separate owner decision.

## Lessons (with evidence)
- **Mouth-repaint lip-sync on realistic footage was rejected as very poor** (MuseTalk-style, judged by the owner). Wav2Lip and SadTalker are the same family. Do not use them unless the owner asks again.
- **LivePortrait was avoided.** Its code is free, but the InsightFace face models it needs are non-commercial, and it needs a GPU.
- **2D yaw turns were rejected.** The 2.5D depth warp (+-9 deg, phrase-timed) measured clean (no tears or ghosting), but the owner preferred the calm tilt: "I don't really like the turns. I love the sharper art and the expressions." The tilt is the default; yaw is opt-in only.
- **What the owner liked:** the x4 sharper art and the expressions. 60 fps with springs removed the "choppy" look of a 30 fps v1. A closer square crop made the mouth about 2x larger on screen.
- **Bigger, clearer mouth shapes beat subtle ones** on a phone: a mouth 110 px wide at 720p read as too small; about 210 px at 1080 read well.
- **Iterate on 2x crops.** Each round found a real artefact: a leftover lip-line tick at a corner, a stretched lip-tone patch on open vowels (fixed by widening the erase band), a ghost lash line (replaced a drawn second line with a local warp), and corner ticks when the mouth narrows.
- **Known limits:** it is a flat puppet. The smile is subtle at full size (the squint is the clearest cue). A faint eye-shaped ghost can show under closed lids. The upscale gives a slightly flatter cel look.
- **Generalised scripts reproduce the tested recipe exactly.** With the example config, `prep.py` output was byte-identical to the tested layers, and `render.py` frames were pixel-identical to the approved clip in both motion modes.

## Licences (all allow commercial use)
Rhubarb Lip Sync 1.14 (MIT; bundled dependencies MIT/BSD/Boost), OpenCV (Apache-2.0), NumPy (BSD-3), FFmpeg `libplacebo` Vulkan `ewa_lanczos4sharpest` (LGPL-2.1+, 0 training data; default 4x supersample per A/B `anime-upscale-x4-spdx-2026-12-20`), faster-whisper and Whisper weights (MIT), FFmpeg/libx264 (GPL tools; the videos you make are not covered), Pillow (HPND, measuring only), matplotlib (QA only). Legacy `RealESRGAN_x4plus_anime_6B.pth` weights carry `DIV2K`/`Flickr2K`/`OST` academic-dataset taint (`#176`, opt-in archival repro only via `--allow-unverified-dataset-weights`). The portrait has its own terms: check them.

## In video-producer (sync 2026-12-11)
- **Mandatory Standard for All Future Animated, Anime & Cartoon Characters (Owner Decision 2026-12-11):** This 60 fps real-frame puppet pipeline (x4 upscale + layer split + drawn mouth shapes + frame-by-frame Rhubarb/word-timing synchronization + `qa.py` lag/crop verification) is the **mandatory default for every animated video and anime or cartoon character**. Do NOT use neural lip-sync (`Ditto`, `LivePortrait`, `MuseTalk`, `Wav2Lip`, `SadTalker`) on anime or cartoon characters. O12 resolved (owner 2026-12-12): for anime characters the rule is NO neural/AI lip-sync. Instead they get full 60fps high-quality frame animation whose mouth shapes match the words.
- Single source of truth: `the upstream repository` `skills/anime-portrait-talking-rig/SKILL.md`.
- Names in backticks such as `video-qa-gate`, `voice-cleanup-loudness`, `word-captions-arabic-english` and `presenter-matting` refer to the general QA, loudness, caption and matting references maintained in this repo by Shorts Director. Loudness target everywhere: -14 LUFS (house key loudness.integrated_lufs) (see the loudness reference).
- Licences: check every new tool against `references/commercial-license-matrix.md` and `references/avatar-voice-dub-license-addendum.md`.
- **Status: approved route for the owner's anime presenter avatar.** v4 (2026-12-07, provenance updated 2026-12-14 18:40 & 2026-12-15 09:52, upscaler updated 2026-12-20 per `#176`): Grok Imagine portrait (original JPEG with C2PA manifest kept untouched; no visible "Created with Grok" credit anywhere; optional non-gate hidden provenance stamp via `skills/publish-gate/scripts/hidden_markers.py stamp` on head/tail only, plus C2PA and container/XMP metadata), dataset-clean `libplacebo` Vulkan `ewa_lanczos4sharpest` x4 one-time supersample (`anime-upscale-x4-spdx-2026-12-20`), CPU puppet rig, smile / see / focus expressions, distinct F/V mouth, gentle tilt and nod, NO yaw, 1080x1080, 60 fps, -14 LUFS (house key loudness.integrated_lufs). Owner verdict on v4: "Perfect." On v3: "I don't really like the turns. I love the sharper art and the expressions."
- Full decision record and the approved v4 render command: `references/approved-v4-recipe.md`.
- **Not the same as** the realistic Digital Twin route (`references/digital-twin-cinema-and-presets.md`: MuseTalk 1.5, Ditto, LivePortrait + MediaPipe) or the pixel companion pixel companion (`skills/brand-overlay-loader/SKILL.md`). Do not swap the anime avatar onto those routes without the owner asking.
- Output is 60 fps by design (the owner asked for "more animated and less choppy"). When placed inside a 30 fps mode composition, conform it at the composition stage; keep the 60 fps master.

## Locked character archive
The approved anime presenter package (v4final2, locked 2026-12-14; transparent masters) with its rebuild-and-verify scripts, gates, MANIFEST and PROVENANCE is in [<brand-overlay>/characters/<anime-presenter>](../../<brand-overlay>/characters/<anime-presenter>). Binaries: download this zip [anime-presenter-avatar-v4final2-2026-12-14-1820.zip](https://drive.google.com/file/d/1aHXNZTIHwHVh8cEnTLR5ndHYaoSBHl4G/view) (private Drive, owner account only), verify the sha256 `e61ae6e9f565a86c7ad54081ff75ff085b075f4d35f3fa095f4f7c0528148aaf`, unzip, run rebuild.sh (see that README).

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
