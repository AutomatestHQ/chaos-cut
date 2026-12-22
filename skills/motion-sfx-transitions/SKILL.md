---
name: motion-sfx-transitions
description: >-
  Use when whooshes, hits and UI ticks must land on the transition and reveal frames of a Remotion motion graphic (title opener, B-roll board, launch or tutorial video): cue list from the same timing as the picture, licensed sounds (self-synthesised by default for retro, Openverse CC0, PD or CC BY with an automatic credit line), sample-accurate placement in Remotion, alignment and loudness checks.
---

# Motion SFX on the exact frame (Remotion)

Owner request pt131u (2026-12-12): explore the sound-effect tools from the Moatassem.ai reel for motion graphics and transitions. Research and verdicts: [`research/motion-gen-2026-12-12/RESEARCH.md`](../../research/motion-gen-2026-12-12/RESEARCH.md) (section "Round 2: SFX tools").

## Use when
- A motion piece needs sounds on its picture events: an opener's entrance and emphasised words, a board's camera arrivals, a wipe.
- You need a recorded whoosh or hit the synth kit cannot make, from a free-to-reuse source.

## Do not use when
- Music beds and the voice mix: `retro-bgm-sfx` and `bgm-vocal-pocket-mix`. retro Shorts keep the self-synthesised kit (`retro-sfx-synth`) as the default source; Openverse only when the 8-bit kit has nothing that fits.
- Final loudness: `loudness-mastering` (this skill calls it, it does not replace it).

## Sources, in order
1. **Self-synthesised** (`retro-sfx-synth/scripts/synth_sfx.py`): own work, no licence row beyond "own work". Default for retro.
2. **Openverse** (`scripts/openverse_fetch.py`, api.openverse.org, anonymous): only CC0, public domain mark and CC BY (credit line written automatically); NC, ND, SA and unknown are refused at fetch. Every file gets a row in the project `sfx.json` with sha256 and credit.
3. **earshot** (MIT, CPU, renders sounds learned from CC0 and public-domain recordings; output is yours without credit): installed and wrapped by `skills/earshot-sfx` (render, check, licence row in the same `sfx.json`). Use it for realistic foley, UI and impact sounds; place the files with this skill.
Never rip a sound from a game, an OS or a brand.

## Steps (shift-left: licence at fetch, alignment at placement, loudness at mix)
1. **Fetch** (rights stage). `openverse_fetch.py search "whoosh"`, listen or measure, then `get <id> --id whoosh1 --project <proj>`. A refused licence stops here.
2. **Cue list** (compose stage). `opener_cues.py lines.json --sounds whoosh=sfx/whoosh1.mp3,hit=sfx/sfx_blip.wav --out public/data/sfx_cues.json` writes cues from the opener's own timing (same stagger maths as `openerMath.ts`, checked by a test), each one house `sfx_mix.first_transient` after its picture event. Run `sfx_align_check.py` placement rules (`placement_findings`: not before the picture, same-sample gap, hits per 10 s) on the list before rendering.
3. **Place** in Remotion with `templates/SfxTrack.tsx` (one `<Sequence from={frame}>` + `<Audio>` per cue; role gains whoosh, impact, ui).
4. **Render** the short piece on the ROG through the queue (`skills/motion-title-openers/scripts/rog_example_render.sh motion-sfx-transitions OpenerWithSfxExample`), then `sfx_align_check.py RENDER.mp4 cues.json --sfx-root public`: each onset within the tolerance of its frame.
5. **Mix and master** (mix stage). Voice first; SFX under the voice by the house role offsets; then `loudness-mastering/scripts/master_linear.sh` to the house target; then `mix_loudness_check.py FINAL.mp4 [--voice V.wav --sfx S.wav --role whoosh]`.
6. Log every Openverse row's credit in the episode licence log and the description credits.

## Files
| File | Purpose |
| --- | --- |
| `scripts/openverse_fetch.py` | search/get with licence verdict, credit line, sha256, duration cap |
| `scripts/opener_cues.py` | cue list from the opener lines and the house timing |
| `scripts/sfx_align_check.py` | placement rules on the cue list and onset alignment on the rendered audio |
| `scripts/mix_loudness_check.py` | integrated loudness, true peak, SFX-under-voice offset |
| `templates/SfxTrack.tsx` | frame-exact placement in Remotion |
| `templates/example/` | `OpenerWithSfxExample`: the title opener with an entrance whoosh and hits on the emphasised words |
| `THIRD_PARTY.md` | tools read, licences |

## Known limits
- Alignment and loudness tolerances are provisional (printed in each report) until pinned by an A/B.
- A whoosh with a long quiet swell cannot be confirmed by the alignment check (its start has no level to match). Start the file at its loudest point (about 30 ms before) with a short fade-in; the demo does this.
- The example has no voice, so the SFX-under-voice check runs only when stems are given.
