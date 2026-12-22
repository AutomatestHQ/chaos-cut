# Ambient animated background package: specification v1.1

Self-contained. An agent or a person who has only this repository can, from here, turn a still (or a set of AI-generated plates) into a living background, validate it, render it at 60 fps and check it. Every number with a house value is named by its house key in `shared/house-standards.json` (read one with `python3 shared/scripts/house_standards.py get <key>`; keys under `ambient`); the file wins if this text ever differs.

Status: v1.1, 2026-12-12. Companion of `skills/anime-character-package` (same renderer, same provenance rules). The scopes differ: ambient backgrounds include retro, anime characters do not.

**Scope (owner decision 2026-12-12; retro added by owner request pt87u; house key ambient.scope).** Ambient backgrounds are for retro (the retro gaming channel), Automatest and school and course projects. The WW2 humanities video's still shots are the model: alive instead of a static picture. In retro the matted presenter is placed on top of a background that must be alive in the same way (section 16). Anime characters stay excluded from retro.

## 0. The flow in ten lines
1. A request names a scene (or points at a still) and the project it is for.
2. Look for `backgrounds/<id>/ambient.json` in the project's folder. If a validated, owner-approved package exists, skip to step 6.
3. Otherwise separate or generate the layers (sections 3 and 10), write `ambient.json` (section 8) and the provenance records (section 9).
4. `python3 skills/ambient-background-package/scripts/validate_ambient_package.py <package> --qa` must pass. Only the owner sets `status: approved`.
5. Send the owner a strip of frames and a short loop for approval ("for your approval", never final).
6. `build_ambient_timeline.py` builds the one-loop timeline and gates it.
7. `render_fframes_ambient.sh` renders it at 60 fps through fframes. fframes never draws text.
8. `check_ambient_render.py` gates the render: no static seconds, nothing competing, loop seam, photosensitivity.
9. Composite the character and the captions on top (Remotion or cairo, the existing paths), then run `skills/video-qa-gate`.
10. Never publish; the owner says yes first.

## 1. Owner rules
- **Alive, not busy.** Subtle, natural, never metronomic. Birds on randomised paths, flicker from random noise, smoke that drifts and fades, foliage that sways, gentle parallax and camera drift. Nothing may compete with the character or the captions.
- **fframes (CPU, 1.4.4) renders the background at 60 fps and NEVER renders text** (house key ambient.renderer). Captions and text cards stay on Remotion or cairo and are composited on top. Build and rebuild: `skills/anime-character-package/references/FFRAMES-BUILD.md`.
- **Art:** AI image tools generate plates and sprites and the owner approves them (primary); a human artist working from the same brief is the secondary route (house key ambient.art_source). Every plate and sprite has a provenance record. An agent never sets `approved_by_owner` or `status: approved`.
- **Safe zones** at 1080x1920 (house key safe_zones_1080x1920): top, bottom and right strips stay clear of salient motion (section 7). They scale with the width.
- **Photosensitivity:** no flashing above the WCAG 2.3.1 limits; the house limit is stricter (section 12).
- Only licensed, royalty-free, self-made or owner-approved assets. A WW2 still used as input keeps its own source record (`derived_from_still`).

## 2. Package layout
```
backgrounds/<id>/
  ambient.json            manifest (section 8), validated by schemas/ambient-manifest.schema.json
  plates/*.png            depth plates: sky, far, mid, near (RGB or RGBA)
  sprites/*.png           sprite sheets, one row of equal cells (RGBA, straight alpha)
  prompts/*.txt           one prompt file per AI-generated asset group (never a secret)
  originals/              the untouched generator outputs and source stills
```
Templates: `templates/ambient.manifest.example.json`. Smoke-test package: `scripts/make_placeholder_ambient.py` (shapes only, never a deliverable).

## 3. Layer separation (sky, far, mid, near, FX)
| Slot | Contains | Parallax depth | Plate rule |
|---|---|---|---|
| sky | sky, sun, distant clouds | house key ambient.parallax_depth (sky) | opaque, full_bleed, the base |
| far | skyline, hills, distant buildings | (far) | RGBA, cut to its shape |
| mid | the main buildings or scenery behind the action | (mid) | RGBA |
| near | foreground props, ground, foliage edges | (near) | RGBA |
| fx | elements drawn above everything (dust, embers) | the near depth | sprites only, no plate |
- **From one still:** cut it into plates back to front. Where a nearer plate hides a farther one, paint what is behind it (inpaint or regenerate) with enough overlap that the parallax shift never shows a hole. Keep the untouched still in `originals/`.
- **Bleed:** a full_bleed plate must cover the canvas plus the largest camera shift at its depth (validator computes it). Add the bleed by extending the painting, not by stretching.
- Segment with deterministic means (polygons, colour keys, hand masks). Neural background-removal models are not part of this pipeline (the commercial licence firewall in `references/house`).

## 4. The loop (seamless by construction)
- One loop is `loop.length_s` seconds at 60 fps (range and default: house keys ambient.loop_length_s_range, ambient.loop_default_s), a whole number of frames. The renderer plays the loop's frame arrays modulo the loop, so any duration loops without a seam and without a Rust rebuild.
- Everything is periodic over the loop. The generators follow four rules and a check re-verifies them:
  1. noise (flicker, sway, camera, turbulence) uses only integer multiples of 1 over the loop length;
  2. drifting particles (smoke, clouds, dust) live loop/k seconds for an integer k and fade to zero at both ends of their life;
  3. a bird crosses once; its position is a function of (time minus its start) modulo the loop and it is invisible outside the crossing, so a crossing must fit inside the loop;
  4. water tiles scroll a whole number of tile widths per loop; sprite wing and flame cycles run a whole number of cycles per loop.
- Sprite sheets are cells in one row, the first cell at the left. Cell indices change by swaps (holds are random for flames).

## 5. Camera drift and parallax
- `camera.amplitude_px` is the peak shift [x, y] in delivery pixels, at most the share of the width given by house key ambient.camera_drift_pct_of_width_max, and its speed is capped (house key ambient.camera_speed_px_per_s_max_at_1080w, scaled by width/1080). It is a sum of a few random harmonics (house key ambient.camera_harmonics) of the loop, never a constant pan.
- Each slot is shifted by camera x depth, so sky moves least and near moves most. No rotation, no zoom in v1.
- Zero amplitude is an error: a background that does not move at all is not allowed.

## 6. Element kinds
All coordinates are delivery pixels at the delivery size. `region` is [x, y, w, h]. `salience` is "high" for things the eye follows (birds, fire) and "low" for the rest.
| kind | what | required params | notes |
|---|---|---|---|
| birds | flock crossing once per pass, randomised path, wing cycle | count, speed_px_s [lo, hi], size_px [lo, hi], wingbeat_hz [lo, hi]; optional direction ltr, rtl or mixed, wobble_px, spread_s | count and speeds within the house limits (ambient.bird_count_max, ambient.bird_speed_px_per_s_range, ambient.bird_wingbeat_hz_range); sprite has at least 2 wing cells; region = the height band they fly in |
| flicker | fire, lamp, window light: a glow sprite whose opacity, size and position follow random noise | base_opacity, depth; optional components, band_hz, jitter_px, cell_hold_frames | depth and band within ambient.flicker_depth_max and ambient.flicker_band_hz; at least ambient.flicker_components_min random components; redrawn until it is not metronomic (ambient.metronome_autocorr_max) |
| smoke | puffs rising and drifting, growing and fading | count, life_s, size_px, peak_opacity; optional rise_px_s, wind_px_s, grow, turbulence_px | region = where puffs start |
| clouds | big soft sprites drifting slowly, fading in and out over their life | same as smoke | life is the loop or a divisor of it, drift is slow |
| dust | motes wandering | same as smoke | tiny sprites, low opacity |
| sway | foliage, flag, hanging cloth: a sprite rotating about its anchor | angle_deg_max; optional band_hz, opacity | angle within ambient.sway_angle_deg_max; anchor usually [0.5, 1.0] |
| water | a horizontally seamless tile scrolling, with a slight bob and shimmer | speed_px_s [lo, hi], opacity; optional shimmer, bob_px, direction | region spans the full width; tile width and loop fix the exact speed |
Every element has an `id`, a `seed` (reproducible randomness), a `layer` slot (it is drawn right after that slot's plates and moves with that slot's parallax) and a `sprite`.

## 7. Motion rules (what "natural" means here)
1. **Subtle.** Camera drift is a fraction of a percent of the width per second; flicker depth is limited; sway angles are small; nothing rotates the whole scene.
2. **Random, never metronomic.** Several random harmonics, random holds, seeded random paths and start times. A metronome check (autocorrelation after the first zero crossing, window in house key ambient.metronome_lag_window_s) rejects regular pulsing.
3. **Nothing competes.** Whole-frame motion energy stays below the maximum (ambient.motion_energy_max). The manifest declares `reserved_zones` named `character` (where the character stands) and `captions` (the caption band); motion inside a zone may not exceed its ratio of the frame average (ambient.zone_energy_ratio_max). Salient elements (birds, fire) must also stay out of those zones.
4. **Safe zones.** Salient elements sit inside the top and bottom safe strips (birds may cross the right-hand strip while flying; fixed salient elements may not enter it).
5. **Alive in every second.** Each second of the render has a motion energy at or above the minimum (ambient.motion_energy_min_per_s). Continuous slow motion (camera, clouds, smoke, water) provides the floor; bursts (birds) never count on their own.
6. **No pops.** Nothing changes by more than a few pixels per frame while visible (ambient.sprite_step_px_max_at_1080w); opacity changes gradually.
7. **Calm lighting.** Flicker modulates opacity by at most the depth limit and never reaches saturated red-to-black swings. No strobing: section 12.

## 8. Manifest (`ambient.json`)
Required keys: `schema_version` "1.1" (v1.0 still read), `id`, `name`, `status` (draft, review, approved), `scope` ({brand: retro | automatest | school, projects: [...]}), `canvas` ({delivery_width, delivery_height, fps 60}), `loop` ({length_s, seamless true}), `camera` ({amplitude_px [x, y], seed}), `plates` ([{id, kind, file, offset [x, y], full_bleed, provenance}]), `sprites` ([{id, file, cells, cell_size [w, h], anchor [ax, ay], provenance}]), `elements` (section 6), `reserved_zones` ([{name, rect, max_energy_ratio}], `character` and `captions` are mandatory) and `provenance` ({records}). Every moving element also declares `motion` (section 15). Optional v1.1 keys: `style_profile` (painted or retro-pixel) with `pixel`, `presenter_composite`, `dof_blur`. Delivery is 1080x1920 or 1920x1080 (9:16 or 16:9). The JSON Schema is `schemas/ambient-manifest.schema.json`; the validator adds the cross-checks.

## 9. Provenance
One record per asset group, each plate and sprite points at one record whose `applies_to` lists it. `source` is one of ai_generated (needs tool, date, terms_url, terms_checked, prompt_file; keep the original generator files in originals/), human_drawn or hybrid (artist, date), third_party_licensed (terms_url, terms_checked), derived_from_still (derived_from: the source still and where its own licence record lives) or synthetic_test_fixture. `approved_by_owner` is set by the owner only. The skill `ai-generated-asset-provenance` covers reading embedded provenance and quoting the generator's terms.

## 10. AI generation brief (primary route)
Generate with any image tool the owner has approved (check its terms for the project's use first). Tool-agnostic recipe:
1. **Master scene.** One image of the whole scene in the project's style, 16:9 or 9:16 as delivered, large enough to crop at delivery size. Prompt pattern: "<scene>, <time of day>, <palette>, painterly 2D illustration, clean readable shapes, no text, no people unless needed, no watermark, uniform flat lighting that can be split into depth layers". Keep the prompt in prompts/master.txt.
2. **Plates.** Either cut the master by hand into sky, far, mid, near (section 3) or generate each depth as its own image from the master with the instruction "same scene, same camera, only the <depth> elements on a flat <key colour> background, nothing else". Key the flat colour to alpha deterministically (a colour key plus edge decontamination), then check edges at 4x zoom.
3. **Behind-plate fill.** For every occluded region ask for "the same scene without <nearer object>" or inpaint it; the fill must match palette and brush.
4. **Sprites.** One image per element, flat key colour background, all cells of one sheet generated together or edited from one master so the drawing style matches:
   - birds: "side view of a small flying bird, 4 wing positions (up, mid-up, down, mid-down) in a row, silhouette dark, soft edges, flat colour background";
   - fire glow: "soft orange glow, radial falloff, no flame shape" and optionally 3 flame-tongue variants;
   - smoke and cloud puffs: "single soft smoke puff, grey, translucent edges, flat colour background", 3 to 4 variants;
   - foliage tuft, flag, hanging cloth: the object cut from the scene itself, so colours match;
   - water: "seamlessly tileable horizontal ripple strip" (check the left and right edges meet).
5. **Consistency.** One style sentence, one palette and one light direction repeated in every prompt. Reject outputs with text, signatures, watermarks or logos.
6. Record every prompt, tool, version, date and terms check in the provenance records; keep the originals.
7. Send the owner the plate strip and the sprite sheets before building the manifest. Approval is the owner's.

## 11. Human artist brief (secondary route)
Deliver layered PNGs at delivery size plus bleed per section 3, sprite sheets per section 6 and the same provenance fields (artist, date, licence). The artist may paint the behind-plate fills directly. The validator and the QA are the same.

## 12. Render path and QA
**Render.** `build_ambient_timeline.py` writes the one-loop timeline; `codegen_fframes_ambient.py` bakes it into a crate (per-frame transform, opacity and cell arrays, plates and cell PNGs in media/) and `render_fframes_ambient.sh` builds and renders it (x264 intermediate, lossy generation 1; silent). The markup contains no text elements and the codegen refuses to write any (house key ambient.renderer.text_rule). A CPU Pillow preview (`preview_ambient_frames.py`) uses the same arrays; on the fixture the fframes render matched it at about 33 dB PSNR (lossy encode and resampling), which is the transform check.
**Gate (validator, `--qa` adds the render checks):**
| Check | Rule |
|---|---|
| structure and schema | manifest valid, files readable, sheets match cell sizes, plates cover the bleed |
| scope | scope.brand is retro, automatest or school; --for-brand must match |
| provenance | every plate and sprite covered, AI records complete, approved only by the owner |
| camera | amplitude and speed within limits, not zero |
| elements | house limits per kind, salient elements in the safe strips and out of the reserved zones |
| loop closure | steps across the seam look like any other step, no opacity pops, birds cross within the loop |
| flicker | depth, band, enough random components, not metronomic |
| no static frames | every second of the render has motion energy at or above the minimum (mean absolute luma difference between consecutive frames on the energy grid, house key ambient.energy_grid_px) |
| nothing competing | whole-frame energy below the maximum; zone energy ratios within their limits |
| loop seam (render) | the step across the loop boundary is at most the ratio (ambient.loop_seam_ratio_max) times the largest other step |
| photosensitivity | at most ambient.flash_house_max_per_second flashes in any second over a quarter of the frame or more, and never more than ambient.flash_max_per_second; whole-frame luminance included |
**Photosensitivity.** WCAG 2.3.1 (verified against the W3C text, 2026-12-12): content passes if there are no more than three general flashes in any one second, or if the combined flashing area is no more than a quarter of any 10 degree field of view. A general flash is a pair of opposing changes in relative luminance of at least 10 percent of the maximum where the darker image is below 0.80; a red flash is any pair of opposing transitions involving saturated red. The Harding test uses the same limits and is the certified tool for broadcast. `ambient_qa.py` counts opposing relative-luminance changes per pixel in sliding one-second windows on the energy grid (and for the whole-frame mean), treating a quarter of the frame as the area limit. It is a screen, not a certificate; it does not test red flashes (keep fire glows orange and shallow) or patterns. If a background will run on broadcast or at a venue, run the Harding PEAT or equivalent.
**Provisional numbers:** motion energy minimum and maximum, zone ratio, seam ratio, metronome limit and the house flash limit were set on a synthetic fixture and need calibration on real renders (house key ambient.provisional).

## 13. Open questions
Tracked with status, team input and candidate A/B arms in `references/OPEN_DECISIONS.md`.

## 15. Real motion only (hard rule, all brands)
House key ambient.motion_source.
- Every background is **real motion**: real animated frames at 60 fps. Motion comes from discrete animated elements (sprite frame sequences for birds, fire, smoke, flags, water, or procedural generators that pick discrete drawn states) composited in layers.
- **Banned:** mesh or displacement warping of a still, liquify or ripple filters, AI frame interpolation or morphing between stills, Ken Burns zoom or stretch used as animation, depth-map 2.5D parallax warps that smear edges, upscaled or low-quality frames.
- **Camera drift and parallax** may only translate whole layers (whole pixels for the retro pixel profile); they never scale, rotate or warp a layer. A plate declares `motion`: `translate` or `static`.
- **Manifest:** every element has `motion` {source: sprite_frames | procedural, generator or frames, optional stepped_fps}. A key or type named warp, distort, mesh, displacement, liquify, ripple, morph, interpolation, ken_burns, depth_warp, stretch or smear is rejected by the validator (unknown keys are rejected by the schema as well).
- **Render QA gate** (`check_ambient_render.py`, discrete items in `qa.yaml`):
  1. true 60 fps, no duplicated or held frames beyond what the timeline and its declared animation step allow (house keys ambient.qa_motion.duplicate_frame_diff_max, held_run_tolerance_frames, stepped_held_run_max_frames);
  2. warp detector: optical-flow strain on static regions, aligned SSIM of static regions, and scale or shear of the best affine fit (warp_flow_strain_max, warp_static_ssim_min, affine_scale_dev_max, affine_shear_max);
  3. edge smear and resampling blur: edge acutance of the frames against the sharpest source plate, outside declared blur intervals (edge_acutance_ratio_min);
  4. source resolution: nothing is upscaled (source_upscale_max), and the render has the delivery size.
  Test fixtures: a sprite-animated render passes; warped-still, Ken Burns, held-frame and undeclared-blur renders fail (`tests/test_ambient_real_motion_and_scope.py`). Known limit: a very small warp on a very small (about 108 px wide) analysis frame can fall under the strain limit.
- **Subtle motion.** The background stays in the background. Caps (provisional, calibrated later by A/B): motion energy ceiling, speed, element size, count and contrast of moving elements, and the background motion relative to the foreground or presenter (house keys ambient.subtle.*).

## 16. retro style profile and presenter composite
- **retro pixel profile** (`style_profile: retro-pixel`, house key ambient.retro_pixel): 8-bit or retro pixel art matching the retro brand kit; the palette is the retro brand palette or the featured game's palette (`pixel.palette_source`: retro-brand or game), which ties to the typography rule that text colours come from the featured game's palette. Pixel size from the allowed list, palette adherence and partial-alpha limits, uniform pixel blocks, nearest sampling, integer-pixel movement, no rotation, no smooth opacity fades (opacity is on or off), optional stepped animation at a declared stepped fps. The timeline snaps positions to the pixel grid (`ambient_motion.pixelize`).
- **Presenter composite** (`presenter_composite`: silhouette mask at delivery size, face zone, optional eye line and margin; house key ambient.presenter): salient moving elements stay out of the presenter silhouette dilated by the margin, out of the face zone and out of the headroom band (from the top down to the eye line at 0.382 minus the hair-to-eye distance). The background stays readable behind the presenter (readability contrast minimum). An retro package without a presenter composite gets a warning.
- The house rules stay: no static seconds, seamless loop, flash screen, safe zones.

## 17. Optional light depth-of-field blur
House key ambient.dof_blur. When something is in the foreground (presenter, character, text card, B-roll overlay) the background layers may get a deliberate uniform blur, declared in `dof_blur` per foreground interval: id, foreground kind, start_s, end_s, radius_px, ramp_s. Ramps are eased (smoothstep) in and out, within the ramp range, and the radius stays under the light-blur cap. It is a blur, not a warp. The edge-smear and warp checks skip the frames where a declared blur (including ramps) is active, so a declared blur passes and an undeclared blur fails. For retro pixel art the blur applies only to background layers, never to the foreground sprite or text. Declared intervals (including ramps) may not overlap.

## 18. QA items and decisions
`qa.yaml` declares the discrete QA items (id, description, check command or manual flag, threshold keys, severity) for the dynamic checklist builder. Open decisions follow the protocol in `references/OPEN_DECISIONS.md`.

## 14. Sources
- WCAG 2.3.1 Three Flashes or Below Threshold and the definition of general flash and red flash thresholds: https://www.w3.org/TR/WCAG21/#three-flashes-or-below-threshold
- fframes evaluation and the build: `skills/anime-character-package/references/FFRAMES-BUILD.md`.
