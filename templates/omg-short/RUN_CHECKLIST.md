# RUN checklist: OMG Short

Tick every box in order. Each step names the skill to open (current path; the skill-tree move rewrites the paths). Skills are loaded only when their step runs.
Set once: `export VP=$PWD` (checkout), `EP=<episode workspace outside the repo>`. Logs go to `.chaos-engine-state/logs`, never `/tmp`.

## 0. Entry and plan
- [ ] Harness entry: `python3 <payload>/tool.py entry --full` (skill `chaosengine-bot-entry` on the box).
- [ ] Copy this template to `$EP/plan/`, fill `plan.yaml` (use [BEAT_SHEET.md](BEAT_SHEET.md)); `python3 $VP/templates/check_plan.py $EP/plan/plan.yaml` says `plan: ok`.
- [ ] Stage order and gates: `skills/brand-video-pipeline/SKILL.md`; environment: `bash $VP/skills/brand-video-pipeline/scripts/check_env.sh .`.
- [ ] Brand kit present and clean: `skills/brand-kit-manifest` (`scripts/brand_isolation_check.py` on the render scripts: no non-OMG marks).

## 1. Capture
- [ ] New shoot: send the capture brief (`skills/capture-brief-presenter`, card `cards/aspects/lighting-capture.md`). Existing take: skip.
- [ ] Take lives under `$EP/raw/`; the raw file is never edited.

## 2. Voice
- [ ] Clean the voice: `skills/voice-cleanup-loudness` (`scripts/voice_chain.sh`, DeepFilterNet via `scripts/dfn_denoise.py`). Output `audio/voice_clean.wav`.
- [ ] Script and retention pass: `skills/shorts-producer` and `cards/aspects/retention-editing.md` (`skills/shorts-retention-editing` is a pointer to it).

## 3. A-roll
- [ ] Denoise, grade and clean the plate if the take needs it: `skills/presenter-plate-cleanup` (`skills/temporal-denoise`, `skills/colour-grade-node-chain` point to their cards).
- [ ] Conform the edit list: `skills/aroll-edit-conform` (`scripts/build_edit.py`). Ending: `skills/short-ending-freeze` (`scripts/lookaway_detect.py`, `map_edit_frames.py`).
- [ ] Optional studio path: matte (`skills/presenter-matting`, `skills/matte-temporal-smoothing`) and framing (`skills/presenter-framing-vertical`: face zone, dock, golden-ratio headroom band).
- [ ] Any GPU step: open a session first (`skills/rog-gpu-session`, `skills/gpu-job-on-shared-workstation`, fan preset `skills/rog-fan-control`); TODO-link `skills/rog-gpu-watch` for scheduling.

## 4. B-roll and licences
- [ ] Source and cut each clip: `skills/broll-fair-use-sourcing` (`scripts/cut_broll.sh`); clips short, muted, HUD- and logo-clean.
- [ ] Log every clip, font, track and tool: `skills/asset-licences-log`; AI-made assets: `skills/ai-generated-asset-provenance`.

## 5. Captions
- [ ] Word timings and captions: `skills/word-captions-arabic-english` (`transcribe_words.py`, `ctc_align.py`, `spoken_vs_script.py`, `remap_timeline.py`, `onset_snap.py`, `caption_sync.py`). Spoken words win over the written script.
- [ ] Alignment and symmetry check on rendered frames (TODO-link `skills/video-qa-gate/scripts/text_alignment.py`, branch `ChaosEngine/text-align`).

## 6. Music, SFX, sprite
- [ ] Music: `skills/retro-bgm-sfx` (`scripts/synth_chiptune.py`). SFX: `skills/retro-sfx-synth` (`scripts/synth_sfx.py`). Mix: `skills/bgm-vocal-pocket-mix` (`scripts/bgm_vocal_pocket.sh`).
- [ ] Pixel Ahmed sprite (required): `skills/avatar-pixel-companion`; mode movement or pop_in_out; no two-frame loop.

## 7. Compose and render
- [ ] Cold open and end card: `skills/short-cold-open`, `skills/end-card-stinger` (`scripts/key_stinger.sh`).
- [ ] Remotion composition and render: `skills/remotion-vertical-short` (`scripts/render_short.sh`). Motion beats: `skills/motion-graphics-beats` (pointer to its card).
- [ ] Master loudness: `skills/loudness-mastering/scripts/master_linear.sh`; measure with `measure_loudness.sh` and `segment_loudness.sh`.

## 8. QA gate (loop until it passes)
- [ ] `bash $VP/skills/video-qa-gate/scripts/qa_gate.sh <final.mp4> ...` and the contact sheets (`skills/video-qa-gate`); build the checklist (`python3 shared/scripts/build_qa_checklist.py --plan <plan.yaml> --out-md <ep>/plan/QA.md`, see [QA_CHECKLIST.md](QA_CHECKLIST.md)) and walk it.
- [ ] Outside reviewer or owner comments: verify first, then fix (`skills/external-review-triage`).

## 9. Deliver (no publishing)
- [ ] Hand-off through a Drive folder and link only: `skills/video-delivery-drive-and-publish`.
- [ ] Publish metadata drafted and linted: `skills/publish-metadata-preflight` (`scripts/publish_metadata_check.py`): title, description, hashtags, pinned comment, captions; visibility unlisted.
- [ ] **STOP.** Show the owner the draft and metadata, say "for your approval". Publishing, uploading or posting only after Mohab's explicit yes naming the channel and the final text; then set `publish.status: approved_by_owner` and paste his words into `publish.owner_approval_quote`.
