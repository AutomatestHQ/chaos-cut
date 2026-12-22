---
name: avatar-digital-twin
description: >-
  Use when a realistic digital twin of a real person must perform new speech (owner's explicit choice per deliverable).
owner: Course Producer / Orchestrator (moved; the owner's rule added)
---
# Media card: avatar-digital-twin

Ordered links only; rules live in the aspect cards. Overrides below are the only differences for this media type.

## Steps
1. [Route and licence audit](../../skills/avatar-realistic-digital-twin/SKILL.md)
2. [Hosted option](../../skills/avatar-realistic-heygen-free-tier/SKILL.md)
3. [Synthetic still](../../skills/avatar-realistic-synthetic-still/SKILL.md)
4. [Rejected route record](../../skills/avatar-realistic-musetalk-rejected/SKILL.md)
5. [Thermal and GPU session](../aspects/thermal-gpu-session.md)
6. [Voice cleanup](../aspects/voice-cleanup.md)
7. [Colour correction](../aspects/colour-correction.md)
8. [Loudness and mastering](../aspects/loudness-mastering.md)
9. [Encoding and delivery](../aspects/encoding-delivery.md)
10. [Acceptance (blind likeness and voice)](../../skills/avatar-likeness-voice-acceptance/SKILL.md)
11. [QA gate](../aspects/qa-gate.md)

## Overrides
| Aspect | Override | Why |
| --- | --- | --- |
| Deliverable | full-face and head performance generation (expressions, head motion, eyes, jaw together) | the owner 2026-12-11 |
| Do not use / acceptance | NO mouth-warp lip-sync as the final look (Wav2Lip/MuseTalk-style patch warping); `--mode musetalk` = non-deliverable | the owner 2026-12-11 |
| Default | owner's choice per deliverable, never the default | existing owner verdict |
