# Open decisions: ambient background package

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

## Record of decisions
| Date | Question | Candidates | Seed | Pick | House key and value |
|---|---|---|---|---|---|
| (none yet) | | | | | |
