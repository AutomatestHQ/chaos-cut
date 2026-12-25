---
name: retention-editing
description: >-
  Use when cutting or reviewing a Short or TikTok for retention: moving frame 1, cold open, first cut early, a visual change every few seconds on topic shifts, loopable ending, YouTube Shorts facts.
owns: [cold_open.min_s, cold_open.house_s, cold_open.voice_from_frame0, cold_open.frameless_title, retention, end_card]
owner: Shorts Director
---
# Aspect card: retention-editing

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value.

## Inputs
- Word-timed transcript
- Beat sheet

## Params (house keys)
| Key | What |
| --- | --- |
| `cold_open.min_s` | minimum cold-open length |
| `cold_open.house_s` | house cold-open length |
| `cold_open.voice_from_frame0` | voice allowed from frame 0? |
| `cold_open.frameless_title` | frameless kinetic cold-open typography with radial vignette instead of a rigid dark box over an animated background |
| `retention.frame0_flat_allowed` | may frame 0 be flat/black/logo-only (it is the feed thumbnail) |
| `retention.visual_hook_by_s` | text + motion hook visible by this time, inside the silent cold open |
| `retention.dead_stretch_max_s` | longest stretch with nothing changing |
| `retention.face_on_screen_min_pct` | presenter share of runtime (talking-head Shorts) |
| `retention.fullscreen_broll_max_pct` | full-screen B-roll share of runtime |
| `retention.punchy_transitions_max` | whips/zoom-blurs per Short |
| `retention.card_every_s` | one info card per this many seconds under a minute |
| `retention.openings_to_compare` | cold-open variants built and compared on stills before picking |
| `retention.jump_cut_air` | how to restore air on over-tight joins |
| `retention.speaker_only_max_s` | longest presenter-only stretch with no overlay or cut |
| `end_card` | end-card series-subtitle policy (`show_series_subtitle`, `banned_subtitles`) |

## Rules
- YouTube Shorts: success = Stayed to watch vs Swiped away [27][28]; up to 3 min [29]; title at most 100 characters [30]; Test & Compare does not work on Shorts [31].

### Top-10 repo lessons (adopted; evidence in `references/house/repo-study-top10.md`)
- Frame 0 is the thumbnail in the feed: never flat, black or logo-only (`retention.frame0_flat_allowed`); the silent cold open carries a big text line plus motion by `retention.visual_hook_by_s` (HyperFrames story.md, ffmpeg-skill check.py, OpenMontage short-form). The voice still waits for `cold_open.min_s`: every repo starts voice at frame 0, we keep the house rule (no measured retention data says otherwise; see `references/house/repo-study-top10.md`, "Measured test").
- Build `retention.openings_to_compare` cold-open variants and pick on stills (Herk short-form-edit hook gate: "in the first 3 seconds is someone convinced to watch to the end?").
- Fail any stretch longer than `retention.dead_stretch_max_s` with nothing changing (HyperFrames `dead_stretch`/`sweep_static`).
- Talking-head budgets: presenter on screen at least `retention.face_on_screen_min_pct`, full-screen B-roll at most `retention.fullscreen_broll_max_pct`, at most `retention.punchy_transitions_max` whips; hide jump cuts with a shot-size change, not a zoom on every cut (ghost-editor references/broll.md).
- Silence cuts keep breath (about 0.14-0.24 s by context, Herk cut-silences); when a join is far tighter than the speaker median, restore air per `retention.jump_cut_air` (Herk video-storytelling). Never speed the voice up.
- Long-video to Short mining (claude-shorts rubric): score hook 30 / coherence 25 / emotion 20 / value 15 / payoff 10, penalise segments with more than 30% filler, never start mid-sentence or with "as I mentioned".
- Open and close on the presenter without freezing any presenter frames: cut cleanly to B-roll, end card, or clean trim on the last live moving frame before the presenter stops moving or looks down (never hold or freeze a still frame); no presenter-only stretch longer than `retention.speaker_only_max_s`; overlay text is key words, never the sentence (iart-ai motion-skills talking-head rhythm).
- Cold-open menu that keeps the voice rule: in medias res (something already moving on frame 1), "sound first" (an SFX hit, then the picture a beat later), or a giant edge-cropped word (bang-motion opener-konsep.md, ghost-editor kinetic hook).
- **Frameless kinetic titles over animated backgrounds (`cold_open.frameless_title`):** render cold-open and end-card typography directly over an animated studio background (`AnimatedStudioBg`, CRT glow shimmer, subtle distant ambient flicker, rising motes) with a soft radial contrast vignette instead of wrapping the title in a rigid dark bordered box, and never leave frame holds on a static frozen still (`qa_thresholds.background_motion_min_mean_abs_diff`).

## Commands
```bash
PLAN_JSON=plan.json bash skills/video-qa-gate/scripts/qa_gate.sh final.mp4   # cold open read from the composition export
```

## Do not use when
- Long-form 16:9 (different pacing; Test & Compare works there).

## QA checks
- [ ] frame 1 moves and shows one big text line
- [ ] first cut by about 1.5 s
- [ ] a visual change every 2-3 s on topic shifts
- [ ] last frame echoes the first (loop)
- [ ] frame 0 is not flat/black/logo-only and shows the hook text
- [ ] no dead stretch longer than `retention.dead_stretch_max_s`
- [ ] presenter share and full-screen B-roll share inside the `retention.*` budgets

## Level 3 detail (scripts, templates, field lessons)
- `skills/short-cold-open`, `skills/short-ending-freeze`, `skills/end-card-stinger`
- `skills/shorts-retention-editing` (stub)

### Shorts clipping, metadata, and splice landing
- **Span hygiene:** No negative or mocking tone about any country, nationality, or group; trim it or flag with quote and timestamps. Publishable spans start after the last price word and contain no uncleared private names; ban-scan the SRT for prices/currencies before sign-off.
- **Hooks & undercards:** Tag a Short as Q&A only if the first 2 s show the question as spoken (otherwise use a viral/hook tag). Hook cards must match spoken content verbatim (a brief meta lead-in up to ~1.5 s is allowed if the spoken claim follows immediately). Keep brand lower-thirds/undercards continuous through transitions so they never blank during a crossfade.
- **Loudness:** Follow the house loudness keys in `shared/house-standards.json` (`loudness.integrated_lufs` and `loudness.true_peak_max_dbtp`, via `skills/loudness-mastering/SKILL.md`); ignore a legacy -16 LUFS default when the house brief targets `loudness.integrated_lufs`.
- **Metadata & waivers:** If a `metadata.csv` tracker is used, preserve CRLF line endings (`\r\n`) on every write and keep row states one-way (`draft` -> `signed - not uploaded` -> `scheduled`). Transcript diffs above the agreed threshold (for example 12 %) require an **owner** waiver; an agent's waiver is not a waiver.
- **Splice landing:** After each cut, the land cue must not open on a dangling binder pronoun (keep the antecedent in prior kept speech or use a self-contained opener). Avoid landing on an orphan English fragment after an Arabic mid-clause cut, and prefer mid-gaps <= 0.40 s when splicing.
- **After sign-off:** Do not re-render already-signed or uploaded Shorts for cosmetic bidi quirks (for example a percent sign placement); reserve re-renders for meaning-breaking issues. Because YouTube cannot swap a Short's file in place, only after the owner explicitly says OK: upload the fixed Short, schedule it, and delete the old one.
