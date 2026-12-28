---
name: dub-localization
description: >-
  Use when dubbing or translating recorded speech, or producing a voice-clone narration.
owner: Course Producer / Orchestrator (moved, not changed)
---
# Media card: dub-localization

Ordered links only; rules live in the aspect cards. Overrides below are the only differences for this media type.

## Steps
1. [Transcript draft](../../skills/subtitle-asr-draft/SKILL.md)
2. [Meaning-first localization](../../skills/meaning-first-dub-localization/SKILL.md)
3. [Voice clone method](../../skills/tts-voice-clone-ab-tuning/SKILL.md)
4. [Best-of-N takes](../../skills/tts-best-of-n-take-selection/SKILL.md)
5. [Blind A/B](../../skills/tts-blind-ab-test/SKILL.md)
6. [Thermal and GPU session (owner approval first)](../aspects/thermal-gpu-session.md)
7. [Subtitles (sidecar)](../aspects/subtitles.md)
8. [Loudness and mastering](../aspects/loudness-mastering.md)
9. [QA gate](../aspects/qa-gate.md)

## Overrides
| Aspect | Override | Why |
| --- | --- | --- |
| Voice | default English chain per tts-voice-clone-ab-tuning references | owner pick |
| Script and narration in the owner's voice (announcement, voice-over of a minute or more) | write with `skills/brand-overlay-loader/SKILL.md`, render with `skills/brand-overlay-loader/SKILL.md` (`shared/scripts/narration_render/run_narration.sh`) | owner pick, workstation GPU path |
| Automatest voice / English dub | render with `shared/scripts/english_dub_chain/run_english_dub_chain.sh` (reference `skills/tts-voice-clone-ab-tuning/references/english-dub-chain.md`) | owner pick, workstation GPU path |
