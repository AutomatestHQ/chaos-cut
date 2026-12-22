---
name: avatar-likeness-voice-acceptance
description: Use when creating, testing or accepting a digital twin, talking avatar, cloned voice or stylized character of a real person (local or hosted); it covers blind likeness and voice comparison, pronunciation checks, lip-sync quality, licence limits of free tiers and local-first choices.
---
# Avatar and voice acceptance

## Inputs
The avatar or voice candidate and real reference footage or audio.

## Outputs
A blind comparison result and the owner's accept or reject.

Avatar families: `skills/avatar-realistic-digital-twin`, `skills/anime-portrait-talking-rig`, `skills/avatar-pixel-companion`.

## Steps
1. **Acceptance is blind and fresh.** Compare likeness AND voice against real references with a fresh reviewer. Any doubt fails. A review PASS never authorizes release; the person decides.
2. **Voice.** Check name and brand pronunciation against real reference audio with ASR and language-ID. Reject garbled foreign fragments and a voice that is intelligible but not recognizably the person.
3. **Reference-conditioned likeness.** Check distinguishing features (glasses, beard, age). Fix by localized repair after a small cap of attempts, never a full regeneration loop.
4. **Lip-sync.** Local mouth-repaint lip-sync (MuseTalk-style) was judged poor on the owner's own test. Do not use it again unless the owner re-asks. Prefer a rigged 2D character (blink, gentle tilt and nod, mouth shapes driven by audio; recipe in `anime-portrait-talking-rig`), whole-face animation models with commercial-use weights, or a hosted tool the owner approved. On a 2D portrait the owner rejected yaw head turns and kept a gentle tilt and nod.
5. **Hosted tools and licences.** Free tiers are test-only: check output licence (usually non-commercial, watermarked, short, low resolution) before using output in a course or promo. Use only the free tier unless the owner approves spending, and spend one allowance unit only after the owner picks the variant.
6. **Local first.** Owner preference: local models or self-made frames on the owner's GPU box, no paid or freemium services unless unavoidable. GPU use and cloud spend need the owner's approval.
7. **Show before animating.** Present still variants and wait for the pick before an expensive render. Keep a short test clip (a few seconds) as the first deliverable.
8. **Gates.** Occlusion, bilabial closure and mouth-shape checks on frames; metrics are floors only (see `scoped-adversarial-signoff`).
9. **See also.** Voice tuning and blind A/B method: `tts-voice-clone-ab-tuning`. Recording more expressive training speech: `expressive-voice-recording-script`. Dub text and timing: `meaning-first-dub-localization`. Licence and credit of AI-generated likeness art: `ai-generated-asset-provenance`. Running the models on the owner's GPU: `gpu-job-on-shared-workstation`.

## In video-producer (sync 2026-12-11)
- Single source of truth: `the upstream repository` `skills/avatar-likeness-voice-acceptance/SKILL.md`.
- Names in backticks such as `video-qa-gate`, `voice-cleanup-loudness`, `word-captions-arabic-english` and `presenter-matting` refer to the general QA, loudness, caption and matting references maintained in this repo by Shorts Director. Loudness target everywhere: -14 LUFS (house key loudness.integrated_lufs) (see the loudness reference).
- Licences: check every new tool against `references/commercial-license-matrix.md` and `references/avatar-voice-dub-license-addendum.md`.
- The repo's MediaPipe-for-InsightFace swap (`shared/scripts/mediapipe_insightface_swap.py`) fixes the LivePortrait / Ditto **licence** problem only. It does not lift the owner's quality and style rejections (mouth repaint on realistic footage; yaw turns on the 2D portrait).

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).

## Occlusion, bilabial coverage, banned list, and session hygiene
- **Occlusion audit up front:** Drive footage with hands or objects over the mouth or cheeks disqualifies mouth-region animation. Run a hand-intersects-face (or equivalent) occlusion audit **before** any animation pass; if occlusion cannot be removed, change approach rather than painting over hands.
- **Bilabial coverage:** Every script `m`, `b`, and `p` (case-insensitive, including inside names) requires strip or frame evidence of mouth closure; missing coverage is a fail.
- **Fail-closed banned packages:** Do not pull or run non-commercial or rejected face/lip-sync/voice packages even for a spike: InsightFace (`buffalo_l`, `antelopev2`), GFPGAN, CodeFormer, LatentSync, SyncNet, MuseTalk (rejected per `skills/avatar-realistic-musetalk-rejected/SKILL.md`), OmniVoice, higgs, VoiceTuT, Sonic, SadTalker, or Wav2Lip.
- **Driving-TTS ASR + language-ID:** Run ASR and language-ID on the TTS audio driving any avatar; fail unexpected foreign-language fragments and maintain a pronunciation lexicon for presenter and brand names.
- **Long GPU session hygiene:** Maintain a `PROGRESS.md` with a `Resume at:` line across long GPU runs, and keep radio silence on WIP glances/contact sheets until self-review (and a second reviewer when present) has accepted them.
