---
name: video-matting-flicker-free
description: >-
  Use when a presenter matte (background removal) must not flicker, flash or crawl over time: it fixes the route (originals only, BiRefNet + ViTMatte-small + house EMA),
  the early flicker gate (edge flicker, flash frames, interior holes, face stability, fog on a light background) run on a 5 s test clip before any full render,
  the licence-checked candidate list, and the optional fallback fog clean-up (not expected to be used).
---

# Video matting, flicker-free

Owner rule (the owner, 2026-12-12): he hates flicker or flashing from background removal. Measure flicker on a 5 s clip FIRST, before matting a whole episode.
Rules and numbers for the route itself stay in [`cards/aspects/matting-cutout.md`](../../cards/aspects/matting-cutout.md) (house keys `matte.*`);
this skill owns the flicker gate, the candidate research and the licence log.

## Step 0: a matte runs only on originals (owner 2026-12-12)
Run the source-ingest gate first: [`skills/source-ingest`](../source-ingest/SKILL.md) (branch **ChaosEngine/ingest-gate**, merged into ChaosEngine/revamp-epic; script `ingest_probe.py`, house keys `ingest.*`). It is the required step 0 and fails WhatsApp copies
(720x1280 HEVC 2.55 Mbps fails on resolution). Never matte a messenger copy; take the original from the Drive job folder (read-only; never write, rename or delete in Drive).
The owner will not use messenger copies again. Why originals: a 720x1280 copy must be upscaled to the 1080x1920 delivery, which softens the edge the matte works on. Honest note: a controlled test (same take, original vs a WhatsApp copy made from it) showed NO measurable flicker difference from compression alone
([references/drive-original-2026-12-12.md](references/drive-original-2026-12-12.md)); the real flicker risk is low edge contrast, see "Known risk" below.

## Use when
- Any matte (BiRefNet, BEN2, ViTMatte, SAM2/Cutie-propagated) is about to be composited into a video.
- Choosing or changing the matting model or its temporal smoothing.

## Do not use when
- Still images only (no temporal axis).
- The zero-ML framing fast path is used (no matte, nothing to flicker).

## Route (decided by test, 2026-12-12)
Denoised lossless plate -> BiRefNet (coarse) -> ViTMatte-small (refine) -> house motion-gated EMA (`matte.temporal`). BEN2 ties it; SAM 2.1 (also re-seeded every 15 frames) does not beat it; flow-guided blends lose to the EMA.
Screening records: [baseline](references/baseline-2026-12-12.md), [screening summary](references/screening-summary-2026-12-12.md), [Drive original](references/drive-original-2026-12-12.md).

## Early flicker gate (run on the 5 s test clip, then on the final alpha)
Use the single consolidated stage gate right after the 5 s smoke matte and after the full matte (it auto-generates tracked YuNet face boxes, runs `matte_flicker.py`, runs interim `edge_halo.py`, and runs `source_feasibility.py --sample-fps 10` on full 1080x1920 plates to export `top_cropped_spans_s` and `feasible_split_spans_s` before storyboard split beats are authored):
~~~bash
python3 skills/video-matting-flicker-free/scripts/matte_stage_gate.py ALPHA.mkv SOURCE.mp4 --feasibility-out data/source_feasibility.json --window-s 38.0 --sample-fps 10 --json
~~~
Or invoke the raw flicker metric directly:
~~~bash
python3 skills/video-matting-flicker-free/scripts/matte_flicker.py ALPHA.mkv SOURCE.mkv --face-boxes FACEBOXES.json --json matte_flicker.json
~~~
ALPHA and SOURCE: same size and frame count (lossless FFV1 gray alpha, 540x960 is the calibrated size). Exit 0 pass, 1 fail, 2 bad input.
Thresholds: house keys `qa_thresholds.matte_flicker.*` (INTERIM, set a priori; the Drive Hollow Knight take passes them with edge flicker 1.74 / p95 3.4, the dark-room WhatsApp take fails).

| Metric | What it catches |
| --- | --- |
| `edge_flicker_mean`, `edge_flicker_p95` | hair and shoulder edge shimmer where the source is static (the p95 catches bursts the mean hides) |
| `flash_frames` | frames where a chunk of the presenter pops in or out (alpha change > 0.5) on a static source |
| `interior_hole_pct_max` | transient holes inside the body |
| `face_alpha_min`, `face_dalpha_p95` | the face going semi-transparent or shimmering (measured on the per-frame tracked face box, motion-immune) |
| `fog_pct_max`, `fog_dalpha_mean` | partial alpha (0.03 to 0.6) in the room farther than 15 px from the solid person, and its change over time: the terraced fog that shows on a LIGHT background |
| `face_enclosed_hole_frames` | topological background holes enclosed inside the tracked face/eyeglasses ROI (`qa_thresholds.matte_flicker.face_enclosed_hole_frames_max`) |

Static test: box-9 mean |dY| < `motion_thr` AND no 3x3-smoothed |dY| > 2x`motion_thr` within 4 px. Known blind spot: a moving edge with zero luma contrast against the room counts as static (false fail, never a false pass).
Face box: `--face-boxes FILE.json` (one [x,y,w,h] fraction per frame from YuNet, 5-frame median) beats `--face-box`; otherwise a silhouette heuristic. Always finish with the manual eyeball pass on a light AND a dark background (qa item `flicker_eyeball`).

## Wired into the final gate (Orchestrator round 10 P1-1)
`skills/video-qa-gate/scripts/qa_gate.sh` runs `matte_flicker.py --size 540x960` whenever the render uses a matte (`ALPHA_VIDEO` set): inputs `MATTE_ALPHA` + `MATTE_SOURCE` (and optional `MATTE_FACE_BOXES`, per-frame YuNet fractions; an empty or short list exits 2).
`render_short.sh` takes the first presenter shot's `alpha` and `src` from the storyboard unless you export them. In the short profile a missing input is a FAIL, never a skip. A render without a matte (the zero-ML fast path) has nothing to flicker and does not run it.

## GPU, VRAM and the gate (Course Producer re-review P2)
- Matting is a GPU job: peak about 2.4 GB VRAM when run the house way (BiRefNet pass, unload, then the ViTMatte-small pass: ONE model at a time, batch 1, fp16; `stream_matte.py --dry-run` reports the estimate), far under the house `rog.vram` guard (`python3 shared/scripts/house_standards.py vram guard_mib`).
- Size `--vram` under the guard limit and unleased available VRAM; `gpusched` and `gpu_gate.sh` fail fast with exit `2` on oversized requests (showing requested vs available MiB) instead of queueing indefinitely.
- Start it through the gpu-watch gate (`skills/gpu-watch/scripts/gpu_gate.sh run` or `shared/scripts/rog_gpu_job.sh run --device cuda`): strict FIFO queue, VRAM and temperature checks, never beside another GPU job.
- `stream_matte.py --device auto` means CUDA only and refuses without a GPU; the CPU needs an explicit `--device cpu`. Models load at the revisions pinned in `docs/setup/models.lock.json`.

## Edge-band flicker cleanup (`matte_edge_cleanup.py`)
After the 5 s clip flicker gate (`matte_stage_gate.py` / `matte_flicker.py`) flags boundary shimmer (`edge_flicker_mean`, `edge_flicker_p95`) or single-frame edge pops (`flash_frames`), run edge-band temporal/guided boundary smoothing on the clip before matting the full episode (never loosen `qa_thresholds.matte_flicker.*`):
~~~bash
python3 skills/video-matting-flicker-free/scripts/matte_edge_cleanup.py ALPHA.mkv OUT.mkv --source SOURCE.mkv --json
~~~
It suppresses single-frame pops with a 3-frame median inside the edge band, applies motion-gated temporal EMA (releases on moving source luma) plus a fast guided edge filter, and leaves the eroded opaque interior core and exact frame dimensions untouched.

## Known risk: low edge contrast
Dark hair against a dark wall (edge contrast about 9 grey levels, the WhatsApp take) flickers 8.6 with the same route; the same route on dark hair against a light wall (edge contrast about 101) flickers 1.7. Fix at capture (light wall, hair or rim light), not in post.
Measure it from the first 5 s: mean Y inside versus outside the alpha edge ring. A gate for it is not added: no dark-wall original exists to calibrate on.

## Eyeglasses and interior lens hole repair (`--mode holes --fill-face-holes`)
When eyeglasses lenses or high-glare eyes punch transparent holes inside the face ROI, do NOT apply morphological closing across the full head silhouette (which blunts outer hair curls and raises `edge_flicker_p95`). Instead run topological interior hole-filling inside the expanded upper-face/eyeglasses ROI after temporal EMA:
~~~bash
python3 skills/video-matting-flicker-free/scripts/alpha_cleanup.py ALPHA_EMA.mkv OUT.mkv --mode holes --fill-face-holes --face-boxes FACEBOXES.json --glasses-close-px 5.5
~~~
Keep only interior candidate pixels (`cand & pure_interior`) so outer hair/head concavities remain untouched. For alternate matting backends, `SAM 2.1` (`Apache-2.0`) is commercial-safe, whereas `RobustVideoMatting` (GPL-3.0), `MatAnyone`, `VideoMaMa`, and `RMBG-1.4/2.0` remain blocked by licence.

## Optional fallback: fog clean-up (not expected to be used)
~~~bash
python3 skills/video-matting-flicker-free/scripts/alpha_cleanup.py ALPHA_EMA.mkv OUT.mkv --mode fog
~~~
Documented only as a fallback for a compressed or low-contrast input; with originals only it is not expected to be used. Runs AFTER the EMA. Multiplies alpha by a distance ramp to a 5-frame stable core (1 inside 3 px, 0 beyond 8 px at 540 width): removes room fog and flickering islands, keeps the soft edge. On a clean original it changes nothing (edge flicker 1.74 vs 1.76), so skip it (the normal case).
It cut fog on the compressed WhatsApp clips (fog_pct_max 1.2 to 0.2 on one, 0.63 to 0.00 on another) and slightly raises edge flicker.

## Rejected: hair prior (alpha_cleanup.py --mode fog_hair)
Filling a head ellipse from the per-frame YuNet box, limited to a band around the stable core, was meant to keep dark hair. It raises edge flicker about 6x (10.2 vs 1.7 on the Drive clip, 21 to 27 on the WhatsApp clips) and flashes frames, because the band boundary follows the jittering core.
The mode stays in the script only so the regression test can prove it fails the gate; never use it.

## Candidates and licences
[references/candidates.md](references/candidates.md) (20 candidates, licence file checked 2026-12-12) and [references/licence-log.md](references/licence-log.md) (the models actually run, with revisions). RobustVideoMatting (GPL-3.0) and any GPL or non-commercial code are excluded.

## Streaming, dropout scan, and retry fallback
Never load every matte frame into RAM. Use `shared/scripts/frame_stream.py` or `scripts/matte_window_repair.py --mem`. After the matte, run `scripts/matte_dropout_scan.py` and pre-plan a cutaway when dropouts cluster on a frame edge. After the house defect retry cap, cover the span editorially instead of another technical matte pass. BEN2 is optional and must not be planned when it is not installed. `matte_flicker.py` scores presenter-visible frames only when `--visibility-json` or `--exclude-ranges` is supplied, and it lists hidden-frame holds.

## Tests
`tests/test_matting_flicker.py` (synthetic clips: each defect trips exactly its own gates and the other gates stay quiet, fog gate, clean-up) and `tests/test_matting_flicker_e2e.py` (real 2 s Drive-original fixture: gate CLI, fog clean-up, rejected hair prior, house keys, step-0 wording; fixtures in `tests/fixtures/matting_dk/`).

## Standard way of working
Shared invariants: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
