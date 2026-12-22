---
name: avatar-realistic-musetalk-rejected
description: Use when someone proposes local mouth-repaint lip-sync (MuseTalk, Wav2Lip, SadTalker or similar) on real or synthetic footage, or when an older repo file lists it as a pass. Records the two tests, the owner's verdict (very poor) and the hard rule not to use it.
---
# Local mouth-repaint lip-sync: rejected (realistic family)

Family: `skills/avatar-realistic-digital-twin`. **Hard rule: do not use local mouth-repaint lip-sync (MuseTalk on real or synthetic footage, and the same family: Wav2Lip, SadTalker) unless the owner asks again.** Verdict by the owner on 2026-12-07: very poor.

## Use when
- A plan, an older file (for example the digital-twin references that list MuseTalk 1.5) or another tool suggests a mouth-repaint pass. Stop and use `skills/anime-portrait-talking-rig`, or a hosted tool the owner approved (`skills/avatar-realistic-heygen-free-tier`).

## Don't use when
- The owner has not re-asked for this route: then this skill is a stop sign, not a recipe.
- You only need the evidence for a decision record: read the next section and stop.

## Evidence, so a "tuned" retry is not attempted
- **Test 1, fictional still:** a synthetic photoreal still with sway video, MuseTalk 1.5 fp16 batch 8. About 4.3 GB VRAM, 7.4 GB RAM, about 86 s for a 10 s clip. Lips moved with the audio, but the 256 px mouth patch was visibly softer than the 720p frame (beard smear, a faint seam at the jaw, soft teeth), no blinks, no expression. Judged about half as convincing as the reference reel.
- **Test 2, the owner's real footage with a cloned-voice clip:** body, hands, glasses, blinks and expression survive, sync was usable at normal size, but teeth and lower face stayed soft and smeared. It would not match a hosted twin or the reference reel for mouth sharpness.
- The owner then judged the approach very poor and chose the anime family.
- LivePortrait was also avoided: its code is free but the InsightFace face models it needs are non-commercial and it needs a GPU.

## What remains valid
Real footage with replaced narration off-camera, and the still-image stage (`skills/avatar-realistic-synthetic-still`).

## Conflict to reconcile (open point)
`skills/avatar-realistic-digital-twin` (family a) currently describes MuseTalk 1.5 as a route the owner may choose per deliverable, and older references (`skills/presenter-plate-cleanup/references/digital-twin-lipsync-and-cinema-optics.md`, `references/digital-twin-cinema-and-presets.md`) list it as a pass. The standing instruction relayed on 2026-12-11 is that local mouth-repaint lip-sync on real or synthetic footage must not be used. Until the family text is reconciled, treat this skill's hard rule as the stricter one and ask the owner before any exception.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
