---
name: broll-licensing
description: >-
  Use when sourcing B-roll from games or existing videos and logging the licence, source and span of every clip, font, music track and tool.
owns: [broll]
owner: Shorts Director
---
# Aspect card: broll-licensing

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value.

## Inputs
- Story beats that need cutaways

## Params (house keys)
| Key | What |
| --- | --- |
| `broll.max_clip_s` | longest fair-use clip |
| `broll.max_freeze_span_s` | longest allowed continuous freeze span in motion B-roll (s) |
| `broll.max_frozen_pct` | maximum allowed frozen frame share in motion B-roll (%) |
| `broll.freeze_noise_tol` | frame-diff noise tolerance (0..1) for B-roll freeze detection |
| `broll.max_crop_zoom` | maximum effective crop-zoom factor (`1.0`: zero cropping allowed) |
| `broll.allow_cropping` | false: destructive center-crop zoom on B-roll is banned |
| `broll.fit_mode` | `contain`: render full uncropped B-roll frames inside the B-roll zone or split panel |
| `broll.preferred_height_px` | preferred B-roll vertical resolution (1080p) |
| `broll.min_height_px` | hard minimum B-roll vertical resolution (720p) |
| `broll.min_width_16_9_px` | hard minimum width for 16:9 B-roll clips (1280 px at 720p) |
| `broll.min_width_4_3_px` | hard minimum width for 4:3 B-roll clips (960 px at 720p) |
| `broll.min_fps` | minimum B-roll frame rate (24 fps) |
| `broll.split_panel_default_bottom_px` | default top/bottom split divider Y coordinate on 1080x1920 |
| `broll.retro_upscale.default_mode` | default opt-in retro upscale mode (`off`: strict `broll.min_height_px` floor remains fail-closed) |
| `broll.retro_upscale.allowed_modes` | permitted `--upscale-retro` modes (`off`, `auto`, `pixel`, `3d`, `neural-cc0`) |
| `broll.retro_upscale.min_src_height_px` | minimum archival retro source height when `--upscale-retro` is opted in |
| `broll.retro_upscale.target_4_3_px` | target 4:3 conform dimensions for upscaled retro gameplay |
| `broll.retro_upscale.min_4_3_px` | minimum 4:3 conform dimensions for upscaled retro gameplay |
| `broll.retro_upscale.pillarbox_luma_max_8bit` | black-bar detection ceiling for baked-in symmetric pillarboxes |
| `broll.retro_upscale.pillarbox_sym_tol_px` | maximum left/right bar asymmetry tolerance before aborting strip |
| `broll.retro_upscale.active_ar_range` | allowed active aspect-ratio band after stripping baked-in sidebars |
| `broll.retro_upscale.pixel_max_src_h_px` | max active height routed to `pixel` regime in `auto` mode |
| `broll.retro_upscale.pixel_max_colors_6bit` | max 6-bit-quantized unique color count routed to `pixel` regime in `auto` mode |
| `broll.retro_upscale.blockiness_strong_thr` | blockiness ratio switching `deblock` to stronger block size |
| `broll.retro_upscale.fsr_max_scale` | max scale ratio choosing `FSR.glsl` over `krig_nis_combined.glsl` |
| `broll.retro_upscale.face_firewall_conf_min` | YuNet confidence floor rejecting human presenter clips in `--upscale-retro` |
| `broll.retro_upscale.face_firewall_min_h_frac` | minimum face-height fraction rejecting human presenter clips in `--upscale-retro` |

## Rules
- **Cancel destructive B-roll cropping & enforce high quality (`>= broll.min_height_px`):** Always source and pass full-quality clips (`broll.preferred_height_px` preferred, hard minimum `broll.min_height_px` - `>= broll.min_width_16_9_px` for 16:9 or `>= broll.min_width_4_3_px` for 4:3, `>= broll.min_fps`) without intermediate downscaling or recompression. Render full uncropped B-roll frames (`broll.fit_mode` = `objectFit: "contain"` inside the B-roll zone or split panel over a clean dark/studio backdrop; `broll.allow_cropping` is `false`).
- Inspect extracted gameplay stills before picking clips so UI/HUD chrome does not distract or collide with captions, and pick clean spans rather than cropping into the picture.
- Reject any motion B-roll clip with a freeze span above `broll.max_freeze_span_s` or frozen share above `broll.max_frozen_pct`. Before a clip enters the storyboard, also measure split-panel brightness, the darkest frame, and HUD. A full render is not the first time those checks run.
- **Opt-in retro 4:3 gameplay B-roll (`--upscale-retro`):** Default stays `broll.retro_upscale.default_mode` (`off`). When explicitly opted in for archival 4:3 gameplay (never presenter faces: YuNet firewall enforces `broll.retro_upscale.face_firewall_conf_min` / `face_firewall_min_h_frac`), invoke only LGPL-2.1+ FFmpeg filters (`bwdif`, `deblock`, `fftdnoiz`, `deband`, `libplacebo`, `cas`, `scale`, `zscale`; never GPL-only `cropdetect`/`pp7`/`spp`/`hqdn3d` or `minterpolate`), strip only verified symmetric black pillarboxes inside `broll.retro_upscale.active_ar_range`, and fuse pre-clean + upscale into a single conform pass (optional lossless FFV1 master). Shaders live in `shared/shaders/retro/` with `SHA256SUMS.txt`.

## Commands
```bash
# skills/broll-fair-use-sourcing and skills/asset-licences-log hold the scripts and the log format
```

## Do not use when
- Music and SFX: self-synthesise (`retro-bgm-sfx`, `retro-sfx-synth`).
- Generated 2D/3D assets and ArtCraft tools: not a pipeline stage. ArtCraft Studio (cloud: paid account, no local run, unclear output terms) and `storytold/craft-ai-integrations` (app plumbing; its local models only segment or matte) are both rejected, and the local Crafting Apps (EffectCraft, FilmCraft, PhotoCraft, LightCraft) are removed by owner decision on 2026-12-11. Make assets procedurally (Python grid art, scripted glTF into Remotion three) and log them; proof in `research/artcraft/VERDICT.md` of the studio workspace.

## QA checks
- [ ] every clip under `broll.max_clip_s` and transformative
- [ ] no motion B-roll freeze span > `broll.max_freeze_span_s` or frozen share > `broll.max_frozen_pct`
- [ ] `broll.allow_cropping` is `false` (`objectFit: "contain"` uncropped framing) and every clip meets `>= broll.min_height_px` (`>= broll.min_fps`) without downscaling/recompression
- [ ] every asset in the licences log
- [ ] logos trimmed where required

## Level 3 detail (scripts, templates, field lessons)
- `skills/broll-fair-use-sourcing`
- `skills/asset-licences-log`
- `shared/scripts/trim_clean_broll_no_logos.py`
