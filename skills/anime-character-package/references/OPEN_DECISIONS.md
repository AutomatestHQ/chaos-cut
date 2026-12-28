# Open decisions: anime character package

Status of every open question for this package. Nothing here is decided until it is recorded as decided.

## Decision protocol
1. **Ask the team first.** An open question goes to the team (Orchestrator, Course Producer, Shorts Director). Team answers are recorded as **team input**, not as a decision.
2. **If the team has no clear answer, run a blind A/B test.** The owner (the owner) judges unlabelled, randomised candidates: shuffled order, recorded seed, hidden key file. Tool: `python3 shared/scripts/blind_ab_pack.py build --out PACK --candidate "label=file" --candidate "label=file" [--seed N]`. The judge receives only the lettered files and `README.md`; the key is `.key-do-not-share.json`.
3. **The owner's pick becomes the house setting.** After the pick, `blind_ab_pack.py reveal --out PACK --pick LETTER` writes `RESULT.json`. Record in this file: the date, the candidates, the seed, the pick and the resulting house key and value.
4. For tools that generate assets, the **licence gate comes before any A/B**: `skills/ai-generated-asset-provenance`. A tool that fails the gate is out, whatever an A/B would show.

## Tool-approval gate (image tools)
A candidate image tool is approved only when, checked on the day of use and never from memory:
- its output is licensed for commercial use;
- it has a defensible training-data story;
- uploading the owner's photos as references is allowed by its terms.
Log a screenshot or copy of the terms per asset in the provenance record. No image tool is approved today.

## Questions

| # | Question | Status | Team input (not a decision) | Candidate A/B arms |
|---|---|---|---|---|
| D1 | Which image tool(s) are approved for character sheets, plates and sprites? | Open. Goes to the licence gate first, then to the owner's blind A/B of the tools that pass. | **Course Producer:** no tested answer. Gate every tool through ai-generated-asset-provenance (commercial use, training-data story, reference uploads allowed). Adobe Firefly passes the first two most cleanly. Check terms on the day of use, log a screenshot per asset. **Orchestrator:** no image tool is approved. `anime-v1-clean-modern.jpg` came from Grok Bot's built-in generator with unrecorded commercial terms; Z-Image is set up on the GPU workstation with an unchecked licence; both need the licence gate. | A: Grok Bot's built-in image generator (licence unchecked). B: Z-Image on the GPU workstation (licence unchecked). C: Adobe Firefly (licence to confirm on the day). Only arms that pass the licence gate enter the blind A/B; the same brief and seed prompt per arm, images lettered and shuffled. |
| D2 | Is the Rhubarb phonetic route good enough for Egyptian Arabic, or should the text-driven Arabic mapper be built first? | Open. No clear team answer, so the owner's blind A/B. | **Course Producer:** untested. Phonetic mode may be acceptable for 6 to 9 visemes; the risk is timing drift on fast speech and long vowels. Keep a text-driven alternative ready: forced-align the script (Montreal Forced Aligner Arabic model or WhisperX word timings) and map letters or phonemes to visemes. Log mouth-closure offsets on b, m and f sounds against the waveform; target about 2 frames at 24 fps (about 83 ms), expressed in ms because rigs run at 60 fps; provisional limit house key anime.mouth_closure_offset_ms_max. **Orchestrator:** Rhubarb is unproven on Egyptian Arabic because its recogniser is built for English. | A: Rhubarb phonetic mode. B: text-driven mapper (forced alignment of the approved script, letters or phonemes mapped to visemes). Settling test: 3 Egyptian Arabic clips of about 15 s each, both methods on each clip, rendered alike, lettered and shuffled per clip, owner picks blind. Measure closure offsets in ms on bilabials and labiodentals. |
| D3 | Live2D automatic audio-to-mouth (Motion-sync, CRI LipSync): allowed or not? | Pending owner decision; not used. The current rule is drawn viseme swaps only. | none yet | not planned; owner decision |
| D4 | Calibrate the provisional QA thresholds (mouth offset window, correlation floor, head step, palette and line-weight warnings; ambient motion energy, zone ratio, seam, flash, warp, edge, subtle caps, blur cap). | Open, provisional values in house-standards. | none yet | A/B of threshold settings on the first real renders, owner judges blind |
| D5 | A durable home for the fframes toolchain (it lives in a studio research folder today). | Open. | none yet | not an A/B; owner or maintainer decision |
| D6 | Is a certified Harding or PEAT photosensitivity pass needed for any venue use? (ambient backgrounds) | Open. | none yet | not an A/B; owner decision |
| D7 | Subtle-motion ceilings and the light blur radius cap for ambient backgrounds. | Open, provisional. | none yet | blind A/B of two or three strengths on the same scene |
| D8 | Rigid-only micro head turn: slide features by different amounts without bending any layer, or stay with tilt and nod only? (LESSONS 3.7) | Open, low priority. The owner has already declined yaw turns for the portrait rig; ask before any build. | none yet | tilt and nod only (current) vs the same plus a small rigid parallax turn; needs ear, nose and hidden-area layers |
| D9 | Layered eye: swapped look-left and look-right drawings, or a rigid iris (with highlights that lag on a spring) clipped by the eye white? Optional two-segment hair locks ride on the same package change. (LESSONS 3.2, 3.3, 3.5) | Open. Needs a check that fframes can clip one layer by another. No clear team answer yet, so blind A/B. | none yet | swapped drawings (current) vs rigid iris in a clip vs the same plus highlight lag |
| D10 | Blink variety: keep the fixed rhythm, or jitter the spacing and add an occasional double blink at a pause (swaps only, never a cross-fade)? (LESSONS 3.4) | Open. Touches house keys under anime.blink_*, which change only by blind A/B. | none yet | fixed spacing (current) vs jittered spacing vs jittered plus a double blink |
| D11 | Brows (and faint upper lashes) drawn again over the fringe, plus an optional fringe-shadow layer? (LESSONS 3.8) | Open. Judge on the real person's fringe. | none yet | current order vs brows over the fringe at partial opacity vs the same plus a fringe shadow |
| D12 | Performance capture: turn a filmed take of the presenter into non-mouth acting cues (blinks, brows, smile, head tilt) quantised to our swaps? Mouths stay on word timing. (LESSONS 3.10) | Open. Needs the person's consent note, a lock entry for the face-landmark model and runtime, and CPU by default or the GPU gate. | none yet | script-derived cues (current) vs captured cues, owner judges blind |
| D13 | How to produce the layers once D1 approves a tool: flat key colour cutting (SPEC section 13), or asking for real transparency, or a multi-pass crop split (body, then head, then eyes)? (LESSONS 3.13, 3.16) | Open. Goes behind the D1 licence gate. | none yet | the three methods on one portrait, judged on edge quality and hidden-area fill |

## Proposed spec changes from LESSONS-langcore-live2d-studio.md
Proposals only. SPEC.md is unchanged by this branch. Each needs the team's input and, where it changes a house setting, a blind A/B first.

| # | Proposed change | From | Notes |
|---|---|---|---|
| P1 | Add a model sheet to the package and to the owner's approval step: front neutral master, the three emotion looks, the mouth chart per set, eye and brow states, palette with hex values, anchor points, accessory call-outs, and a note of what is stylised vs likeness-critical. Side and back views stay optional (tied to D8). | 3.12 | Extends section 13 and the contact sheet. |
| P2 | Hidden-area rules in section 5: head.base skin is painted complete behind features and fringe; the neck extends up under the chin by a distance the team sets; back hair fills behind neck and shoulders; touching pieces overlap past the cut, never a flat edge; a cast shadow that must stay is its own layer. | 3.15 | Pairs with the new qa item hidden_area_pose_sweep. |
| P3 | Manifest field declaring the left and right convention (character right = viewer left, or the reverse), plus a labelled contact sheet. | 3.18 | Pairs with qa item left_right_convention. |
| P4 | Provenance records name the source licence and likeness-consent scope that every derived layer inherits. | 3.19 | Pairs with qa item derivative_licence_scope. |
| P5 | Validator work, built from our own spec: per-layer alpha bounds and master overlap, painted checkerboard and halo detection, speech-island closure cross-check. New house keys for the tolerances first; a qa.yaml never holds a number. | 3.9, 3.14, 3.16 | The qa items are manual until the scripts exist. |
| P6 | Authoring notes for the artist and AI routes: crop order for a portrait split, eye wide enough in the crop, state transparency and the canvas lock at the start of a layer prompt, visible pixels unchanged and hidden pixels painted. Written in our own words. | 3.13, 3.17 | Prompt use waits for the D1 gate. |
| P7 | Evidence note for D2 and D3: a non-neural, text-plus-waveform lip-sync class exists (our D2 text-driven mapper is the same family). It does not answer D3. | 3.9 | No decision implied. |

## Record of decisions
| Date | Question | Candidates | Seed | Pick | House key and value |
|---|---|---|---|---|---|
| 2026-12-12 | Do anime-character Shorts follow the B-roll formula? | full B-roll formula vs exemption | owner decision, not an A/B | full B-roll formula, no exemption | anime Shorts use the same B-roll density, split layout and fair-use rules (broll.max_clip_s 3 s, licence log) as every Short; templates/check_plan.py fails an automatest-anime-short plan below the density. Decided by the owner. |
