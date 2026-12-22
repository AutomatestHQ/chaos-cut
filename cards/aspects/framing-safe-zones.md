---
name: framing-safe-zones
description: >-
  Use when placing the presenter, text, HUD or mascot in a 1080x1920 frame: measured face zone, callout dock, headroom and the platform safe zones.
owns: [safe_zones_1080x1920.top, safe_zones_1080x1920.bottom, safe_zones_1080x1920.right, safe_zones_1080x1920.left, safe_zones_1920x1080, framing]
owner: Shorts Director
---
# Aspect card: framing-safe-zones

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value.

## Inputs
- Composited presenter plate
- Brand kit `layoutPx` (measured face zone)

## Params (house keys)
| Key | What |
| --- | --- |
| `safe_zones_1080x1920.*` | platform UI margins (px) |
| `safe_zones_1920x1080.*` | horizontal 16:9 text margins (px), plus `youtube_hosted_bottom_min` (bottom margin for 16:9 video hosted on YouTube, where the player's progress bar and controls cover the bottom strip); the vertical UI zones do not apply to landscape frames, and edge HUD bars are exempt from the margin but not from alignment (text_alignment gate) |
| `framing.face_keepout` | the face keep-out: box (face plus hair margin), what must stay out, overlap limit |
| `framing.screen_center_1080x1920` | symmetric horizontal and vertical screen-center framing bounds, tolerances, mindmap inner margins, companion alcove, and pre-GPU crosshair preview gate |
| `framing.split_headroom` | top/bottom split: head and hair in the top panel, headroom as a percentage of the panel |

## Rules
These apply to ALL Shorts and every media type with a presenter (retro, Automatest, unbranded, future brands); media cards link here and never restate them.
- **Face keep-out (`framing.face_keepout`):** no overlay (graphics, callouts, sprite or mascot, captions) may overlap the presenter's face keep-out: the head+hair box TRACKED PER FRAME from the presenter alpha in final-frame coordinates (`presenter_track.py`) plus the house margin, so punch-ins, shakes and head moves are covered. Overlap is exactly 0 on every frame the overlay is visible, checked twice: the overlays list exported from the composition, and a pixel diff of the final against an overlay-free render (catches an overlay missing from the list). An empty or missing list FAILs.
- **Split headroom (`framing.split_headroom`):** in the top/bottom split the presenter's full head and hair stay inside the top panel, with headroom of at least the house percentage of the panel height on every frame of a split beat (that percentage is the FAIL line); the head also stays off the left/right frame edges, the chin stays above the divider, and a split beat without the presenter fails. Hair already cut by the camera (opaque alpha on the source plate's top edge) is reported as `SOURCE_CROPPED_HAIR`: a reshoot, not an edit fix. No waiver for tight sources.
- **Headroom band and eye line (`framing.headroom`, `framing.eye_line`):** more headroom is NOT better. The eye line (YuNet eye y, or the face-box top plus `framing.eye_line.face_box_eye_offset_frac` of the face-box height), measured from the top of the frame or top panel as a fraction of the panel height, stays inside `min_frac`..`max_frac` around the golden-section target `target_frac`. Headroom (panel top to top of hair) has a minimum (`min_frac` of the panel in the split, `full_frame.min_px` full-frame; text stays inside the top safe zone) and a maximum (`max_frac`). Outside either band FAILs in `headroom.py`. Hair cut by the camera on the source plate stays a `SOURCE_CROPPED_HAIR` reshoot flag. Headroom band (golden-ratio eye line) set by Shorts Director under the owner's 2026-12-12 delegation.
- When the raw take already fails headroom, eye line, or head bob for the whole Short, record the shoot note before restore and do not spend another full render trying to edit that source limit. Thresholds stay unchanged.
- Callouts, chips and captions go in the dock or the safe bands; if the chin reaches the caption dock, move the overlay, never the face rule.
- Layout auto-fit uses the head envelope (`LAYOUT_FACE_BOXES`, else `work/source_face_boxes_full.json`). The inset YuNet file in `MATTE_FACE_BOXES` is only for the matte flicker gate.
- **Split captions and docks:** when a top/bottom split beat shows gameplay below `SPLIT.bottom`, keep the caption plate straddling the split divider seam (`captions.split_seam_clearance_px_max`, `captionLayoutForChunk` / `captionBox(g, "split")` in `layout.ts`) instead of the bottom presenter safe line so the lower gameplay footage stays unobstructed. Compact split callout docks sit strictly between the measured face bottom and the seam caption top, and the mascot sits in the safe lower band below the seam caption on split shots without competing callouts.
- **Symmetric horizontal centering (`centerSafeBox`):** Because `safe_zones_1080x1920` reserves `right: 144` px for platform UI icons (`left: 0`), centering boxes across `0..936` pushes them `72 px` left (`x=468`). Centered popup cards (`CalloutDock`), `ColdOpen`, `EndCard`, and caption plates MUST center around the frame midline `x=540` using symmetric margins (`x=144..936`, `w=792`) so both edges clear platform UI safely while staying dead-center visually, and avoid placing `CalloutDock` and `pixel companion` on the same horizontal row.

- **True two-axis screen-center framing, mindmap clamping & companion alcove (`framing.screen_center_1080x1920`):** Every vertical Short phase (cold open, full-frame presenter or motion-graphics body, top/bottom split B-roll, and spoken outro) must sit dead-center on `framing.screen_center_1080x1920.target_cx_px` and `framing.screen_center_1080x1920.target_cy_px` within `framing.screen_center_1080x1920.center_tol_cx_px` / `framing.screen_center_1080x1920.center_tol_cy_px`, using `framing.screen_center_1080x1920.stage_x_bounds_px`, `framing.screen_center_1080x1920.body_y_bounds_px`, and `framing.screen_center_1080x1920.spoken_outro_y_bounds_px` (never shifting the whole card stack left onto asymmetric platform safe-zone bounds). Radial/pentagon mindmap nodes clamp horizontally inside `framing.screen_center_1080x1920.mindmap_inner_margin_min_px` with bottom-pair separation at or above `framing.screen_center_1080x1920.mindmap_bottom_pair_sep_min_px`, transparent companion sprites stay inside `framing.screen_center_1080x1920.pixel_companion_alcove_px` with lower-row stage cards kept at or left of `framing.screen_center_1080x1920.pixel_companion_left_content_max_x_px`, and renderers run a local crosshair preview dry-run (`framing.screen_center_1080x1920.local_crosshair_preview_required`, `shared/scripts/shorts_screen_center_gate.py`) before GPU dispatch.

## Commands
```bash
CAPTIONS_JSON=caps.json PLAN_JSON=plan.json OVERLAYS_JSON=overlays.json CLEAN_RENDER=clean.mp4 \
  ALPHA_VIDEO=alpha_final_coords.mkv SOURCE_ALPHA=plate_alpha.mkv SPLIT_PANEL=Y0:Y1 SPLIT_BEATS=S0:S1,... \
  bash skills/video-qa-gate/scripts/qa_gate.sh final.mp4   # render_short.sh runs this for you
```

## Do not use when
- Full-screen B-roll with no person: callouts may go elsewhere (still inside the safe zones).

## QA checks
- [ ] no overlay (graphics, callouts, sprite, captions) over the tracked face+hair keep-out: declared overlap 0 and pixel diff clean
- [ ] top/bottom split: full head and hair in the top panel, headroom at the house percentage or more on every frame; SOURCE_CROPPED_HAIR only as a reshoot flag
- [ ] eye line and headroom inside the house bands (not too high, not too low) on every presenter frame
- [ ] no vertical presenter bounce against the background (`framing_stability.py`; stabilise the plate if it fails)
- [ ] every caption box inside the safe zones (`CAPTIONS_JSON` gate)

## Level 3 detail (scripts, templates, field lessons)
- `skills/presenter-framing-vertical` (PresenterFrame, canonical CalloutDock)
- `skills/remotion-vertical-short/templates/theme.ts` (SAFE, FACE_ZONE, DOCK)
- **YouTube 16:9 bottom progress-bar clearance & INPUT-LIMITED boundary:** keep horizontal 16:9 text and graphics above `safe_zones_1920x1080.youtube_hosted_bottom_min` (`>= 96 px`) so player controls never cover them. When a framing defect is proven unfixable in the raw camera take, emit an `INPUT-LIMITED` warning with shoot feedback rather than loosening house thresholds; defects introduced by downstream processing always block.
