---
name: no-source-documentary-broll
description: >-
  Use when a video needs B-roll or a whole narrated film and there is no real footage to draw from (Automatest B-roll, SHAFT and ChaosEngine tutorials, install walkthroughs, launch and feature-announcement videos): research and script gate, free-to-reuse images with a licence row each, voice-timed hits on the spoken word, one continuous camera move over a designed board in Remotion, SFX and captions, with a check at every stage.
---

# No-source documentary B-roll ("cinematic film" method, Remotion edition)

Owner requests t121u to t123u (2026-12-12): research and adopt the "one prompt to a narrated documentary" skill and the motion-design repos from two reels. Research, licences and verdicts: [`research/motion-gen-2026-12-12/RESEARCH.md`](../../research/motion-gen-2026-12-12/RESEARCH.md).

## Use when
- Automatest B-roll where no real source exists; a tutorial, install walkthrough, launch or feature-announcement video that needs pictures around the voice.
- A whole short narrated film (history, how it works, a product story) built only from licensed stills, generated cards, maps, stamps and numbers.

## Do not use when
- There is real footage or a screen recording: cut that instead (`broll-fair-use-sourcing` for third-party clips, `aroll-edit-conform` for the owner's own).
- The opener alone is the job: use `motion-title-openers`.
- Anime characters or ambient backgrounds: the anime skills (Automatest and school projects only, never retro).
- retro: Shorts only for now. This skill's long-form path is for Automatest.

## The method (taken from the public "Cinematic Skill", re-built on our stack)
1. **Story first, then facts.** Research, write the script, fact-check; one idea per line; each line says what the camera shows and who the single hero is.
2. **A beat table the owner approves** before any image, voice or render exists (`scripts/beat_table_lint.py` writes `beats.md` and lints it).
3. **Free-to-reuse images only**, one licence row per image, looked at before use (`scripts/fetch_commons.py`, `scripts/licence_log_check.py`).
4. **Voice first, hits on the word.** Every stamp, number roll and highlight lands on the frame of the spoken word from the final voice's `words.json`; swap the voice and re-derive the frames, never nudge by hand.
5. **One continuous camera** over one board (`templates/CameraBoard.tsx`): position and log-zoom through a C1 spline so it never stops dead; spotlight dims everything but the hero.
6. **Sound and finish**: SFX and music self-synthesised or royalty-free (`retro-sfx-synth`, `retro-bgm-sfx`, vocal-pocket mix), captions from `word-captions-arabic-english`, loudness from `loudness-mastering`.

## Why not install the public skill as is
Its engine is Python + Skia, 16:9, Latin-only text and its own fonts; it has no RTL support and no vertical Short. The method is sound and MIT-licensed, the engine does not fit our stack (vertical, brand-kit fonts, Arabic RTL with inline Latin, safe zones). So the method lives here, the engine is Remotion, and no third-party code is vendored (`THIRD_PARTY.md`).

## Asset rules (hard)
- Images: public domain, CC0, CC BY or CC BY-SA (allowed by the owner, 2026-12-12); `fetch_commons.py` writes the credit line on every row and `credits.md` prints it. NC, ND, fair use, unknown: refused.
- Owner-supplied files need a note saying who supplied them. AI stills need generator and provenance (`ai-generated-asset-provenance`), and are illustration only, never evidence of a real event or a real person.
- A real photo of a real person or a brand logo is a rights question: ask before using it commercially.
- Moving-image clips stay under the B-roll cap (house broll.max_clip_s); stills are exempt. Music and SFX: royalty-free with the licence logged, or self-synthesised.
- Text on the board is typed in screen space inside the safe box; the board title font comes from the brand kit (Automatest: IBM Plex; retro: Handjet).

## Files
| File | Purpose |
| --- | --- |
| `scripts/beat_table_lint.py` | script.json lint (words per second, words per scene, on-screen words, digits, hero, chronology, clip length) and the `beats.md` table |
| `scripts/fetch_commons.py` | Wikimedia Commons search and download with a licence verdict; refuses non-free; appends `photos.json` |
| `scripts/licence_log_check.py` | every image has a valid licence row; writes `credits.md` |
| `scripts/camera_move_check.py` | render check: dead hold, jerk, cut |
| `scripts/procedural_plates.py` | CPU stroke-by-stroke `--stages` plates, zero VRAM |
| `templates/CameraBoard.tsx`, `cameraMath.ts` | the board, the camera spline, stamp and number-roll hits |
| `templates/example/` | composition `CameraBoardExample` (generated placeholder cards, no licence needed) |
| `THIRD_PARTY.md` | read, not copied |

Shared helpers it uses from other skills: `skills/motion-title-openers/templates/brandFont.ts` (the brand kit's title font) and `skills/motion-title-openers/scripts/rog_example_render.sh` (one canonical copy each).

## Steps (shift-left)
1. `script.json` + `photos.json` stub, then `python3 scripts/beat_table_lint.py script.json --target-s <seconds> --out beats.md`. Fix every finding. **Gate: the owner approves beats.md, facts included.**
2. Images one at a time: `fetch_commons.py search`, look at the candidate, `get`. After each: `python3 scripts/licence_log_check.py <project>`.
3. Voice (the real one, or the scratch voice to time the film), then `words.json`; derive hit frames from it.
4. Write the board and the camera keys. Render a 5-second probe of the move (ROG, queue) and run `camera_move_check.py`.
5. 30-second draft. **Gate: the owner watches it.**
6. Final voice, re-derive the hits, SFX and music, captions, full render, `video-qa-gate`. `licence_log_check.py --write-credits` and hand `credits.md` over with the film. Nothing is published without the owner's yes.

## Test renders
Always on the ROG through the watcher queue, one job at a time (`bash skills/motion-title-openers/scripts/rog_example_render.sh no-source-documentary-broll CameraBoardExample`); never heavy renders on the agent box.

## Known limits
- Limits in `camera_move_check.py` are provisional until pinned by an A/B.
- Commons search quality varies; budget a manual look at every candidate.
- Maps and Arabic body documents are not in the first template; add them as new board items, same rules.
