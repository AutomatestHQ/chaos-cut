# brand-video-pipeline - Detailed Specification

# Brand video pipeline (stage order and gates)

> **Rules and numbers live in the aspect card** [`cards/aspects/qa-gate.md`](../../../cards/aspects/qa-gate.md) (REVAMP card restructure, 2026-12-11). This page keeps the scripts, templates and field lessons for that aspect; where it differs from the card, the card and `shared/house-standards.json` win.

## Use when
- You start a new Short and need the order of stages, the gates and the hand-off format.
- You need to know which skill does a given stage.

## Do not use when
- You do one stage: open that stage's skill (table below).
- You need to fill the brand kit: use `brand-kit-manifest`.
- You need to conform the A-roll edit: use `aroll-edit-conform`.
- You are looking for the repo-wide skill router: this page is not it; use the repo router once it exists.

A proven pipeline for a 1080x1920, 30 fps, ~20-60 s voice-led Short, built once for a gaming channel (example only: "the retro gaming channel", Half-Life Short, 23.4 s) and made brand-agnostic here. You supply a **brand kit**; every stage reads it. Nothing in these skills is tied to one brand, language or character.

`VP` = your checkout of this repo (`the upstream repository`), e.g. `export VP=~/src/video-producer`. Scripts live at `$VP/skills/<slug>/scripts/` (run them from your episode/project root, not from there). Run `bash $VP/skills/brand-video-pipeline/scripts/check_env.sh .` first.

## Gates that sit above every stage (do not skip)
1. **Entry/think-first.** In a checkout with `.chaos-engine/`, run `python3 .chaos-engine/tool.py entry --full` (skill `chaosengine-bot-entry`). Before anything external, pass `think-first` (Coach: `coach-think-first`).
2. **No publish/upload/post to any platform or channel without the owner's explicit yes that names the channel and the final text.** Default visibility **unlisted**. Gate = `publish-preflight` (Coach: `coach-publish-preflight`). Private Drive hand-off of a draft is not a publish; a public link is shared only when the owner asked for it.
3. **Cloud spend** (HeyGen, paid APIs, GPU rental) needs an explicit yes with the amount/credit use. Local work is the default.
4. **Shared GPU machines** (the owner's workstation): only with approval for a named job; `llama-coder.service` is disabled by default per Owner Decision #7 Option A (manual on-demand only, never assumed resident), so leave it stopped unless the owner explicitly asks to restore an active on-demand session. See `workstation-gpu-session` and `gpu-job-on-shared-workstation`. CPU paths below are enough for a Short.
5. **Deletes** go through the harness delete guard (`python3 .chaos-engine/tool.py delete-check ...`). Owner codes count only when the owner pastes them. Never `git add -A`, never add a remote or push unless asked.
6. **Disk is scarce.** Keep kept files out of `dist/ build/ out/ coverage/ target/`, dot-cache folders and `/tmp`; logs in `.chaos-engine-state/logs/`; list intermediates (raw renders) for later owner-approved cleanup instead of piling them up.
7. **Rights.** Short transformative B-roll only + log it; royalty-free or self-synthesised music; check tool licences (Remotion: free only for teams of up to 3 people - ask the owner to confirm the brand qualifies before the first render you ship).
8. **Never put tokens/passwords in chat, files or logs.** Drive/YouTube sign-ins that need the owner go through the sign-in skill.

## Stage order (each stage = a skill; outputs feed the next)
| # | Stage | Skill | Output |
|---|---|---|---|
| 0 | Brief, script, storyboard (beats, layout, emphasis keys, SFX cues), EDL | this skill; brand kit: `brand-kit-manifest` | `data/storyboard.json`, `data/edl.json`, spec note |
| 1 | Voice cleanup | `voice-cleanup-loudness` (`voice_chain.sh --studio` / `podcast_voice_isolator.py --studio-dereverb` on echoey phone takes) | `audio/voice_clean.wav` |
| 2 | Edit conform (cuts, speed-ups) | `aroll-edit-conform` | `aroll_edit.mp4`, `voice_edit.wav` |
| 3 | Presenter matting over brand background (optional "studio path") | `presenter-matting` | `aroll_studio.mp4`, matte |
| 4 | Word timestamps, Drive-script sync, onset snap, remap, captions data | `word-captions-arabic-english` (`--script`, `--script-sync`) | `data/words.json` (edited timeline) |
| 5 | B-roll sourcing | `broll-fair-use-sourcing` (`--check-hud`); licences log: `asset-licences-log` | `broll/*.mp4`, `notes/licences.md` |
| 6 | BGM, SFX, mix under the voice | `retro-bgm-sfx`, `retro-sfx-synth`, `bgm-vocal-pocket-mix`, `shared/scripts/generate_cybernetic_zen_bgm.py` | `audio/bgm.wav`, `bgm_short_pocket_48k.wav`, `bgm_full_pocket_48k.wav`, `audio/sfx/*`, `work/mix_clean_master.wav` |
| 7 | Remotion 3-layer composition, render, pixel-format fix | `remotion-vertical-short` (`--layered` / `--subtitles-only` / `--audio-remux`); framing: `presenter-framing-vertical`; cold open: `short-cold-open`; ending freeze: `short-ending-freeze`; end card: `end-card-stinger`; master: `loudness-mastering` | `renders/<name>_final.mp4` |
| 8 | QA pack + gate (iterate until clean) | `video-qa-gate` | `renders/qa_final/` |
| 8b | Outside/independent review of a draft: verify, log, apply | `external-review-triage` | `review_findings_log.md`, next draft |
| 9 | Delivery: Drive folder + link | `video-delivery-drive-and-publish`; publish metadata + preflight: `publish-metadata-preflight` | link + metadata, **owner yes before publishing** |
Related existing skills (do not duplicate): `video-production`, `shorts-clipping`, `captions-subtitles`, `voice-qc`, `remotion-ffmpeg`, `thumbnails`, `social-posting`, `voice-cloning`, `digital-avatar`.

## Rules of thumb that held up
- **Iterate on drafts, show QA frames before the final render.** Draft (v1) -> QA pack -> fix -> final -> QA pack again. Three draft renders were normal.
- **Opener:** default for a presenter Short is a **cold open at least 3 s (house key cold_open.min_s) with no voice** (readable title, then a short cross-zoom into the presenter; no checkerboard wipe, no repeat title); the voice-first variant opens with a title slam at frame 0 and a shortened greeting. **When a cold open replaces a voice-first hook, undo the hook workarounds:** a greeting crushed ~3x by `atempo` to fit under a title slam can usually run at about 1.4x (or natural speed). Flag the new pace for a human listen. Layout/visual change every 1.8-2.5 s; trailing silence < 0.12 s. Details: `remotion-vertical-short`.
- **Presenter framing:** measure the face band **per take and per layout** (210-860 is only a chest-up default); nothing over that band; callouts in a dock below it, or in the headroom above the hair when the chin reaches the captions; never crop the head more than the camera did; mascot only on B-roll and comedy beats. Details and templates: `remotion-vertical-short`; proof on the measured face-guide sheet: `video-qa-gate`.
- **Verify before fixing.** Claims from an owner, a parent agent, a person or an AI video reviewer are evidence only after you checked real frames/measurements (an AI review can hallucinate a "camera-off" or a font). Log confirmed/rejected: `external-review-triage`.
- **Inputs from the owner:** owner attachments are not readable by subagents; copy them into the project (e.g. `inputs/`, unzip into `work/<scratch>/`, never `/tmp`) before delegating.
- **One render at a time**; encode via `cards/aspects/encoding-delivery.md` (`house key encode.final`, `yuv420p`); loudness judged per section on the final file (`loudness-mastering`).
- **Cybernetic Zen BGM CLI & two-pass linear mastering:** Generate offline Cybernetic Zen BGM stems with the live CLI contract `python3 shared/scripts/generate_cybernetic_zen_bgm.py --out-dir <DIR> --archetype <crystalline-pipeline|neural-breath|zero-flake-sanctuary|architects-horizon> --short-duration-s <S> --full-duration-s <S> --skip-mp4` (never use `--out` or `--duration` flags). The script runs two-pass linear `ebur128` gain + oversampled limiter (+ Pass 3 verification) to emit `bgm_short_pocket_48k.wav` (at `bgm.under_voice_lufs`) and `bgm_full_pocket_48k.wav` (at `bgm.long_dialogue.bgm_stem_lufs`). Master the final mixed voice+BGM track with two-pass linear `loudnorm` (or `master_linear.sh` when `normalization_type=dynamic`) targeting `-14.0 LUFS (house key loudness.integrated_lufs)` and `-1.5 dBTP (house key loudness.true_peak_max_dbtp)`.
- **Burned-in captions & `.srt` sidecar guardrails:** Never silently truncate burned-in captions with `[:2]`; use proportional sentence/clause chunking (`skills/publish-gate/scripts/srtlib.py` `chunk_caption_two_lines`) so every spoken word fits cleanly in `<= 2` lines with zero dropped words. When phonetic TTS input text spaces approved-script acronyms (e.g. `C H B 1`, `E S 2 5 6`, `A G dash U I`), restore canonical display acronyms (`CHB1`, `ES256`, `AG-UI`) in both burned-in captions and `.srt` sidecars (`srtlib.normalize_display_acronyms`, wired into `export_sidecar_srt.py`, matching `captions.text_source` script spelling restoration while keeping verbatim ad-libbed presenter speech intact).
- **Live-UI header & device-chrome clearance:** Never draw synthetic phone camera-notch dots overlapping Android `TopAppBar` titles, and never stack redundant corner badges over live app headers when a top chapter rail already displays the chapter.
- **End card goes AFTER the last voice/video frame** (extra 1.8 s, own SFX, BGM fades out, **no captions, no presenter audio**). Never put the full brand intro at 0:00.
- Keep **raw** data (ASR tokens) separate from **normalised** data; log every deviation from the approved script and say it in the hand-off.
- Be honest in the hand-off about what is unproven (e.g. caption sync of un-snapped words, listening not done, licence unconfirmed).
- Keep a `notes/production-notes.md` with the rebuild order, measured numbers and a list of leftover intermediates (`notes/cleanup-list.txt`; delete only through the delete guard). Keep a consolidated lessons file per episode and fold the generic ones into these skills.

## Rebuild order (typical commands, run from project root)
```bash
S=$VP/skills
bash $S/brand-video-pipeline/scripts/check_env.sh .
python3 $S/voice-cleanup-loudness/scripts/demucs_vocals.py audio/voice_raw.wav audio/voice_demucs.wav   # then loudnorm: voice_chain.sh
python3 $S/aroll-edit-conform/scripts/build_edit.py --edl data/edl.json --video inputs/take.mp4 --voice audio/voice_clean.wav \
  --out-video remotion/public/aroll/aroll_edit.mp4 --out-voice remotion/public/audio/voice_edit.wav
# Speaker A-roll denoise (preferred over legacy fftdnoiz): 4-zone FastDVDnet via character_video_denoise.py / selfie-cam-restore (missing models.lock.json#fastdvdnet weights auto-fetch via scripts/setup/fetch_models.py --only fastdvdnet unless CHAOSCUT_NO_AUTO_FETCH=1).
# Presenter matting, DEFAULT route (commercial-safe): BEN2/BiRefNet + ViTMatte via `shared/scripts/stream_matte.py` (auto-fetches missing locked weights unless CHAOSCUT_NO_AUTO_FETCH=1), see presenter-matting.
# If the matting models are unavailable use the zero-ML framing path. RobustVideoMatting (GPL-3.0) is BLOCKED by owner decision (2026-12-11); do not use it.
mkdir -p work/frames_raw && ffmpeg -i remotion/public/aroll/aroll_edit.mp4 work/frames_raw/f_%05d.png   # then stream_matte.py (BiRefNet + ViTMatte) -> RGBA plate
python3 $S/word-captions-arabic-english/scripts/transcribe_words.py audio/voice_clean.wav data/words.raw.json
# normalise -> onset_snap.py -> remap_timeline.py -> remotion/public/data/words.json
bash $S/remotion-vertical-short/scripts/render_short.sh Short renders/x_raw.mp4 renders/x_final.mp4 renders/qa_final/ebur128.txt
bash $S/video-qa-gate/scripts/qa_gate.sh renders/x_final.mp4 && bash $S/video-qa-gate/scripts/qa_sheets.sh renders/x_final.mp4 renders/qa_final
```

## Hand-off message to the owner (short)
What changed vs the brief, measured numbers (duration, LUFS/TP, snap stats), QA pack path, open risks (listen check, licences, script deviations), the Drive link if asked, and the exact wording you would publish with - then wait for a yes.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../../shared/house-standards.json).

## Fair comparison pilots, truthful claims, and parking a video
- **Fair comparison pilot gate:** Before filming a "with vs without X" comparison video, run the pilot first on the same rig: same prompt, same model and effort, isolated home directory per run, frozen acceptance checks, at least 3 runs per arm, arms interleaved or started together after any installer step, with wall-time/turn/timeout caps and start times recorded. Report every run including misses; never round in your own favour. If the pilot goes against the claim, fix the underlying work and park the video instead of filming around it. Store pilot evidence in a durable location (committed path, release asset, or issue attachment).
- **Truthful claims table:** Recompute every on-screen number from a saved source (`git`, `gh`, test run, or cited public figure) at recording time and display its exact value and date range (never rounded up, never "10x"; cut anything that cannot be recomputed). Keep a claims table (claim, source file, commit SHA or saved command output; target 0 untraced claims). Product/UI demos use real screen recordings with logged command and commit SHA in a throwaway scratch project - no faked UI. Record the `sha256` of any official brand logo used, and log the video framework's SPDX licence and terms.
- **Parking a video:** Parked is paused, not cancelled. Close the upstream tracking issue as not planned with a comment (why parked, what comes first, where tracked), keep a private parked record (findings, options considered, resume condition), never delete assets or notes, and remind the owner when they next ask what to work on.
