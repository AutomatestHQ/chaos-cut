---
name: avatar-realistic-digital-twin
description: Use when real presenter footage or a photoreal still must speak new audio (Ditto or LivePortrait with the MediaPipe swap; MuseTalk 1.5 is not live, owner-override only) and the owner has explicitly chosen this route for the deliverable.
---
# Avatar family (a): realistic digital twin

> **Mohab's rule (2026-12-11), flagged by Nova:** the deliverable is full-face/head performance generation, never mouth-warp lip-sync (Wav2Lip/MuseTalk-style patch warping) as the final look: see [`cards/media-types/avatar-digital-twin.md`](../../cards/media-types/avatar-digital-twin.md). The `--mode musetalk` route below is **non-deliverable** (preview or comparison only). Nothing below was deleted.

## Use when
- The owner explicitly asks for a photoreal talking twin (real footage or a real photo) for this deliverable.
- A short re-voiced line on real presenter footage is needed and the owner accepted mouth repaint for it.

## Don't use when
- By default. **Owner's recorded verdict:** MuseTalk-style mouth repaint on his real footage looked very poor and was rejected (Wav2Lip and SadTalker are the same family). Running this route is the owner's choice per deliverable, never the default.
- The avatar is illustrated or anime: use family (b). A sprite companion: use family (c).
- The Automatest course English edition, until the owner settles the open decision recorded in `skills/automatest-training/references/english-ai-dub-edition.md`.

## Inputs
- Real presenter plates (8 to 12 loops of 10 to 15 s) or one front-facing photo; the voice WAV (for Automatest course work: the fallback clone "V" (the default English dub voice is Chatterbox Nano), passed as `--tts precomputed-wav`).
- The owner's yes for this route and for GPU time on the ROG.

## Outputs
- A lip-synced MP4 per plate plus the per-pass VRAM log; a blind side-by-side against the original for the owner.

## Steps
1. Get the owner's explicit choice of this route; record it in the episode notes.
2. Licence audit: `python3 shared/scripts/rog_digital_twin_runner.py audit-licenses musetalk-1.5 ditto-talkinghead-mediapipe` (stock InsightFace stays blocked; use `shared/scripts/mediapipe_insightface_swap.py`).
3. Bake 12-stage studio plates once: `rog_digital_twin_runner.py bake-plates ... --dry-run` first, then without `--dry-run`. MuseTalk latent caching stays off by default (`skills/avatar-realistic-musetalk-rejected`); pass `--include-musetalk-latents` only with explicit owner re-approval.
4. Plan the 4 passes: `rog_digital_twin_runner.py run-twin --mode musetalk|ditto --source ... --script-text ... --voice-ref ... --out ... --tts precomputed-wav --dry-run`. Read the printed plan. Note: `--mode musetalk` is not live (MuseTalk off until the owner decides) and exits 2 unless `--owner-override` is passed with the owner's explicit yes; use `--mode ditto` (not for anime characters, owner 2026-12-12).
5. Run each pass in its own process inside a ROG GPU session (`skills/rog-gpu-session`): one model at a time, measured peak under the 4768 MiB gate.
6. QA on 2x mouth crops (bilabial closure, teeth, jaw seam) and show the owner a blind A/B against the untouched plate. The owner's ear and eye decide.

## Detail references
`references/digital-twin-cinema-and-presets.md`, `references/rog-workstation-preflight-and-twin-bootstrap.md`, `skills/presenter-plate-cleanup/references/digital-twin-lipsync-and-cinema-optics.md`, `references/commercial-license-matrix.md`, `skills/avatar-realistic-musetalk-rejected`.

## The three avatar families
| Family | Skill | Use for |
| :--- | :--- | :--- |
| (a) Realistic digital twin | `skills/avatar-realistic-digital-twin` | photoreal footage or a real photo that must talk |
| (b) Anime avatar | `skills/anime-portrait-talking-rig` | an illustrated portrait of the presenter that talks (approved v4) |
| (c) Pixel companion | `skills/avatar-pixel-companion` | a 16-bit sprite mini-presenter (Robo-Mohab, Pixel Ahmed) that acts, not lip-syncs |

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
