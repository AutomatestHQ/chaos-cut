---
name: remotion-vertical-short
description: >-
  Use when building and rendering a 1080x1920 Remotion Short from conformed A-roll, B-roll, captions and audio: project setup, brand-kit-driven composition structure, safe zones, render (house encode.final, one at a time, timeout retry) and the pixel-format fix.
---

# Remotion vertical Short: setup, composition and render

> **Rules and numbers live in the aspect card** [`cards/aspects/encoding-delivery.md`](../../cards/aspects/encoding-delivery.md) (REVAMP card restructure, 2026-12-11). This page keeps the scripts, templates and field lessons for that aspect; where it differs from the card, the card and `shared/house-standards.json` win.

## Use when
- You start a Remotion project for a vertical Short or lay out its shots and timeline.
- You render a draft or final and must fix pixel format and encode settings.

## Do not use when
- You decide presenter crop, face zone, callout dock or headroom: use `presenter-framing-vertical`.
- You build the opening title before the voice: use `short-cold-open`.
- You find the last clean frame before the presenter looks down: use `short-ending-freeze`.
- You build the end card / outro plate: use `end-card-stinger`.
- You master loudness: use `loudness-mastering`. You check the result: use `video-qa-gate`.

Inputs: brand kit (`remotion/public/brand/brand-kit.json`), conformed A-roll + voice (`aroll_edit.mp4` / `aroll_studio.mp4`, `voice_edit.wav`), `words.json` (edited timeline), B-roll clips, BGM, SFX, storyboard. Output: `renders/<name>_final.mp4` (1080x1920, 30 fps, yuv420p, AAC 48 kHz, -14 LUFS (house key loudness.integrated_lufs)).
Related existing skill: `remotion-ffmpeg` (box facts, loudness). Read the Remotion licence note below first.

## Files
Templates (copy, do not edit in place): `templates/` in this folder: theme, fonts, PhraseCaption, PixelCharacter, Short, Root, index, package.json, tsconfig, remotion.config. Framing/cold-open/end-card templates live with their skills: `presenter-framing-vertical/templates/` (PresenterFrame, CalloutDock), `short-cold-open/templates/ColdOpen.tsx`, `end-card-stinger/` (EndCard.tsx, `key_stinger.sh`). Scripts here: `scripts/render_short.sh`.

## Licence check (before the first shipped render)
Remotion is free for individuals and companies of **up to 3 people**; larger companies need a company licence. Ask the owner to confirm the brand qualifies; record the answer in `notes/licences.md` and `brand-kit.rights.remotionLicenceConfirmed`. Drafts for review may be rendered meanwhile; say the licence is unconfirmed.

## Step 1 - project setup (by hand; no third-party skill installers)
```bash
mkdir -p remotion/src remotion/public/{aroll,audio/sfx,broll,brand,data,fonts,assets}
cp $VP/skills/remotion-vertical-short/templates/{package.json,tsconfig.json,remotion.config.ts} remotion/
cp $VP/skills/remotion-vertical-short/templates/*.ts{,x} remotion/src/ ; rm remotion/src/remotion.config.ts  # config lives in remotion/
cp $VP/skills/presenter-framing-vertical/templates/*.tsx $VP/skills/short-cold-open/templates/ColdOpen.tsx $VP/skills/end-card-stinger/templates/EndCard.tsx remotion/src/   # templates owned by the sibling skills
cd remotion && npm install      # pins remotion 4.0.550, react 19.3.1, typescript 7.0.2 (tsconfig types: [node])
cp $VP/skills/remotion-vertical-short/templates/storyboard.example.json remotion/public/data/storyboard.json   # the timeline as data (shots, callouts, mascot, SFX)
```
(`npx create-video`, `npx skills add ...` and similar installers were deliberately skipped: they are third-party and once caused harness drift. The manual setup above is complete.)
Fonts: copy the OFL font files into `public/fonts/` with their licence texts; list them in `brand-kit.fonts.files`. `ensureFonts()` blocks rendering until they load.
Chrome: use the system Chrome (`--browser-executable`); `render_short.sh` finds it.

## Step 2 - prove Arabic/font shaping first (cheap)
Add a tiny `CaptionTest` composition (1080x600, 1 frame) with the real Arabic strings, an inline Latin term, and a reference fallback line; `npx remotion still src/index.ts CaptionTest <scratch>/caption_test.png`, then zoom. Joined letters and a shared baseline, or change the font. Riskiest assumption of the whole build - test it before anything else.

## Step 3 - composition structure (`Short.tsx`)
- **One geometry source.** `Short.tsx` reads `public/data/storyboard.json`; every caption, sprite and callout box comes from `layout.ts` (`captionLayoutForChunk` keeps phrases at the split seam during split B-roll shots so gameplay stays unobstructed, and `calloutBox(..., s.layout)` adapts split callout docks cleanly above it). `render_short.sh` runs `export_overlays.ts` on the same files (`FINAL.overlays.json`, `.captions.json`, `.plan.json`) and renders a third pass with props `{"pass":"alpha"}` (each presenter shot drawn from its matte `alpha` with the same PresenterFrame placement) = the presenter alpha in final-frame coordinates. Without these the Shorts gate fails face keep-out, split headroom, `split_caption_seam`, `no_static_plate` and plan. Give every presenter shot its `alpha` (the matte of the same take, same frames).
- **Animated studio backdrops and motion beats:** keep every backdrop moving gently (`AnimatedStudioBg.tsx`, CRT shimmer, distant corner glows, drifting motes, and an animated split energy divider seam in `Short.tsx`), and use frameless radial-vignette typography in `ColdOpen` and `EndCard`.
- **Timeline** = `SPEECH_FRAMES` (voice/A-roll length from `build_edit.py` "expected total" x fps) + `OUTRO_FRAMES` (54 = 1.8 s end card). The end card starts only **after** the last voice/video frame; captions mounted for speech only; BGM fades out over the last 24 frames; end-card SFX at its first frame.
- **SHOTS** list `{from, to, render, pixel?, hud?}` in seconds on the edited timeline; switch layout every 1.8-2.5 s. Layout kit used: full-bleed A-roll + title slam (hook), 60/40 split (A-roll over B-roll/art), CRT/bezel-framed A-roll with 1.08-1.20x punch-ins, full-screen B-roll + mascot + HUD bar, ARoll with `trimBefore={startFrame}` so picture stays in sync with the voice track.
- **Opener:** a presenter Short opens with the **cold open** below (no voice, readable title). Voice-first variant (no cold open): title slam at frame 0 (scale 2.2->1 spring, 6-frame shake, 3-frame white flash) + chime, and speed up a slow greeting in the edit.
- **Emphasis colours** from the storyboard key (`hot/bad/good/info`) via the kit; HUD pieces (dialogue box, waveform shatter, toggle, achievement banner) are small React components with springs; a 3-frame micro-shake on the beat that needs impact; **hard-mute BGM for 0.25 s** on a dramatic beat via the `DUCK` windows.
- **Audio:** `<Audio>` voice (volume 1), BGM = vocal-pocket stem at about -25 LUFS (house key bgm.under_voice_lufs) under the voice (`bgm-vocal-pocket-mix`; raw stem only in the cold open and outro swell, crossfaded), SFX as short `<Sequence layout="none">`.
- Mascot: `PixelCharacter` bottom-left inside the safe box, a state per beat (`assets.character.states`). **Usage rule:** show it on full-screen B-roll and on the presenter's comedy/reaction beats only; never parked beside the real presenter on every shot (reads as two presenters). Keep it ONE persistent sprite track (contiguous segments must not re-pop; a stepped scale reads as a pixel pop) and clear of captions.
- Scanline overlay and hard pixel shadows are cheap style wins; keep `imageRendering: pixelated` for sprites/art.

## Safe zones (hard rule, 1080x1920)
Top 180 px, bottom 420 px, right 144 px belong to the platform UI (`theme.ts` exposes `SAFE_BOX`: x 64..936, y 180..1500). Keep captions, HUD bars, mascot frames, banners inside. Shift art that carries a label (a bezel title, a HUD bar) down/up with `translateY` to clear the top zone. Verify on `qa_sheets.sh` with the red guide, and measure card right edges numerically on the rendered box (not by eye).

## Step 4 - render + conform (modular 3-layer workflow)
First run the fast shift-left full-cue preflight (enabled by default in `render_short.sh`; `--skip-preflight` overrides) before starting a render:
```bash
bash $VP/skills/remotion-vertical-short/scripts/render_short.sh --preflight Short renders/x_raw.mp4 renders/x_final.mp4 renders/qa_final/ebur128_final.txt
```
This runs `preflight_render.py` with a single Remotion bundle + single browser (`remotion_batch_stills.mjs`) across 100% of caption cues, split-beat boundaries, ColdOpen/EndCard micro-clips, and a 2 s peak VBV conform probe.
Tune the mix **before** a video render in uncompressed 24-bit PCM (`build_continuous_audio_bus.py` -> `work/mix_clean_master.wav`), then use the **3-layer decoupled pipeline**:
- **Layer 1 (Clean Textless Base Visual Master):** `CLEAN_RAW` (`{"overlays": false}`, cached via `pass_cache.py`).
- **Layer 2 (Transparent Subtitle/Overlay Alpha Layer):** `{"pass": "overlays"}` (`--layered` or `--subtitles-only` to re-render only captions/overlays in ProRes 4444 `yuva444p10le` and composite via FFmpeg `overlay=0:0` without re-rendering presenter/B-roll).
- **Layer 3 (Independent 24-bit PCM Audio Master Bus):** `--audio-wav work/mix_clean_master.wav` (single-gen AAC encode) or `--audio-remux` (`-c:v copy` remux in ~15 s without touching video frames).
- **Parity-gated `alpha` compositor:** `render_short.sh` synthesizes `ALPHA_RAW` via `alpha_compositor.py` whenever `Short.tsx` and `PresenterFrame.tsx` match canonical template hashes, and falls back to Remotion `pass: "alpha"` automatically if customized.
```bash
bash $VP/skills/remotion-vertical-short/scripts/render_short.sh --layered --reuse-cached-passes --audio-wav work/mix_clean_master.wav Short renders/x_raw.mp4 renders/x_final.mp4 renders/qa_final/ebur128_final.txt
# Subtitle-only tweak (reuses Layer 1 base + Layer 3 audio):
bash $VP/skills/remotion-vertical-short/scripts/render_short.sh --subtitles-only --audio-wav work/mix_clean_master.wav Short renders/x_raw.mp4 renders/x_final.mp4 renders/qa_final/ebur128_final.txt
# Audio-only tweak (zero video re-render):
bash $VP/skills/remotion-vertical-short/scripts/render_short.sh --audio-remux --audio-wav work/mix_clean_master.wav Short renders/x_raw.mp4 renders/x_final.mp4 renders/qa_final/ebur128_final.txt
# MASTER=linear (default in cards/aspects/loudness-mastering.md) or loudnorm_master.sh; targets read from shared/house-standards.json
```
- **Pixel format & final encode:** Remotion's output was `yuvj420p` (full range). `render_short.sh` re-encodes ONCE to `yuv420p` TV-range BT.709 using `house key encode.final` (`cards/aspects/encoding-delivery.md`), then masters (`cards/aspects/loudness-mastering.md`). If loudness lands off, re-run only the last step.
- Intermediates (`x_raw.mp4`, `x.pre.mp4`, ~36 MB each) stay: list them in the notes, delete only through the delete guard.
- `Config.setVideoImageFormat("jpeg")` keeps renders fast; use PNG only for a still that needs exact colour.
- **Encode:** x264 preset/CRF from `house key encode.final`, `yuv420p` TV range (`cards/aspects/encoding-delivery.md`) = ~30–48 MB for ~45 s; CRF 14 gave 73 MB with no visible gain. Judge the loudness/true peak of this final encode.
- **One render at a time** on the shared box (script holds a `flock`); parallel renders crashed Chrome ("target closed"). An OffthreadVideo `delayRender ... not cleared after 28000ms` on a long A-roll is load, not a broken file: the script retries once with `--timeout=120000 --concurrency=2`.
- Render drafts first, the final last (three or four draft renders per Short were normal); log each render to `.chaos-engine-state/logs/render-<tag>.log`. Write each new still/crop to a NEW filename (image viewers cache by path).

## Pitfalls
- Placing the outro inside the speech window (captions or voice running over it), or the full intro at 0:00.
- Timeline numbers copied from another episode: recompute `SPEECH_FRAMES` from the real edit.
- A constant face band or a generic guide PNG on a closer take / windowed layout. Top-anchoring a take that already had headroom without re-checking the chin. A cell-reveal title that leaves frame 0 blank. A freeze frame named on the source and cut on the edit without mapping.
- `OffthreadVideo` for A-roll without `trimBefore` = picture out of sync with the voice.
- Fonts not loaded at frame 0 -> fallback glyphs: always `ensureFonts()`.
- Uploading the Remotion output as-is (yuvj420p, off-level audio).
- Draw simple shapes (coins, dots) as divs: glyph/emoji fallbacks render off-centre in headless Chrome.
- Pixel wipes: if used at all, full-frame; never a title-area-only re-cover.
- Defects an outside reviewer confirmed on a shipped draft: overlays on the face, a mascot beside the real presenter on every shot, a centred dock colliding with the sprite, a cold open under 2 s with a checkerboard wipe.

## QA checklist
- [ ] Licence status recorded. Arabic still proved before building.
- [ ] End card after last speech frame, no captions on it, brand name readable on its plate.
- [ ] Safe-zone AND face-guide contact sheets clean (nothing in the face band on presenter shots); `qa_gate.sh` all PASS (see `video-qa-gate`).
- [ ] Cold open at least 3 s (house key cold_open.min_s) readable, no wipe, no duplicate title; ending cuts cleanly on the last live moving frame (never freezes presenter frames), no look-away frames shown, no words cut.
- [ ] B-roll renders uncropped (`objectFit: "contain"`) at `>= 720p` (`broll.min_height_px`, `broll.allow_cropping: false`).
- [ ] Every beat in the storyboard has its layout/SFX/emphasis; a layout change every 1.8-2.5 s.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).

## REVAMP encode and beats
Rules and numbers: [`cards/aspects/encoding-delivery.md`](../../cards/aspects/encoding-delivery.md) and [`cards/aspects/motion-graphics-beats.md`](../../cards/aspects/motion-graphics-beats.md).

## Renderer seeking, FFmpeg hygiene, and durable outputs
- **Renderer-owned seeking & fonts:** Remotion / HTML compositions must not call `play()` or drive `currentTime` directly when the renderer owns seeking. Await `document.fonts.ready` before locking typography or timelines when loading web fonts.
- **FFmpeg & loudness hygiene:** Use Lanczos for A-roll upscales; stream-copy video when only modifying audio; keep raw and cleaned audio takes separately (never overwrite a take). Always re-measure integrated loudness and true peak **after** encoding against `shared/house-standards.json` (`loudness.integrated_lufs` and `loudness.true_peak_max_dbtp`) - never trust the filter target alone.
- **Blocked remote fetches:** If a remote asset or stinger download hits a bot-check or block, stop and use a copy the owner already has rather than looping the bot-check.
- **Durable output paths:** Never keep rendered masters that must survive a box refresh inside ephemeral build folders (`dist`, `build`, `out`, `coverage`, `target`); write durable renders to folders such as `renders/` or `masters/`.

## Containerized Chromium `127.0.0.2` Loopback, Pure-Latin `<bdi>` & Game-Logo ColdOpen

- **Headless Chromium Loopback in Linux Sandboxes:** When containerized Chromium blocks `127.0.0.1` / `localhost`, bind `@remotion/renderer` `serve-static.js` to `0.0.0.0` and rewrite internal bundle URLs to `http://127.0.0.2:` with `gl: "swangle"`.
- **Official Game Logo in `ColdOpen` & Pure-Latin `CalloutDock`:** Render `KIT.assets.gameLogo` (`brand/game-logo/<slug>.svg|.png` + `notes/PD-textlogo-<slug>.txt` when `PD-textlogo`) from Frame 0 whenever `plan.games` is non-empty, wrap pure-Latin `CalloutDock` labels in `<bdi dir="ltr">`, and sanitize RGBA sprites to binary `0/255` alpha with single connected island topology.
