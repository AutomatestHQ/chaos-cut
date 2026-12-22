---
name: speech-trim
description: >-
  Use when trimming pauses, filler words and retakes from recorded speech (audio-only or video) so no cut is felt: pause targets per profile, intentional pauses kept, cuts in silence with micro-crossfades, room tone, frame-locked video cuts, EDL review.
owns: [speech_trim]
owner: Shorts Director
---
# Aspect card: speech-trim

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value. Full workflow (intake, audio branch, video branch, QA): [`skills/speech-trim/SKILL.md`](../../skills/speech-trim/SKILL.md). Research: [`research/speech-trim-2026-12-12/RESEARCH.md`](../../research/speech-trim-2026-12-12/RESEARCH.md).

## Inputs
- Clean voice (voice-cleanup card), word timestamps from the transcription skill (`words.source.json`), optional `deviations.json`
- For video: the take conformed to constant frame rate

## Params (house keys)
| Key | Meaning |
| --- | --- |
| `speech_trim.profiles` | per profile (shorts, longform, course, podcast): hesitation target, trigger, comma and sentence targets, dramatic maximum, lead and trail keep |
| `speech_trim.common` | crossfades, guards, snap windows, minimum segments, soft-filler isolation, retake detection, room tone, punch-in and B-roll cover plan |
| `speech_trim.qa` | trim QA thresholds |
| `speech_trim.ab_candidates` | defaults still waiting for a blind A/B |

## Commands
```bash
S=$VP/skills/speech-trim/scripts
python3 $S/propose_edl.py --words data/words.source.json --audio audio/voice_clean.wav --profile shorts [--fps 30] --out data/edl.json
python3 $S/review_edl.py show --edl data/edl.json --md data/edl_review.md   # then set/apply, then approve --by NAME
python3 $S/render_trim.py --edl data/edl.json --audio audio/voice_clean.wav --out-audio audio/voice_trim.wav [--video work/take_cfr.mp4 --out-video work/aroll_trim.mp4]
python3 $S/trim_qa.py --edl data/edl.json --out-audio audio/voice_trim.wav [--video work/aroll_trim.mp4] [--words-edited remotion/public/data/words.json]
```

## Rules
- Shorten long pauses to the profile target; never delete a pause outright, never lengthen one.
- Pauses after a question, exclamation or ellipsis are intentional and kept whole up to the dramatic maximum; sentence and comma pauses keep their own targets.
- Hard fillers are cut; discourse markers (like, so, يعني، بص، طب، كده) only when isolated by pauses or repeated, otherwise they wait for the review pass.
- Keep the last good take; repeated words are cut automatically only when the first copy is truncated (Arabic reduplication is grammar).
- Cut only inside silence; every joint gets an equal-power crossfade; room tone fills any digital-silence hole; breaths are kept.
- Video: cuts on the frame grid inside the pause, picture and sound cut at the same instant; cover visible joints per the joints plan.
- The EDL is reviewed and approved before render.

## Do not use when
- Speed-ups or re-orders: aroll-edit-conform. Dubbing: dub-localization card.

## QA checks
- [ ] `trim_qa.py` exit 0 (items in `skills/speech-trim/qa.yaml`)
- [ ] every joint listened to and watched
- [ ] EDL review approved (no `--allow-unreviewed`)
