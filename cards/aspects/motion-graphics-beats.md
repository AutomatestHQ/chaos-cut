---
name: motion-graphics-beats
description: >-
  Use when a Remotion Short needs motion beats: spring punch-in, kinetic word pop, staggered phrase, 8-bit pixel dissolve, impact shake and an SFX on each beat, words docked off the face and chest logo.
owns: [motion, style_packs]
owner: Shorts Director
---
# Aspect card: motion-graphics-beats

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value.

## Inputs
- Remotion project from `skills/remotion-vertical-short/templates`
- Self-synthesised SFX kit

## Params (house keys)
| Key | What |
| --- | --- |
| `motion.exit_to_entrance_ratio` | exit duration as a fraction of the entrance |
| `motion.word_stagger_ms` | stagger between words |
| `motion.next_element_start_pct_of_previous` | overlap: next element starts at this % of the previous |
| `motion.spring_damping_ratio_premium` | damping ratio for a premium (non-cartoon) feel |
| `motion.no_spring_on` | properties never animated with a spring |
| `motion.busy_remove_fraction` | when a review says busy, remove this share of motion |
| `motion.time_quantise` | how clip and beat times map to frames |
| `style_packs` | the brand style layers (look, effects to keep, SFX) a brand kit selects with `style_pack` |
| `motion.loop_seam_max_ratio` | last-to-first step of a loop, as a multiple of the median frame step |
| `motion.seamless_loop` | how to build a mathematically seamless loop (phase form, harmonics, default length, check) |

## Rules
- Punch-in 1.00 -> 1.08 (at most 1.12) on a spring, origin at the eyes; shake at most 10 frames; pixel dissolve about 10 frames on topic shifts only, never over the payoff.
- Retention basis [6][7][8] in the findings.

- Remotion 3D (`@remotion/three`) on a GPU-less box: render with `--gl=swangle`; the default ANGLE backend fails there (`render_short.sh` picks it automatically, override with `REMOTION_GL`).

### Top-10 repo lessons (adopted; evidence in `references/house/repo-study-top10.md`)
- Remotion (remotion-dev/skills is authoritative): animate only from `useCurrentFrame()` + `interpolate()`/`spring()`; no CSS transitions or Tailwind `animate-*`; `<OffthreadVideo>`/`@remotion/media` for footage; `<ThreeCanvas>` driven by the frame, never `useFrame()`; transitions shorten the timeline (two 60f scenes + 15f fade = 105f), overlays do not; `calculateMetadata` for data-driven length.
- Timing grammar: exits at `motion.exit_to_entrance_ratio` of the entrance; words staggered `motion.word_stagger_ms`; next element starts at `motion.next_element_start_pct_of_previous` of the previous (HyperFrames motion.md).
- Springs by damping ratio `motion.spring_damping_ratio_premium` for brand beats (playful 0.4-0.6 only for pixel companion gags); never on `motion.no_spring_on` (HyperFrames motion.md; Remotion spring map in remotion-to-hyperframes timing.md).
- If any reviewer says busy, cut `motion.busy_remove_fraction` of the motion rather than adding more (HyperFrames review.md). Times follow `motion.time_quantise` (a rounded-up time lands one frame late: HyperFrames reverse-any-video, ghost-editor).
- SFX belong to visible graphic events, not to every cut (Herk MOTION_PHILOSOPHY, ghost-editor sound-and-memes).
- With music, cuts and beat actions land on the beat grid (beat length in frames = fps x 60 / BPM; keep the exact fraction, a rounded beat drifts) (HyperFrames motion.md, video-shotcraft beat sync).
- To study a reference stinger, rebuild it as an editable composition and render a side-by-side against the original before reusing the idea (blixvip/MotionClone workflow; ideas only).
- **Style comes from the brand kit:** read `style_pack` from the brand kit and use that entry of `style_packs`; do not write brand style rules anywhere else. The formula (beats, B-roll, layout, mascot) is the same for every brand (`shorts-formula` card).
- **`retro-8bit`:** push 8-bit and retro game vibes as far as the pack allows in every motion graphic and effect, and keep BOTH the v2 effects (`keep_v2_effects`) and the v3 effects (`keep_v3_effects`).
- **`automatest-tech`:** the same formula with Automatest theme and branding, fewer 8-bit gaming elements and more futuristic tech, automation and AI motion graphics (the pack's `effects`), still on the Automatest brand kit and never retro assets.
- **Face keep-out:** no graphic, callout, sprite or caption from any pack may overlap the face keep-out (`framing-safe-zones` card, gate in `qa-gate`).
- On an retro Short, each spoken idea gets a motion graphic whose title names that idea, and that graphic is on screen while the line is spoken. A sprite, a prop, or a late badge does not cover the line. Counting overlay kinds and spacing is not enough.

### agy anime-broadcast lesson: seamless loops (evidence in `references/house/agy-anime-lessons.md`)
- Animated plates, backgrounds and idle loops repeat, so build them periodic, not hand-trimmed: every drifting element uses a phase from `motion.seamless_loop` and every oscillation an integer number of cycles per loop, so frame N equals frame 0 exactly. The agy B-roll loops were built this way (720 frames at 60 fps, verified in its source); its listening loops were not (hand-built to "feel" continuous), so measure every loop with `loop_seam_check.py` (`motion.loop_seam_max_ratio`).

## Commands
```bash
python3 skills/video-qa-gate/scripts/loop_seam_check.py loop.mp4
cp skills/motion-graphics-beats/templates/Beats.tsx remotion/src/   # imports ./theme and ./fonts
```

## Do not use when
- Captions for every word: captions-ar-en card.
- Project setup or render: encoding-delivery card and `skills/remotion-vertical-short`.

## QA checks
- [ ] one effect per beat, never on the face, and overlap with the face keep-out is 0
- [ ] only effects of the brand kit's `style_pack` are used (retro keeps both its v2 and v3 effects)
- [ ] words in the callout dock, never over the chest logo
- [ ] connected Arabic in a still
- [ ] SFX ducked under the voice
- [ ] no CSS transition/animate classes in the Remotion source (grep)
- [ ] exits shorter than entrances; no spring on opacity or colour
- [ ] every looping clip passes `loop_seam_check.py`

## Level 3 detail (scripts, templates, field lessons)
- `skills/motion-graphics-beats/templates/Beats.tsx`
- `skills/retro-sfx-synth`
- Rapid-catalog (`N`-in-`40s`) 9:16 archetype (owned by `shorts-formula` card, keys `shorts_formula.rapid_catalog`): `shared/scripts/rapid_catalog_layout.py` and `shared/scripts/shorts_screen_center_gate.py --check-rapid-catalog` (companion packages resolved via `$CHAOSCUT_BRAND_OVERLAY_PATH`).
- Torn-paper collage explainer (14 arcs, 10 single-key `style_world` presets, seeded deckle mask, `ShadowCache`, `12fps`-on-`30fps` stop-motion holds, dual-plate `#00B140` chroma-key/despill into `podcast_voice_isolator.py --studio-dereverb` + two-pass `master_linear.sh`): `shared/scripts/collage_explainer_engine.py` (keys `explainer.collage_explainer`).
- [ ] collage explainer passes `validate_arc_plan` (hook within `explainer.collage_explainer.hook_max_s`, no adjacent camera repeat, C-roll `anchor_freeze`, 0 dropped A-roll beats, 0 vendor watermark) and `12fps`-on-`30fps` holds
