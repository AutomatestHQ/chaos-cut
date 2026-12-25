---
name: brand-kit-manifest
description: Use when a branded Short needs its brand kit manifest created or checked before any stage reads it.
---

# Brand kit manifest

## Use when
- You start a Short for a brand and no `<project>/brand/brand-kit.json` exists.
- A brand value (font, colour, safe zone, mascot sprites) must be checked.

## Do not use when
- You need the stage order: use `brand-video-pipeline`.
- You need retro brand facts: see `skills/brand-overlay-loader/SKILL.md` and `skills/brand-overlay-loader/SKILL.md`.

## Files
`templates/brand-kit.example.json` (in this folder); `scripts/brand_isolation_check.py [--allow retro|automatest] [--strict-positive-manifests] KIT.json [paths]` fails when a project carries another brand's names, colours or sprites (an unbranded project: neither brand). Keep `brand-kit.json` positive-only (never store rival brand tokens under `forbidden_*` / `banned_*` keys inside episode manifests; forbidden lists belong strictly in validator code). When extracting `wordmark-clean.png` from an Automatest Brand PPTX export, match PNG dimensions/SHA-256 via `shared/scripts/sync_official_logos.py:extract_pptx_media_by_spec` rather than a hardcoded `imageN.png` index. Covers render scripts too (.py/.sh are scanned): in the agy anime-broadcast job (a school broadcast) the retro badge, HUD, speaker plates and end card were all renderer defaults and had to be stripped by hand after the owner objected. Every overlay layer is in scope: cold open, HUD, speaker plates, captions, end card.

## Fields
Copy `$VP/skills/brand-kit-manifest/templates/brand-kit.example.json` to `<project>/brand/brand-kit.json` (and into `remotion/public/brand/`). Fields:
- `brand`: name, shortName, channelHandle, creatorCredit (end-card line), tagline, episodeBadge, language (`ar-EG`, `en-US`...), scriptDirection (`rtl`/`ltr`).
- `style_pack`: key of `style_packs` in `shared/house-standards.json` (`retro-8bit`, `automatest-tech`, `neutral`); the only thing that differs between brands in the shared Shorts formula (`cards/aspects/shorts-formula.md`).
- `layoutPx.faceKeepout`: measured face box plus a margin that includes the hair; nothing may overlap it (`cards/aspects/framing-safe-zones.md`).
- `video`: width/height/fps (1080/1920/30), loudnessLufs (-14), truePeakDb (-1.5), maxSeconds.
- `colors`: bg, surface, line, primary, text, shadow, gold + `emphasis` {hot,bad,good,info} (words in the storyboard reference these keys, never raw hex).
- `fonts`: arabic / latinDisplay / latinUi family names + `files` [family, path, weight]. The Arabic face must really join letters (see `word-captions-arabic-english`).
- Safe zones are NOT in the brand kit: the one source is house key safe_zones_1080x1920 (`shared/house-standards.json`, owned by `cards/aspects/framing-safe-zones.md`); `render_short.sh` copies the house file to `remotion/public/brand/house-standards.json` for `theme.ts`. `layoutPx.sidePad` (64) is a design text margin inside the safe box, not a safe zone.
- `assets`: logo, introStinger (+ `introStingerKeyed`), outroBackdrop, studioBackground, overlays, `character` {dir, states{state:file}} (a pixel mascot/presenter: transparent RGBA sprites, one file per state), sfxDir, bgm.
- `rights`: remotionLicenceConfirmed, bgmSource, brollLog. `publish`: channelName, defaultVisibility `unlisted`, metadataFile.
Automatest example: brand colours/logo/fonts from the Automatest kit, the owner's pixel character as `assets.character`, own stinger, own presenter footage. Never reuse another brand's kit values.

The canonical machine-readable Automatest brand kit lives at `<brand-overlay>/brand-kit.json` (`video-producer.brand-kit.v1`, Caliber Design System v2.0 `caliber-v1`), pinning the sourced Automatest palette, computed WCAG contrast pairs, IBM Plex OFL-1.1 font declarations, `rerender_locked_episodes: false`, and SHA-256-verified logo references from `shared/brand-logos/registry.json` (`chaosengine`, `chaoscontrol`, `chaosterminal`, `chaoscut`, `chaoshub`, and `shaft-engine` on universal `#FFFFFF` Calm Canvas tiles with `1px #CBD5E1` keyline on light cards). Run `python3 skills/brand-kit-manifest/scripts/logo_usage_check.py --kit <brand-overlay>/brand-kit.json [--asset FILE]...` to verify every logo file and hash against the registry, check all contrast pairs against the house minimum, enforce Caliber v2.0 `#FFFFFF`-plated tiles, dual-region lockup ink recall, color-partition rules, and `rerender_locked_episodes: false`, and reject stand-in or redrawn assets.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).

## Pixel presenter sprite: required or optional, and how it may move (owner the owner, 2026-12-12)

Numbers live in `shared/house-standards.json`, key `shorts_formula.sprite_motion` (owner card `cards/aspects/shorts-formula.md`).

- **Whose sprite:** the pixel-art sprite of **this video's own presenter**. In retro that is **pixel companion**. In Automatest and other projects it is that video's presenter, who may be the owner or someone else, not the presenter. The brand kit names it in `assets.character` (`name`, `presenter`, `dir`, `states`, optional `cycles`).
- **Required or optional:** the brand kit decides with `assets.character.required`. **retro: required**, pixel companion must appear in every retro video, and the QA gate fails a plan without it. **Automatest and other projects: optional add-on**, decided per video. A kit without the key is required only for the style packs in `shorts_formula.sprite_motion.required_style_packs`.
- **Exactly two allowed modes** (every brand), set per shot with `pixelMotion.mode`:
  - `pop` (static pop): an animated entrance (scale with overshoot, or a stepped pixel-step reveal, optional SFX), then **one** still pose (a subtle whole-sprite bob is OK while the pose stays the same), then a pop out.
  - `animated`: real movement (walk, run, jump, wave, talk) with at least `shorts_formula.sprite_motion.animated.min_unique_frames` distinct drawings per cycle and sensible holds at the pixel-art cycle rate (`cycle_fps_default`, at most `cycle_fps_max`).
- **Banned:** the sprite alternating between 2 frames (A-B-A-B) while on screen, for example pop up, loop the two frames, pop out. The owner rejected it because it looks bad. A shot without `pixelMotion` is `pop`.
- **Placement:** inside the safe zones (house `safe_zones_1080x1920`), clear of the tracked face keep-out and the captions.
- **Enforced by:** `PixelCharacter.tsx` / `SpriteTrack` (throws on a bad mode or cycle), `export_overlays.ts` (writes `plan.sprite`), and `skills/video-qa-gate/scripts/sprite_motion_check.py` in `qa_gate.sh` (plan check plus the rendered sprite pixels).

## Typography per brand: matched Arabic + Latin font pair (owner the owner, 2026-12-12)

Numbers live in `shared/house-standards.json`, key `typography` (owner card `cards/aspects/captions-ar-en.md`). Validate a kit with `python3 skills/brand-kit-manifest/scripts/brand_typography_check.py BRAND_KIT.json`.

- **Arabic is mandatory.** Every brand declares `fonts.arabic` (a face that shapes and joins Arabic), `fonts.latin` and `fonts.mono`, and records each family's licence, source, file and licence text in `fonts.licences`. Only free-commercial licences are allowed (`typography.allowed_licences`). The bundled fonts, their OFL texts and sha256 values are in `shared/fonts/` (`fonts-manifest.json`); `scripts/fetch_fonts.sh` verifies them and re-downloads a missing file from its Google Fonts source.
- **Subtitles mix Arabic and English in one line, so each kit declares a matched PAIR.** Arabic runs render in `fonts.arabic`, Latin runs (inline LTR terms, numbers) in `fonts.latin`, on one shared baseline, with matched x-height (Latin px = Arabic px x `typography.pair.latin_size_ratio`) and consistent weight. `PhraseCaption.tsx` picks the script from each word's letters and keeps RTL order with inline LTR runs (`bidiRuns.ts`).
- **retro** (`retro-8bit`): pixel/retro pair **Handjet** (Arabic, pixel) + **Pixelify Sans** (Latin). Press Start 2P stays for Latin-only display text, never for Arabic. Text colours (captions, highlight, cards) come from a **per-video game palette** matching the featured game (`palette.source = per-video-game`, `palette.game` names it), falling back to the retro brand colours (`palette.fallback = brand`). Example: `templates/brand-kit.retro.example.json`.
- **Automatest** (`automatest-tech`): tech pair **IBM Plex Sans Arabic** + **IBM Plex Sans**, with **IBM Plex Mono** for code and technical terms. Example: `templates/brand-kit.automatest.example.json`.
- **Other brands:** declare their own pair and palette in their kit.
- **Contrast:** text, highlight and card colours against their plate reach `typography.palette.min_contrast_ratio`, or an outline carries legibility (`typography.palette.outline_min_contrast_ratio`).
- **Rendered checks:** `skills/video-qa-gate/scripts/caption_typography_check.py` checks font pairing, script mixing, tofu, fallback and direction on the rendered runs; `text_alignment.py` checks mixed-line baseline and size when a region lists `runs`. Discrete QA items: `skills/video-qa-gate/references/qa-items.sprite-typography.json`.
