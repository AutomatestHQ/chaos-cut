---
name: matting-cutout
description: >-
  Use when the presenter must be cut out of a messy room and composited over a brand background: BiRefNet then ViTMatte on the denoised plate, motion-gated EMA, feather and light wrap, shimmer gate.
owns: [matte.coarse, matte.refine, matte.temporal, matte.feather_sigma_px, matte.light_wrap, matte.edge, matte.script, matte.source, matte.flicker, matte.fog_cleanup, matte.hair_prior]
owner: Shorts Director
---
# Aspect card: matting-cutout

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value.

## Inputs
- Denoised lossless plate
- Brand background plate

## Params (house keys)
| Key | What |
| --- | --- |
| `matte.coarse` | coarse model |
| `matte.refine` | refine model and resolution |
| `matte.temporal` | temporal smoothing |
| `matte.feather_sigma_px` | edge feather |
| `matte.edge` | edge rules: foreground-colour estimation, choke, no coloured rim |
| `matte.light_wrap` | light wrap: width, strength ceiling, neutral colour, source |
| `matte.script` | smoothing script |
| `matte.source` | a matte runs only on a camera original; the source-ingest gate (skills/source-ingest) is step 0 |
| `matte.flicker` | the flicker gate script, its thresholds key, the calibrated size and the chosen route |
| `matte.fog_cleanup` | optional fallback fog clean-up, not expected to be used |
| `matte.hair_prior` | rejected: do not fill a head or hair prior into the matte |

## Rules (owner rule 2026-12-11 22:45: cutouts show no coloured rim)
- At the alpha edge, REQUIRED: foreground-colour estimation from an eroded opaque interior plus dark-boundary luminance clamping (prevents bright wall spill on dark hair curls) and a choke per `matte.edge`. `light_wrap.py` runs both before compositing; pass `--protect-dark` on dark-haired presenters so background light wrap never creates a grey/cloudy halo around black hair.
- No coloured rim of any kind: no accent, warm or orange rim, glow or wrap (`matte.edge`). Relight rim intensity stays 0. Older pages that recommend a warm or accent rim are overridden by this card.
- Light wrap is optional, and only as `matte.light_wrap` allows: neutral (luma only), under the strength ceiling, sampled from the NEW background only. The script refuses anything else.
- Grade the whole foreground for exposure and white balance only; never tint the edge.
- **No Crafting Apps:** PhotoCraft, EffectCraft, FilmCraft and LightCraft (ArtCraft) are removed from the workflow (owner decision 2026-12-11, output not mature). Matting, edge clean-up and compositing are `stream_matte.py`, OpenCV and ffmpeg as above.

## Commands
```bash
python3 shared/scripts/stream_matte.py --in work/frames_raw --out work/frames_clean_rgba   # coarse + refine, frame by frame
python3 skills/matte-temporal-smoothing/scripts/alpha_temporal_ema.py alpha.mkv plate_dn.mkv alpha_ema.mkv
python3 skills/matte-temporal-smoothing/scripts/light_wrap.py fg.mkv alpha_ema.mkv bg.mp4 comp.mkv
python3 skills/video-qa-gate/scripts/alpha_shimmer.py alpha_ema.mkv plate_dn.mkv
python3 shared/scripts/verify_models.py birefnet <file> vitmatte_small_safetensors <file>
```

## Flicker rules (owner rule 2026-12-12: no flicker or flashing from background removal)
- Step 0: run the source-ingest gate (`skills/source-ingest`, branch ChaosEngine/ingest-gate); a matte runs only on originals (`matte.source`). Drive is read-only.
- Before matting a whole episode, matte 5 s and run `matte_flicker.py` (`matte.flicker`, thresholds `qa_thresholds.matte_flicker`), then look at 2x crops on a light AND a dark background. If an eyeglasses lens or face interior punches holes through the face ROI, run topological interior hole-filling (`alpha_cleanup.py --mode holes --fill-face-holes`) rather than outer morphological closing so outer hair/silhouette concavities stay unblunted; `matte_flicker.py` fails any frame exceeding `qa_thresholds.matte_flicker.face_enclosed_hole_frames_max`. Note commercial-safe candidates: `SAM 2.1` (`Apache-2.0`) is permitted if needed, whereas `RVM`, `MatAnyone`, `VideoMaMa`, and `RMBG-1.4/2.0` remain blocked by licence.
- The final gate runs it too: `qa_gate.sh` calls `matte_flicker.py` for every render that uses a matte (`MATTE_ALPHA` + `MATTE_SOURCE`, derived by `render_short.sh` from the storyboard); a missing input FAILs.
- Before the composite render, run the matte flicker check and the alpha alignment check on the finished matte. A full render is not the first time those checks run. Thresholds stay unchanged.
- Fog clean-up (`matte.fog_cleanup`) is an optional fallback, not expected to be used (originals only); the hair prior is rejected (`matte.hair_prior`).
- Dark hair on a dark wall is a capture problem (edge contrast); ask for a light wall or a hair light instead of patching the matte.
- Details, screening and the licence log: `skills/video-matting-flicker-free`.

## Still ingest and alpha resampling
- Use `shared/scripts/still_ingest_resample.py` (CPU NumPy/Pillow, zero VRAM) to ingest PNG/JPEG/WebP/TIFF stills before compositing: bounded 1 MiB header probe (`MAX_EDGE`, `MAX_PIXELS`, `MAX_FILE_BYTES`), upright EXIF `1..8`, explicit `mirror -> CW turn -> cover-zoom straighten -> crop`, RGB/Gray ICC to 16-bit sRGB/BT.709 via `ImageCms` (`RELATIVE_COLORIMETRIC` + `BLACKPOINTCOMPENSATION`, straight alpha untouched).
- Post-resample RGB in linear float32 via `Lanczos3` after zero-alpha RGB decontamination; resample non-opaque alpha separately via `Mitchell-Netravali` (`B=1/3, C=1/3`) clamped to `[0, 65535]`, and strip alpha only when fully opaque (`min(alpha_u16) == 65535`). Export atomically with sanitized basename, `-2..-999` never-overwrite suffixes, and `realpath` source-collision blocking.

## Do not use when
- The matte already has temporal smoothing (double lag).
- RVM, RMBG-1.4/2.0: blocked by licence (see `AGENTS.md`).

## QA checks
- [ ] edge shimmer under `qa_thresholds.alpha_edge_shimmer_max`
- [ ] 2x crops of hair and shoulder edges reviewed over a dark AND a light background: no coloured rim (edge-halo gate: `qa-gate` card, key `qa_thresholds.edge_halo`)
- [ ] flicker gate passes on a 5 s clip (`matte.flicker`, including `face_enclosed_hole_frames`) and the source passed the ingest gate (`matte.source`)
- [ ] model hashes match `shared/models-manifest.json`

## Level 3 detail (scripts, templates, field lessons)
- `skills/video-matting-flicker-free` (flicker gate, candidates, licence log, fog clean-up, rejected hair prior)
- `skills/presenter-matting` (field lessons, BEN2 route, zero-ML framing fast path)
- `skills/matte-temporal-smoothing` (scripts)
- `skills/presenter-plate-cleanup`
