---
name: shorts-producer
description: General 9:16 vertical Studio Master Shorts producer (1080x1920, 30 fps) shared across themed short-form flavors such as retro gaming Shorts and Automatest Zen-Automation Shorts. Enforces the 5-phase 42 to 46 second viral timeline, presenter restoration without a relight rig, 6 GB VRAM Digital Twin lip-sync, 6 fps 8 to 12 frame chroma-keyed 16-bit pixel mini-character acting, strict mentioned-only tool and platform logo firewall, public-use or Cinema Studio media, single-bus -14 LUFS (house key loudness.integrated_lufs) audio mastering, and 17-point QC.
---
# Shorts Producer (Shared 9:16 Studio Master Base Engine)

Provides the shared `1080x1920` (`9:16`, `30 fps`) production engine, retention timeline, presenter restoration, audio bus, pixel companion animation pipeline, and quality gates inherited by themed short-form flavors (`retro-shorts` and `automatest-shorts`).

## When to Use

- Producing, storyboarding, scripting, or auditing any `9:16` (`1080x1920`) short-form presenter video on YouTube Shorts, TikTok, Instagram Reels, or Facebook Reels.
- Pairing with a flavor skill: load **`retro-shorts`** for the retro gaming channel 8-bit gaming stories, or load **`automatest-shorts`** for Automatest futuristic Zen-Automation engineering Shorts.

## Bundled References

- Shared 5-phase retention arc, mentioned-only logo firewall, single-bus -14 LUFS (house key loudness.integrated_lufs) audio, closed-hole + glow-unmixing `#FF00FF` pixel mini-character pipeline, and 17-point QC: [references/shared-shorts-laws.md](references/shared-shorts-laws.md)

## Core Shared Short-Form Laws

1. **Zero Episode Numbering & `42-46s` 5-Phase Viral Arc:**
   - Never stamp `#01` or `#NN` episode numbers on badges, titles, or filenames so queued Shorts can ship in any order.
   - Structure every Short across 5 phases: Phase 0 (`0.0-3.1s`) animated studio cold open + `0.35s` alpha cross-dissolve -> Phase 1 (`3.4-8.0s`) warm eye-contact curiosity setup -> Phase 2 (`8.0-11.2s`) myth-bust pivot -> Phase 3 (`11.2-32.7s`) visual proof and technical/story deep-dive -> Phase 4 (`32.7-38.5s`) rapid takeaway/montage -> Phase 5 (`38.5-44.9s`) signature closer trimmed strictly on direct eye-contact smile (*before* downward look-away) + `0.45s` (`14`-frame) stepped pixel-mosaic dissolve into the `1.95s` brand outro.

2. **12-Stage Presenter Restoration, Matting & Optional Digital Twin (`<= 4.8 GB` VRAM):**
   - Never show raw room walls. Run `BEN2 Base` or `BiRefNet` + `ViTMatte Small` with `7px` foreground RGB decontamination (zero hair halo), log-luma overhead shadow delighting (`40%`), ffmpeg low-frequency gain (no relight rig, no coloured rim at the cutout edge (owner rule 2026-12-11), and `0.78` linear-luma eyeglass glare knee). Grading is the ffmpeg chain in `cards/aspects/colour-grading.md` (the ArtCraft Crafting Apps are removed).
   - When using pre-baked studio base plates instead of new camera footage, drive 4-pass sequential lip-sync via `Ditto` (`Apache-2.0` + CPU `MediaPipe` swap; MuseTalk 1.5 is held pending the owner's decision and is not a pipeline step, see `skills/avatar-realistic-musetalk-rejected`) paired with identity-locked `Lanczos` and `skills/selfie-cam-restore` coherent pore-coring (`cards/aspects/upscaling-resize.md` bans `Real-ESRGAN` on real faces).

3. **Shared 16-Bit Pixel Mini-Character Pipeline (Closed-Hole + Glow-Unmixing `#FF00FF` Keying):**
   - Derive the companion directly from the presenter's raw episode frame (matching exact outfit, glasses, and beard silhouette, styled per flavor as human `pixel companion` or robotic `pixel companion`).
   - Generate 6–8 states on flat `#FF00FF`, key globally (`R>196, B>196, G<82, |R-B|<48, min(R,B)-G>125`) so enclosed interior loops (cords, cages, reels, under-arm gaps) clear cleanly, unmix warm-crimson/astral-cyan outer light halos proportionally (`unmix_glow`), apply `3px` boundary AA despill, verify on a dark `#141820` contact sheet via `view_file`, and play **8 to 12 smooth minimalist frames once at `6 fps`** settling into `0.5 Hz` (`2px`) breathing + blinks + glasses/visor glint.

4. **Public-Use Visuals & Strict Mentioned-Only Tool/Platform/Developer Logo Firewall:**
   - All B-roll videos and generated imagery must be 100% commercial-safe and public-use ready (`CC0`, `CC BY`, Wikimedia Commons, official docs/press captures with `-an` muted original audio, or local `sd-cli` / `Wan 2.1 1.3B` Cinema Studio renders).
   - **Never** display specific third-party tool, framework, IDE, vendor, developer, publisher, or console logos (`Selenium`, `Playwright`, `Cypress`, `Docker`, `GitHub`, `IntelliJ`, `Remedy`, `505 Games`, `PlayStation`, `Xbox`, `Switch`, etc.) **unless the speaker explicitly says that exact entity name aloud in that beat**.

5. **Single Continuous Zero-Click `48 kHz` Audio Bus & `>= 2.5s` Callout Dwell:**
   - Mount one continuous master audio track at Frame 0 (`-13.9` to -14 LUFS` (house key loudness.integrated_lufs), `TP <= -1.5 dBTP (house key loudness.true_peak_max_dbtp), `LRA 2.9-4.2 LU`), combining `100%`-isolated `MossFormer2_SE_48K` (NARA-WPE off by default since REVAMP) + `DeepFilterNet3 --pf` podcast voice (`0%` dry room bleed) studio speech with -25 LUFS (house key bgm.under_voice_lufs) ducked flavor music notched `-4.5 dB` at `2.4 kHz` and mono-PCM synthesized `48 kHz` WAV stingers.
   - Hold every callout badge for `>= 2.5s` (`75+` frames) with zero raw OS Unicode emojis.

<!-- BEGIN shorts-director-field-skills (added by Shorts Director; additive, no existing text changed) -->
## Field-tested stage skills for any 9:16 Short (Shorts Director)

Brand-agnostic, single-purpose stage skills proven on rendered retro episodes:
`brand-video-pipeline`, `brand-kit-manifest`, `voice-cleanup-loudness`, `loudness-mastering`, `aroll-edit-conform`, `presenter-matting`, `presenter-framing-vertical`, `word-captions-arabic-english`, `broll-fair-use-sourcing`, `asset-licences-log`, `retro-bgm-sfx`, `retro-sfx-synth`, `bgm-vocal-pocket-mix`, `remotion-vertical-short`, `short-cold-open`, `short-ending-freeze`, `end-card-stinger`, `video-qa-gate`, `external-review-triage`, `video-delivery-drive-and-publish`, `publish-metadata-preflight`. They take a brand
kit, so a flavor skill can reuse them. Where they differ from the laws above (per-take measured face zone instead of a
fixed band, linear master instead of loudnorm (TP gate -1.5 dBTP (house key loudness.true_peak_max_dbtp)), cold open at least 3 s (house key cold_open.min_s)), see
`skills/brand-overlay-loader/SKILL.md`; flavor owners decide whether to adopt each row.
<!-- END shorts-director-field-skills -->

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).

## Rapid-Catalog (`N`-in-`40s`) Archetype
- Build symmetric 2-column progressive beat layouts via `shared/scripts/rapid_catalog_layout.py` and gate them via `shared/scripts/shorts_screen_center_gate.py --check-rapid-catalog` using `shorts_formula.rapid_catalog` house keys.
- Load companion packages (`pixel-companion-hd-v1` / `pixel-companion-chibi-v1`; `legacy_companion_v0` tombstoned) strictly via `$CHAOSCUT_BRAND_OVERLAY_PATH` and enforce HB1..HB6 hard bans (no red stopwatch chrome, no letterboxed 16:9 desktop captures, no non-stationary captions (stationary co-planar only), no episode numbering, no `U+2014` em-dashes, no stinger residue).
