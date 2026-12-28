# RUN checklist: Automatest anime Short

Tick every box in order. Each step names the skill to open (current path; the skill-tree move rewrites the paths). Items marked TODO-link are skills that land from other branches.
Set once: `export VP=$PWD` (checkout), `EP=<episode workspace outside the repo>`. Logs go to `.chaos-engine-state/logs`, never `/tmp`.

## 0. Entry and plan
- [ ] Harness entry: `python3 <payload>/tool.py entry --full` (skill `chaosengine-bot-entry` on the box).
- [ ] Copy this template to `$EP/plan/`, fill `plan.yaml` (use [BEAT_SHEET.md](BEAT_SHEET.md)); `python3 $VP/templates/check_plan.py $EP/plan/plan.yaml` says `plan: ok`.
- [ ] Stage order and gates: `skills/brand-video-pipeline/SKILL.md`. Brand kit and isolation: `skills/brand-kit-manifest`, `skills/brand-overlay-loader/SKILL.md`.

## 1. Source segment
- [ ] Pick the podcast segment (publishable speech only; box skill `speech-clip-content-qa`), cut on word timestamps, keep raw and normalised transcripts. Record `episode.source_ref`, `source_start_s`, `source_end_s`.
- [ ] Draft the Short script (`voice.script_file`): one line per beat, English, meaning first; Arabic only through the owner's own recording.

## 2. Voice
- [ ] English chain: `skills/tts-voice-clone-ab-tuning` and `skills/tts-voice-clone-ab-tuning/SKILL.md`; TODO-link `skills/english-dub-chain`. Best of N takes: `skills/tts-best-of-n-take-selection`. Fit lines by rephrasing: `skills/meaning-first-dub-localization`.
- [ ] GPU steps only inside a session: `skills/workstation-gpu-session`, `skills/gpu-job-on-shared-workstation`, fan preset `skills/workstation-fan-control`; llama-coder stays off; watch the temperature.
- [ ] Clean and level the voice: `skills/voice-cleanup-loudness`. Owner listens before the voice is called final (`skills/avatar-likeness-voice-acceptance`).
- [ ] AI disclosure text drafted and the Perth watermark on.

## 3. Characters and background
- [ ] Character art: generate the layered sheet with AI image tools, record provenance (`skills/ai-generated-asset-provenance`), get the owner's approval. TODO-link `skills/anime-character-package` (spec, validator, package).
- [ ] Layers, mouths, upscale: `skills/anime-portrait-layer-split`, `skills/anime-drawn-mouth-set`, `skills/anime-art-upscale-x4`.
- [ ] Timeline: visemes from the voice (`skills/anime-viseme-timing`), expression and glance cues (`skills/anime-motion-expression-timeline`: run `cue_check.py`). Rig and render notes: `skills/anime-portrait-talking-rig`.
- [ ] Living background: TODO-link `skills/ambient-background-package`; loops seamlessly at its own frame rate.
- [ ] Render characters and background with **fframes** at 60 fps. No text in fframes.

## 4. Optional presenter sprite
- [ ] Only if `sprite.use: true`: `skills/avatar-pixel-companion`, mode movement or pop_in_out, never a two-frame loop (TODO-link `skills/pixel-sprite-motion-rule`). Never pixel companion.

## 5. Captions, cards, text
- [ ] Word timings and captions: `skills/word-captions-arabic-english` (Remotion; English, or Arabic with inline LTR terms). Spoken words win over the written script.
- [ ] Name cards, chapter cards, title: alignment and symmetry on rendered frames (TODO-link `skills/text-alignment-gate`).

## 6. Music and SFX
- [ ] Music: `skills/retro-bgm-sfx`. SFX: `skills/retro-sfx-synth`. Mix: `skills/bgm-vocal-pocket-mix`. Licence rows: `skills/asset-licences-log`.
- [ ] B-roll follows the full shorts formula (no anime exemption, owner the owner 2026-12-12): density at least `shorts_formula.broll.min_clips_per_38s` per 38 s, split layout, every clip within house key broll.max_clip_s, muted, source and licence logged: `skills/broll-fair-use-sourcing`, `skills/asset-licences-log`.

## 7. Compose and render
- [ ] Cold open and end card: `skills/short-cold-open`, `skills/end-card-stinger`. Retention pass: `skills/shorts-retention-editing` (pointer to its card).
- [ ] Remotion composition (characters and background as video layers, captions and cards as Remotion text): `skills/remotion-vertical-short/scripts/render_short.sh`. One render at a time.
- [ ] Master loudness: `skills/loudness-mastering` (`master_linear.sh`; measure with `measure_loudness.sh`).

## 8. QA gate (loop until it passes)
- [ ] Build the QA checklist from the plan: `python3 $VP/shared/scripts/build_qa_checklist.py --plan $EP/plan/plan.yaml --out-md $EP/plan/QA.md --out-json $EP/plan/qa.json` (see [QA_CHECKLIST.md](QA_CHECKLIST.md)). Run every mechanical item, do every manual item, keep the evidence.
- [ ] Outside reviewer or owner comments: verify first, then fix (`skills/external-review-triage`).

## 9. Deliver (no publishing)
- [ ] Hand-off through a Drive folder and link only: `skills/video-delivery-drive-and-publish`.
- [ ] Publish metadata drafted and linted: `skills/publish-metadata-preflight` (title, description with the AI disclosure, hashtags, pinned comment); visibility unlisted.
- [ ] **STOP.** Show the owner the draft and metadata, say "for your approval". Publishing, uploading or posting only after the owner's explicit yes naming the channel and the final text; then set `publish.status: approved_by_owner` and paste his words into `publish.owner_approval_quote`.
