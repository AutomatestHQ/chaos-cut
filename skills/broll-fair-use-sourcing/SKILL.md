---
name: broll-fair-use-sourcing
description: >-
  Use when sourcing B-roll for a commentary Short from existing videos or games as short (within 3 s (house key broll.max_clip_s)), muted, transformative clips, and checking them for HUD, prompts and subtitles.
---

# B-roll sourcing under fair-use limits

> **Rules and numbers live in the aspect card** [`cards/aspects/broll-licensing.md`](../../cards/aspects/broll-licensing.md) (REVAMP card restructure, 2026-12-11). This page keeps the scripts, templates and field lessons for that aspect; where it differs from the card, the card and `shared/house-standards.json` win.

## Use when
- A storyboard beat needs a short gameplay or video clip under the presenter's commentary.
- A clip must be cut, muted, pixel-graded and logged.

## Do not use when
- You need to write or check the licences log for fonts, music, tools and clips: use `asset-licences-log`.
- You need to reframe gameplay inside the composition: see `presenter-framing-vertical`.
- You need AI-generated asset provenance (C2PA, generator terms): use `skills/ai-generated-asset-provenance`.


This is a practical, conservative working rule set, **not legal advice**. If a rights question matters (monetised channel, claim history), tell the owner and let them decide.

## Files
`scripts/cut_broll.sh` (in this folder).

## Rules we used
- **Short + transformative + commentary:** each clip 2.0-3.0 s (hard cap `broll.max_clip_s`; `cut_broll.sh` refuses longer), muted, used *under* the presenter's commentary with captions/HUD on top, from a **public source**, never the full scene.
- **Full uncropped quality (`broll.min_height_px`, `broll.preferred_height_px`, `broll.allow_cropping`):** source 1080p preferred, hard minimum 720p (`broll.min_height_px`, `broll.min_fps`), and preserve native uncropped framing (no intermediate `PIXEL_W` downscaling, no `--crop-bottom-pct`, no center-crop zoom). Render with `objectFit: "contain"` (`broll.fit_mode`) over a clean dark/studio backdrop.
- **Check gameplay for on-screen button prompts / HUD / baked-in subtitles** before using a clip; if a span has distracting HUD/chrome, pick a cleaner gameplay span instead of cropping.
- Prefer own footage, royalty-free or brand-owned art; use the owner's own tribute art/stills as fallback (Ken Burns push-in 1.0 -> 1.12x).
- Never reuse the channel's own full intro at 0:00; use the short stinger only at the end card (see `end-card-stinger`).
- Do not scrape private or paywalled content; do not remove watermarks; do not use a clip whose source forbids reuse.
- Music/SFX: **self-synthesised** (see `retro-bgm-sfx`) or royalty-free with the licence URL logged. Fonts: OFL or own licence, file + licence text in `public/fonts/`.

## Step 1 - pick clips from the storyboard
For each beat that needs B-roll: what it must show (e.g. "first-person walk, no dialogue"), the search terms, and a target 2.0-3.0 s span. Prefer no-commentary longplays/walkthroughs so the picture is clean. Note title + channel of the source as shown on the page.

## Step 2 - cut one clip and log it (single command)
```bash
S=$VP/skills/broll-fair-use-sourcing/scripts
bash $S/cut_broll.sh --check-hud "https://www.youtube.com/watch?v=<id>" 1:24 1:27 remotion/public/broll/<name>.mp4 notes/licences.md "<Source title>" 30 ""
# yt-dlp warns about a JS runtime? export YTDLP_EXTRA="--js-runtimes node"
```
It downloads **only that section** with yt-dlp (`--download-sections "*1:24-1:27" --force-keyframes-at-cuts`, selecting 1080p preferred / `>= 720p` minimum), writes `<name>.src.mp4` beside the output (list it for cleanup via the delete guard), keeps the full uncropped native resolution (`>= 720p`), mutes original audio, and appends a row (file, URL+title, span, channel, use) to the licences log. The composition renders the full uncropped frame (`objectFit: "contain"`).
Optional last arg = extra ffmpeg `-vf` grade fragment (brand look).

## Pitfalls
- Clip longer than 3 s because "it looks better": cut earlier, or change shots.
- Leaving audio in a clip (game music = claim bait). Using the same clip twice for filler (reuse 2 spans of different beats instead).
- Forgetting to log spans: you cannot defend or replace a clip you did not record.
- Source work files (`*.src.mp4`, downloaded sources) accumulate on a tight disk: list them in `notes/production-notes.md`; delete only via the delete guard + owner code.

## QA checklist
- [ ] Every B-roll file has a row in the licences log (URL, title, channel, span).
- [ ] Each clip <= 3.0 s source length, muted, transformed, under commentary; no stray prompt/HUD text under the captions.
- [ ] Zero frozen B-roll leaks (`--check-freeze`: freeze span <= `broll.max_freeze_span_s`, frozen share <= `broll.max_frozen_pct`), `>= broll.min_height_px` (`>= broll.min_fps`), and uncropped framing (`broll.allow_cropping = false`).
- [ ] Total third-party share of the timeline is small and the picture never runs without commentary.
- [ ] Music/SFX provenance and font licences recorded; Remotion licence status stated.
- [ ] No stray source downloads outside the project (not in /tmp).

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).

- **Motion B-roll freeze gate (`broll.max_freeze_span_s`, `broll.max_frozen_pct`):** `broll_frame_check.py --check-freeze` (and `cut_broll.sh`) rejects any motion B-roll clip with a continuous freeze span exceeding `broll.max_freeze_span_s` or total frozen frame share exceeding `broll.max_frozen_pct`.
- **Uncropped `>= 720p` quality standard (`broll.min_height_px`, `broll.allow_cropping`):** `broll_frame_check.py --check-quality` enforces 1080p preferred / hard minimum 720p (`>= broll.min_width_16_9_px` for 16:9 or `>= broll.min_width_4_3_px` for 4:3, `>= broll.min_fps`) and rejects cropped B-roll (`broll.allow_cropping = false`, rendered with `objectFit: "contain"`).
- **Dark-game readability floor (Bloodborne v1 review, 2026-12-16):**
Dark horror and gothic games (*Bloodborne*, *Hollow Knight*, *Limbo*) frequently crush to unreadable near-black on phone screens when placed in the lower 50/50 split panel. During B-roll ingest, verify midtone luma (`YAVG >= 32`) and apply a gentle LGPL-2.1+ lift (`lutyuv=y='clip(pow(max(val-16,0)/219,1/1.18)*219+16,16,235)'`) on dark-scene spans so gameplay remains legible without washing out blacks; never render an empty black lower panel during a split beat.
- **Mandatory sourcing-time pre-check (`broll_frame_check.py --precheck` / `broll_cli.py --rejected-log`):**
Before full conform or long-span download, screen every candidate window with `broll_frame_check.py --precheck --src-in <S> --duration <D> [--beat-duration <B>] --rejected-log <DIR>/rejected_candidates.json` (and metadata checks inside `broll_adapters.py`):
  - **Uncropped framing:** `False` (house key broll.allow_cropping); reject cropped/non-standard aspect ratios (`< 4:3`) and never emit center-crop filters (`objectFit: "contain"`, `contain` (house key broll.fit_mode)).
  - **Motion/freeze:** reject frozen spans exceeding `0.35` s (house key broll.max_freeze_span_s) or frozen share exceeding `20.0%` (house key broll.max_frozen_pct).
  - **Luma floor:** require `YAVG >= 32`; use LGPL-2.1+ `lutyuv` with `max(val-16,0)` on dark game spans.
  - **HUD/subtitles/watermarks:** reject persistent bottom or lower-mid HUD/subtitle/prompt bars, corner logo bugs, and diagonal stock watermarks.
  - **Internal scene cuts:** reject candidate windows containing internal hard scene cuts.
  - **Fair-use window cap:** enforce clip length and beat duration `<= 3.0 s` (house key broll.max_clip_s), transformative, muted, under commentary.
  - **Rejected-candidate persistence:** record every rejected candidate key with named reason codes in `rejected_candidates.json` so subsequent sourcing rounds skip them and never re-pick the same bad span.
- **Opt-in retro 4:3 gameplay B-roll (`--upscale-retro`):** Default remains `off` (fail-closed `>= broll.min_height_px`). Archival 4:3 retro gameplay (`>= broll.retro_upscale.min_src_height_px`) uses `--upscale-retro auto|pixel|3d|neural-cc0` (`broll_conform.py` / `cut_broll.sh`) with symmetric black-pillarbox guard, YuNet presenter-face firewall, LGPL-2.1+ filters + vendored Vulkan shaders, and optional single-pass `--save-ffv1-master`. The `neural-cc0` path verifies locked SHA-256 weights (`pbrify-upscaler-dat2-v1`, CC0-1.0) and runs tiled FP16 `spandrel` (MIT) GPU inference capped at `<= 4500 MiB` (under `4.8 GB` (house key rog.vram.peak_ceiling_gb) / `4740 MiB` guard) with zero silent CPU fallback.

## Real Moving Gameplay B-Roll Only & HTTP-Range `moov` Keyframe Slicing

- **Zero Static-Still Fallback in Shorts:** Every split B-roll slot in `QA_PROFILE=short` must be a distinct moving video excerpt (within `house key broll.max_clip_s`, muted `-an`, passing all 4 `broll_frame_check.py` gates). Never substitute single-image pan/zoom synthesis.
- **HTTP-Range MP4 `moov` Keyframe Slicing:** When `yt-dlp` hits container or runner blocks, inspect the remote MP4 `moov` sample tables (`stts`, `stss`, `stsc`, `stsz`, `stco`/`co64`) via HTTP `Range` on public-archive gameplay recordings and fetch only the exact `2-4 MB` IDR keyframe byte span per beat.
