---
name: asset-licences-log
description: >-
  Use when an episode's licences, sources and spans must be recorded for every clip, font, music track, SFX and tool used, and handed to the owner with the draft.
---

# Asset licences log (one per episode)

> **Rules and numbers live in the aspect card** [`cards/aspects/broll-licensing.md`](../../cards/aspects/broll-licensing.md) (REVAMP card restructure, 2026-12-11). This page keeps the scripts, templates and field lessons for that aspect; where it differs from the card, the card and `shared/house-standards.json` win.

## Use when
- You finish a draft and must hand over `notes/licences.md` with provenance of every asset and tool.
- A rights question (Remotion licence, music source, fair-use span) is open and must be listed for the owner.

## Do not use when
- You need to cut and log one B-roll clip: use `broll-fair-use-sourcing` (its cutter appends the row).
- You need AI-generated asset provenance rules: use `skills/ai-generated-asset-provenance` (and `cards/media-types/dub-localization.md` for dubs/clones).

This is a practical, conservative working rule set, **not legal advice**.

## Licences log (`notes/licences.md`, one file per episode)
Sections, always:
1. **Gameplay/third-party B-roll**: owner of the footage (e.g. "Game footage (c) <Publisher>"), "fair-use commentary cuts; NOT licensed", table of file | source URL + title + channel | source span, and how much is on screen.
2. **Brand**: intro stinger source + span; audio muted.
3. **Music and SFX**: how produced (script path), licence ("own work, treat as CC0/channel-owned") or royalty-free URL + licence + download date.
4. **Fonts**: family, licence (SIL OFL 1.1), licence file path.
5. **Tools and models**: Remotion (free only for individuals/companies up to 3 people - **ask the owner to confirm the brand qualifies**), FFmpeg (LGPL/GPL), yt-dlp (Unlicense), Demucs (MIT), faster-whisper/Whisper weights (MIT), BEN2/BiRefNet (MIT) + ViTMatte (Apache-2.0) for matting; RobustVideoMatting (GPL-3.0) is blocked by owner decision (2026-12-11) and is not used.
Hand the owner the log with the draft; open questions go to the top ("Remotion licence unconfirmed").

## QA checklist
- [ ] Every B-roll file, font, music/SFX track and tool has a row with source, licence and span.
- [ ] Open licence questions are at the top of the log.
- [ ] `scripts/pack_spdx_firewall.py` blocked Mixkit, Arphic, Clawd, and unattributed CC-BY rows before any episode_pack redistribution.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
