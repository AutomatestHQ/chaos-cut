---
name: video-producer
license: Apache-2.0
description: Use when planning, producing, restoring, captioning, dubbing, mastering or reviewing any video with ChaosCut by Automatest across Mohab's channels (OMG Shorts, Automatest Shorts and courses, dubs, avatars). Single entry point; it routes to one playbook, which loads stage skills only when a stage needs them.
---
# ChaosCut - by Automatest (entry point)

ChaosCut (by Automatest) is the unified portable studio repo for all of Mohab's video work. Quality comes from the repo plus the ChaosEngine harness, not from the agent: follow the playbook and gates exactly, whichever agent or model you are.

## How to start
1. Run the harness entry (`python3 .chaos-engine/tool.py entry --full`, or the user-level install) and its doctor.
2. Read [`references/house/agent-working-model.md`](references/house/agent-working-model.md) and [`skills/iterative-production-loop/SKILL.md`](skills/iterative-production-loop/SKILL.md) before any change or render (mandatory staged checkpoints, immutable vN loop, fail triage, retro).
3. `export VP=$PWD` (this checkout). Read [`shared/house-standards.json`](shared/house-standards.json): every house number lives there.
4. Pick ONE media card below (Level 1). Load nothing else yet.
5. The media card lists the aspect cards (Level 2) in order; each aspect card is the only home of its rules and numbers.
6. Aspect cards point to scripts, templates and field lessons in `skills/` (Level 3). Open those only when the step needs them.

## Setup on a new machine

The repo is self-contained: [docs/setup/INSTALL.md](docs/setup/INSTALL.md) (step by step, Ubuntu/Debian first, notes for Fedora, Arch, macOS, WSL2), [docs/setup/PREREQUISITES.md](docs/setup/PREREQUISITES.md) (every tool, library, model and font with pin, licence, size, source), [docs/setup/ACCOUNTS.md](docs/setup/ACCOUNTS.md) (accounts and secrets by name only).

- One entry point: `scripts/setup/bootstrap.sh --profile minimal|gpu|extras|all [--dry-run] [--allow-sudo]`
- Models, binaries, fonts (sha256-verified): `python3 scripts/setup/fetch_models.py --profile <p>` (missing locked weights auto-fetch at runtime via `--only <id>`; set `CHAOSCUT_NO_AUTO_FETCH=1` to opt out)
- Check everything: `python3 scripts/setup/doctor.py --profile <p>` (PASS/FAIL with a one-line fix)
- Agent steps for a new machine: [`skills/environment-preparation/SKILL.md`](skills/environment-preparation/SKILL.md)

## Level map
| Level | What | Where |
| --- | --- | --- |
| 0 | This file: what, how to start, router | `SKILL.md` |
| 1 | Media card per output type: ordered links + overrides | `cards/media-types/*.md` |
| 2 | Aspect card per editing aspect (only home of its rules) | `cards/aspects/*.md`, index in [`references/house/router.md`](references/house/router.md) |
| 3 | Skills (scripts, templates, lessons), house numbers | `skills/*/`, `shared/`, `references/` |

## Task Router
| Output | Level 1 media card | Owner |
| --- | --- | --- |
| OMG gaming Short, mode `omg-shorts` (9:16) / OMG long-form story (16:9) | [`cards/media-types/omg-short.md`](cards/media-types/omg-short.md) / [`omg-long-form-story.md`](cards/media-types/omg-long-form-story.md) | Nova |
| **"Generate a voiceover using my voice to this script"** (English clone, real reference clip, ROG GPU, upload to a new private Drive folder) | [`skills/mohab-voiceover-from-script`](skills/mohab-voiceover-from-script/SKILL.md) | Omar |
| **"Produce that voiceover into an Automatest video" / "Produce this Automatest video" + a Drive folder** (launch/teaching video or horizontal Short; audio+transcript = anime Mohab, video = footage presenter) | [`skills/automatest-video-from-drive`](skills/automatest-video-from-drive/SKILL.md) (locked formula: `episodes/chaosengine-launch-2026-12-15`) | Omar |
| Automatest Short, mode `automatest-shorts` (9:16) / course, mode `automatest-training` (16:9) | [`cards/media-types/automatest-short.md`](cards/media-types/automatest-short.md) / [`automatest-course.md`](cards/media-types/automatest-course.md) | Omar |
| Script or announcement in Mohab's voice, then audio with his approved clone | [`skills/mohab-speaking-style`](skills/mohab-speaking-style/SKILL.md) then [`skills/mohab-voice-narration`](skills/mohab-voice-narration/SKILL.md) | Omar |
| Dub, translate, voice clone | [`cards/media-types/dub-localization.md`](cards/media-types/dub-localization.md) | Omar / Karim |
| Avatar: anime/cartoon, digital twin, pixel companion | [`anime`](cards/media-types/avatar-anime-cartoon.md) / [`twin`](cards/media-types/avatar-digital-twin.md) / [`pixel`](cards/media-types/avatar-pixel-companion.md) | Omar / Karim |
| Unbranded Short or long-form | [`cards/media-types/unbranded.md`](cards/media-types/unbranded.md) | shared |
| One aspect or one skill directly | [`references/house/router.md`](references/house/router.md) | shared |

## Non-negotiables (details in the aspect cards)
- Loudness: master with `skills/loudness-mastering/scripts/master_linear.sh`, gate with `skills/video-qa-gate/scripts/qa_gate.sh`. Never ship a single-pass `loudnorm` master.
- Never publish, upload or post without the owner's explicit yes. Deliveries the owner asks for go to Drive.
- Arabic renders with connected glyphs; LTR terms are isolated inline. Safe zones come from the house file.
- Fair-use B-roll only (length: `cards/aspects/broll-licensing.md`); music and SFX royalty-free or self-synthesised.
- Shared invariants: [`references/house/standard-way-of-working.md`](references/house/standard-way-of-working.md). Engine presets & SPDX matrix: [`references/engine/digital-twin-cinema-and-presets.md`](references/engine/digital-twin-cinema-and-presets.md), [`commercial-license-matrix.md`](references/engine/commercial-license-matrix.md), [`restoration`](references/engine/restoration-and-3pt-relighting.md). Old engine notes: [`references/house/engine-overview.md`](references/house/engine-overview.md).
- Speaker A-roll denoise: prefer 4-zone `FastDVDnet` (`cards/aspects/denoise.md`) over legacy `fftdnoiz`; missing `models.lock.json` weights auto-fetch with SHA-256 verification.
- Owners: Nova (OMG), Omar (Automatest, anime rig, voice clone, dub), Karim (dub, voice clone and avatar lessons; merges). General skills are shared; add sections, do not rewrite another owner's rules.
- Retired/folded skill aliases live in `retired_skills.json` (canonical Automatest motion-graphics rules live in `skills/automatest-shorts/SKILL.md` and `skills/automatest-launch-video/SKILL.md`).
