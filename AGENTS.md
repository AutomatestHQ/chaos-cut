# AGENTS.md - Autonomous Agent Operating Contract (ChaosCut by Automatest, `v4.0.0`)

Setup on a new machine: [docs/setup/INSTALL.md](docs/setup/INSTALL.md); check with `python3 scripts/setup/doctor.py`. A new import or external tool must be declared in `docs/setup/dependencies.json` (or `models.lock.json` for models and fonts), or `tests/test_setup_selfcontained.py` fails.

**Hard rule (owner pt97u): no replacing a verified pin without a passing A/B.** A different library, model, tool, font or version may replace a verified entry in the locks (docs/setup/dependencies.json, docs/setup/models.lock.json, skill-local models.lock.json, requirements pin files) only with a passing record in docs/setup/ab-records/ (blind perceptual A/B judged by the owner for audio/visual outputs; benchmark or regression for the rest; security patches only with a named CVE exemption). Every lock entry carries verified_at, verified_by, verified_on and evidence. Details: docs/setup/DEPENDENCY-POLICY.md; check: python3 scripts/setup/check_ab_policy.py.

**Working model (read first):** [references/house/agent-working-model.md](references/house/agent-working-model.md) and mandatory production loop [skills/iterative-production-loop/SKILL.md](skills/iterative-production-loop/SKILL.md) (`shared/scripts/production_loop.py`).

## 1. Repository Architecture

**ChaosCut** (by **[Automatest](https://www.automatest.org/)**, package `video-producer` `v4.0.0`) dispatches from the Level 0 root router [`SKILL.md`](SKILL.md) across the primary Drive-driven Automatest workflow and the 3 modular Remotion/studio modes backed by shared hardware-safe Python controllers and ffmpeg:

- **Primary Automatest Drive entrypoints (Owner Decision 2026-12-15):**
  - Voiceover (`"generate a voiceover using my voice to this script"`): Load `skills/brand-overlay-loader/SKILL.md` (English only, Chatterbox Nano + real ref `c09.wav`, workstation via `gpusched`, uploads to new private Drive folder).
  - Video (`"produce that voiceover into an Automatest video"` / `"produce this Automatest video"` + Drive folder, `16:9`, `1920x1080`, `60 fps`, including horizontal Automatest Shorts): Load `skills/brand-overlay-loader/SKILL.md` (locked ChaosEngine launch formula in `<episode-workspace>` and `skills/brand-overlay-loader/SKILL.md`).
- **Modular 3-mode Remotion/studio tree (9:16 vertical Shorts & 16:9 30 fps lectures):**
  1. **`retro-shorts` (`9:16`, `1080x1920`, `30 fps`):** Load `skills/shorts-producer/SKILL.md` + `skills/brand-overlay-loader/SKILL.md`.
  2. **`automatest-shorts` (`9:16`, `1080x1920`, `30 fps`, explicit vertical only):** Load `skills/shorts-producer/SKILL.md` + `skills/brand-overlay-loader/SKILL.md`.
  3. **`automatest-training` (`16:9`, `1920x1080`, `30 fps`):** Load `skills/brand-overlay-loader/SKILL.md`.

## 2. Non-Negotiable Hardware, Licensing & Brand Guardrails

- **Peak VRAM Budget:** Every GPU pass must run sequentially and exit cleanly within `<= 4.8 GB` peak VRAM on a 6 GB RTX 3060 Linux Mint workstation.
- **Commercial SPDX Firewall:** Zero `InsightFace buffalo_l`, `Wav2Lip`, `V-Express`, `GFPGAN`, `CodeFormer`, `RMBG-1.4/2.0`, `RVM`, `LBM`, `RelightVid`, `UniRelight`, `FLUX.1-dev`, or `Ultralytics YOLO`. Always use `mediapipe_insightface_swap.py` (`Apache-2.0` CPU) for face landmarks and `Lanczos` only on real presenter faces (`cards/aspects/upscaling-resize.md`, never `Real-ESRGAN`/`GFPGAN`/`CodeFormer` on real faces; anime art uses dataset-clean `libplacebo` Vulkan `ewa_lanczos4sharpest` via `skills/anime-art-upscale-x4`, while stock `Real-ESRGAN` weights are opt-in archival repro only due to `DIV2K`/`Flickr2K`/`OST` taint).
- **Standing Anime & Cartoon Character Standard (Owner Decision 2026-12-11):** For ALL animated videos and anime or cartoon characters, neural lip-sync (`Ditto`, `LivePortrait`, `MuseTalk`, `Wav2Lip`, `SadTalker`) is **strictly forbidden** ("the lipsync is really poor"). Instead, generate **60 fps real anime frames** via `skills/anime-portrait-talking-rig` (dataset-clean `libplacebo` Vulkan `ewa_lanczos4sharpest` x4 supersample sampled down via `INTER_AREA`, clean-lip plate & layer split, parametric 4x-supersampled drawn mouth set A-H/X, jaw warp, blinks/glances/glints, 60 fps critically damped tilt/nod/hair springs with `yaw = 0`), synchronized frame-by-frame using Rhubarb Lip Sync (`MIT`) + `float32` word timings + speech-energy gating and verified by `qa.py` sync-lag plots and 2x mouth crops. O12 resolved (owner 2026-12-12): for anime characters the rule is NO neural/AI lip-sync. Instead they get full 60fps high-quality frame animation whose mouth shapes match the words.
- **Anime Character Resource Package (Owner Decisions 2026-12-12):** for Automatest and school or course projects only (never retro channel videos, house key anime.scope), when asked to "use an anime character", follow `skills/anime-character-package/SKILL.md` (spec `references/SPEC.md`): layered package with 8 drawn mouth shapes in three sets, a manifest with a provenance record per layer, `validate_anime_package.py`, `build_anime_timeline.py` + `check_anime_timeline.py`, then render at 60 fps through **fframes, which renders the character rig only and never any text**; captions and text cards stay on Remotion or cairo and are composited on top (build notes `references/FFRAMES-BUILD.md`). Art comes from AI image tools with the owner approving the sheet (primary) or a human artist (secondary). Live2D automatic audio-to-mouth (CRI LipSync) is an open owner decision: pending, not used. Never present a render as final; never publish without the owner's explicit yes.
- **Voiceover then video (Owner Decision 2026-12-15):** "generate a voiceover using my voice to this script" runs `skills/brand-overlay-loader/SKILL.md` (English clone from his real reference only, workstation GPU via gpusched, upload to a new private Drive folder); "produce that voiceover into an Automatest video" runs `skills/brand-overlay-loader/SKILL.md` and uploads the video, thumbnail, YouTube metadata file and English plus Arabic (Egypt) subtitles to that same folder. Nothing is published without his explicit yes.
- **"Produce this Automatest video" (Owner Decision 2026-12-15):** given a Google Drive folder, follow `skills/brand-overlay-loader/SKILL.md` exactly. It detects the mode (audio + transcript = locked anime presenter; a video = that footage as presenter plus the small anime presenter) and reproduces the approved ChaosEngine launch formula recorded in `<episode-workspace>` (the reference is `chaosengine-launch-205s-unmarked.mp4`; the later `ChaosEngine-Launch-Video-Final-1080p60.mp4` was rejected). It applies to Automatest Shorts too, in horizontal 16:9 form. Subagents run headed, and delivery goes to a new private Drive folder.
- **Locked anime presenter presenter (Owner Decision 2026-12-14):** Automatest launch and teaching videos (`skills/brand-overlay-loader/SKILL.md`) use the locked layered package `<brand-overlay>/characters/<anime-presenter>`. It uses whole drawn mouth swaps and one rigid head transform: **no warp of any kind** (not even the jaw warp) and no neural lip-sync, at 60 fps. Every render must pass `check_nowarp.py`, `check_ghost.py`, `check_edges.py` (incl. beige-in-hair), `check_transparency.py` and, for delivered alpha masters, `check_master_alpha.py` (transparent masters: straight RGBA, ProRes 4444 / FFV1 RGBA / PNG sequence), and a package change must rebuild byte-for-byte to new locked hashes with the owner's yes. No visible "Created with Grok" credit (owner decision 2026-12-14 18:40): instead, apply the optional hidden provenance stamp once at delivery (`skills/publish-gate/scripts/hidden_markers.py stamp`: C2PA manifest with trainedAlgorithmicMedia and the original Grok Imagine JPEG as ingredient, container metadata, invisible watermark on the first and last ~2 s only); per owner decision 2026-12-15 09:52, it is not a gate and has no thresholds.
- **Ambient Animated Background Package (Owner Decisions 2026-12-12):** for retro, Automatest and school or course projects (retro added by owner request pt87u, house key ambient.scope; anime characters stay excluded from retro), when a still background should be alive, or when the matted retro presenter is placed on a background that must be alive (birds, fire flicker, smoke, foliage, dust, clouds, water, parallax, camera drift), follow `skills/ambient-background-package/SKILL.md` (spec `references/SPEC.md`): depth plates (sky, far, mid, near, fx) plus sprites, a loop of seamless 60 fps motion, a manifest with provenance per asset, `validate_ambient_package.py --qa`, `build_ambient_timeline.py`, then render through **fframes, which never renders text** (captions and text cards are composited on top by Remotion or cairo) and gate the render with `check_ambient_render.py` (no static seconds, loop seam, WCAG 2.3.1 flash limits). Motion stays subtle, random and away from the character and captions. Art comes from AI image tools approved by the owner. Never present a render as final; never publish without the owner's explicit yes.
- **Verbatim Spoken Subtitle & Lip-Sync Fidelity (Owner Decision 2026-12-11):** Subtitles (`ActivePillCaption` / captions) and lip-sync `dialog.txt` MUST match what the characters actually speak in the audio rather than blindly following a written script when live delivery differs, and word timestamps must be verified against speech energy (zero collapsed `0.000s` spans or silent-gap drift).
- **Mentioned-Only Logo Firewall:** Run `python3 shared/scripts/video_producer_ctl.py audit-logos` on every beat. Third-party tool, vendor, IDE, framework, and console logos are strictly forbidden unless explicitly spoken aloud in that exact beat.
- **Single-Span `<bdi>` Mixed-Script Typography:** Run `python3 shared/scripts/video_producer_ctl.py validate-bidi` on every mixed Arabic/English caption to guarantee `<= 1px` (`0px`) baseline alignment, real `U+0020` space padding around `<bdi>`, and Arabic-word line starts.
- **Secret Hygiene:** Never stage `*secret*.json`, `*oauth*.json`, `.env*`, or personal access tokens into Git history.
- **Speaker Denoise & Locked-Weight Auto-Fetch:** Prefer 4-zone `FastDVDnet` (`skills/temporal-denoise/scripts/character_video_denoise.py` / `skills/selfie-cam-restore/SKILL.md`) over legacy `fftdnoiz` on speaker A-roll (`cards/aspects/denoise.md`; `RVRT` stays `--experimental-ab`). Runtime scripts ensure missing `docs/setup/models.lock.json` weights (including `fastdvdnet`, `birefnet`, `vitmatte-small`) auto-fetch via `shared/scripts/model_autofetch.py` (`python3 scripts/setup/fetch_models.py --only <id>`, SHA-256 verified); set `CHAOSCUT_NO_AUTO_FETCH=1` for offline/test opt-out. Production fails fast without silent CPU `dis-wiener` fallback (explicit `--allow-cpu-fallback`, `CHAOSCUT_ALLOW_CPU_TESTS=1`, `CHAOSCUT_STRICT_GPU=0`, `--device cpu`, or `--backend dis-wiener` only for tests/overrides).
- **FFmpeg Loop & Multi-Input Filter Guard:** Never pair `-loop 1` / `-stream_loop -1` with multi-input FFmpeg filters (`maskedmerge`, `overlay`, `alphamerge`, `blend`, `xfade`, `hstack`, `vstack`, `xstack`, `concat`) without `shortest=1:eof_action=endall`, explicit `-t`/`-frames:v`, and a bounded wall-clock `timeout` (output-level `-shortest` alone causes infinite loops). Use `shared/scripts/ffmpeg_safe.py` (`run_ffmpeg_safe`, `apply_masked_still`) instead of raw ad-hoc `maskedmerge` commands (`cards/aspects/encoding-delivery.md`).

## 3. Verification Gate

Before committing changes, run:

```bash
python3 -m unittest discover -s tests -v
bash -n shared/scripts/*.sh
```

<!-- BEGIN shorts-director-field-skills (added by Shorts Director; additive) -->
## 4. Field-tested stage skills

`skills/brand-video-pipeline` and 20 sibling single-purpose stage skills (brand kit, voice, mastering, edit conform, matting, framing, captions, B-roll, licences log, retro BGM/SFX/mix, Remotion, cold open, ending freeze, end card, QA gate, review triage, Drive delivery, publish preflight) carry scripts and templates. Their tests: `python3 -m unittest tests.test_omg_field_skills`.
YouTube/social publishing, uploading or posting needs the owner's explicit yes naming channel and final text (standing Drive delivery under Owner Directive #2 is covered in §6).
<!-- END shorts-director-field-skills -->

<!-- BEGIN shorts-director-camera-fx (added by Shorts Director; additive) -->
## 5. Camera moves and the pixel transformation intro

Zoom in or out, push, pull, punch-in, angle cuts, slide and shake: `skills/camera-moves` (rigid motion only, zoom and upscale caps, eye line and headroom kept; card `cards/aspects/camera-moves.md`). The Control v4 pixel transformation intro (stepped 8-bit dissolve that never covers the face, typed title card, sprite pop, reverse dissolve): `skills/pixel-transform-intro` (card `cards/aspects/pixel-transform-intro.md`). Both carry a `qa.yaml`. Tests: `python3 -m unittest tests.test_camera_fx`.
<!-- END shorts-director-camera-fx -->


<!-- BEGIN shorts-director-publish-gate (added by Shorts Director; additive) -->
## 6. Publish gate

Before a final render goes to Drive, gets the "(Done) " prefix, or is uploaded Private: `skills/publish-gate` (rights and publisher policy, `made_for_kids` defaults `"no"` for retro/Automatest while `publish_gate.py` still requires an explicit dated owner record and keeps unknown channels fail-closed [Owner Directive #1], ad/originality checks, invisible AI provenance only, review-first dubbing, whole-video flash screen, Arabic/English SRT sidecars). After `qa_gate.sh` and `pre-delivery` pass, immediately upload deliverables + debug traces to Drive and apply the idempotent "(Done) " prefix, recording `standing_directive: "owner-directive-2"` + `renamed_on` or `owner_yes` (Owner Directive #2, 2026-12-18); the gate itself never uploads/renames/publishes, and YouTube upload/publish/schedule of any visibility requires the owner's explicit yes. Tests: `python3 -m unittest tests.test_publish_gate`.
<!-- END shorts-director-publish-gate -->

<!-- BEGIN shorts-director-earshot-sfx (added by Shorts Director; additive) -->
## 6b. Realistic sound effects

Realistic foley, UI, whoosh and impact sounds (course, Automatest, tutorial videos, or one retro accent; 8-bit `retro-sfx-synth` stays the retro default): `skills/earshot-sfx` (pinned earshot install, render + check + licence row, loudness handled by the final master). Install: `bash skills/earshot-sfx/scripts/install_earshot.sh`. Tests: `python3 -m unittest tests.test_earshot_sfx`.
<!-- END shorts-director-earshot-sfx -->

<!-- BEGIN course-producer-voice-narration (added by Course Producer; additive) -->
## 6c. Script and audio in the owner's voice

Prompt shape: "draft a script in my voice and speaking style announcing X, then generate the audio with my approved voice clone". Write the script with `skills/brand-overlay-loader/SKILL.md` (includes the mandatory "needs the owner to confirm" list), then render it ON THE GPU WORKSTATION with `skills/brand-overlay-loader/SKILL.md` (`shared/scripts/narration_render/README.md` has the prerequisites and the exact command sequence; start with `--dry-run`). Approved chain only (Chatterbox Nano, his real reference, DeepFilterNet3, house loudness); his ear decides; llama-coder stays off; the reference clip, weights and venvs never go into git or the cloud (`skills/brand-overlay-loader/SKILL.md`). Never publish or upload without his explicit yes. Tests: `python3 -m unittest tests.test_narration_render`.
<!-- END course-producer-voice-narration -->

## 7. Learning retrospective and owner asks

- Every video ends with `skills/video-retrospective` (final stage gate `retro-filed`): what worked and failed, owner feedback and A/B picks, QA misses turned into new checks, time and cost per stage, each lesson as a diff to its single owner card, skill or house key, provisional limits promoted after two real uses, the dated lessons log and the metrics trend. Reusable studio/video lessons live canonically in `the upstream repository`; portable cross-repo harness and design lessons route to `AutomatestHQ/chaos-engine` via a `ChaosEngine/*` PR (`upstream_pr`).
- The bot runs every check it can itself.
- The owner is asked only for two-option A/B picks on judgments that need his eye. More candidates go head to head in successive two-way rounds.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](references/house/standard-way-of-working.md). How agents work on this repo (compute host, review, slices): [references/house/agent-working-model.md](references/house/agent-working-model.md). House numbers: [shared/house-standards.json](shared/house-standards.json).
