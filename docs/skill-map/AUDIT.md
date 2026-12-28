# Skill-tree audit (phase 1)

Snapshot of branch `ChaosEngine/revamp-epic` at `44e9500` (2026-12-12, Africa/Cairo). Read-only: nothing was moved, renamed or deleted. Generated tables sit between `SKILLMAP` markers and are rebuilt by `python3 docs/skill-map/tools/skillmap_audit.py` (add `--check` to fail on drift). The prose around them is hand-written.

Companion files: [PROPOSAL.md](PROPOSAL.md) (taxonomy, move table, plan), [ENTRY_DRAFT.md](ENTRY_DRAFT.md) (the single entry point), [skills.manifest.json](skills.manifest.json) (machine-readable map).

## 1. What exists (counts)

| Area | Count | Notes |
| --- | --- | --- |
| Tracked files | 349 | `git ls-files` at the snapshot |
| Skills (`skills/*/SKILL.md`) | 59 | 7 stubs whose rules live in an aspect card, 1 redirect stub (`ai-video-restore-relight`) |
| Level 1 media cards (`cards/media-types`) | 9 | ordered links plus an overrides table |
| Level 2 aspect cards (`cards/aspects`) | 20 | the only home of rules and house keys |
| Root entry files | 3 | `SKILL.md` (41 lines, capped at 60 by `tests/test_skill_router.py`), `AGENTS.md`, `README.md` |
| Router index | 1 | `references/house/router.md` (every skill, one row; enforced by the same test) |
| References | 12 | 5 in `references/`, 7 in `references/house/` |
| Shared code and assets | 44 | `shared/scripts` 24, Remotion 3 + 7 templates, brand 2, LUTs 2, overlays 2, face model 1, templates 1, 2 JSON |
| Tests | 22 + 8 fixtures | |
| Episode data | 25 files | `<episode-workspace>` (per-episode content, not rules) |
| Box-level skills (`<box>/agent-data/workflows`) | 35 | 17 mirror repo skills, 18 exist only on the box |
| Skills in a dependency cycle (by text mention) | 31 | one cycle of 27 plus two pairs (section 5) |
| Dead references | 12 | section 6; none in the root entry files |
| Pending skills on topic branches | 6 | section 8 |

Method: frontmatter and file lists from `git ls-files`; dependencies are `skills/<name>` mentions anywhere in a skill folder (so a "see also" counts as a dependency; phase 2 must confirm each one by hand); brand scope is a keyword count (retro, pixel companion, Automatest, pixel companion) over the skill's markdown, then curated in `docs/skill-map/tools/curation.json`.

## 2. Entry points today (they disagree)

| File | Role today | Problem |
| --- | --- | --- |
| `SKILL.md` | Level 0 entry: how to start, level map, task router to media cards, non-negotiables | Calls itself the single entry point, but lists only 9 media-type routes; the 59 skills are reachable only through `references/house/router.md` |
| `AGENTS.md` | Agent contract | Section 1 still describes the older "3-mode" router (`video-producer` skill) and tells agents to load `skills/shorts-producer` plus a brand skill, which bypasses the cards |
| `README.md` | Architecture and CLI | Same 3-mode table and a repository layout that predates the cards and the later skills |
| `references/house/router.md` | Full skill router, grouped by contributor blocks (CORE, PRODUCER, DIRECTOR, ORCHESTRATOR) | Grouped by who wrote the skill, not by what the skill does; stub rows and old names mixed in |
| `skills/video-producer/SKILL.md` | "Top-level 3-mode router" | Same name as the root entry (`video-producer`) and the same job; the root file superseded it |
| `skills/brand-overlay-loader/SKILL.md` | retro index of the field skills | A fourth copy of the list of 21 field skills (also in AGENTS.md, README.md, router.md) |

## 3. Skill inventory

Columns: purpose and triggers are curated (one line each). Deps are text-detected. Brand counts are retro / pixel companion (PA) / Automatest (AT) / pixel companion (RM) mentions in the skill's markdown.

<!-- SKILLMAP:SKILLS:START -->
| Skill | Purpose | Triggers | Detected deps | Brand scope (heuristic counts) | Size | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| `ai-generated-asset-provenance` | Provenance, terms and credit for AI-generated assets | AI-generated asset; C2PA; commercial use | - | generic [retro 0, PA 0, AT 1, RM 0] | 4 files, 1 scripts, SKILL.md 47 lines | box mirror: 1 differ, 2 only in repo |
| `ai-video-restore-relight` | Redirect stub for the old name; use presenter-plate-cleanup | old link ai-video-restore-relight | presenter-plate-cleanup | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 7 lines | redirect-stub; in dependency cycle |
| `anime-art-upscale-x4` | Sharpen an anime portrait once with Real-ESRGAN anime x4 | upscale anime art | ai-generated-asset-provenance, anime-portrait-talking-rig, avatar-pixel-companion, avatar-realistic-digital-twin | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 28 lines | in dependency cycle |
| `anime-drawn-mouth-set` | Draw the mouth shape set A-H, X matching the line art | mouth shapes; drawn mouth | anime-motion-expression-timeline, anime-portrait-layer-split, anime-portrait-talking-rig, anime-viseme-timing | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 25 lines | in dependency cycle |
| `anime-motion-expression-timeline` | Head motion, blinks, glances and expressions at 60 fps with a cue check | blinks; nods; expression cues; 60 fps | anime-drawn-mouth-set, anime-portrait-talking-rig | generic [retro 0, PA 0, AT 0, RM 0] | 3 files, 1 scripts, SKILL.md 29 lines | in dependency cycle |
| `anime-portrait-layer-split` | Split a portrait into rig layers | layer split; rig layers; clean plate | anime-drawn-mouth-set, anime-portrait-talking-rig, anime-viseme-timing | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 28 lines | in dependency cycle |
| `anime-portrait-talking-rig` | Single-still anime talking rig (preview route only under the no-warp rule) | anime preview; animatic; Rhubarb; talking portrait | ai-generated-asset-provenance, anime-art-upscale-x4, anime-drawn-mouth-set, anime-motion-expression-timeline, anime-portrait-layer-split, anime-viseme-timing, automatest-shorts, avatar-pixel-companion (+1) | generic [retro 0, PA 0, AT 2, RM 1] | 13 files, 8 scripts, SKILL.md 78 lines | generic->brand dep: automatest-shorts; in dependency cycle; box mirror: 1 differ, 11 only in repo |
| `anime-viseme-timing` | Time drawn mouth shapes to a voice with Rhubarb and word gating | visemes; mouth timing; Rhubarb | anime-drawn-mouth-set, anime-portrait-talking-rig | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 29 lines | in dependency cycle |
| `aroll-edit-conform` | Conform a presenter take to an edit list into vertical A-roll plus voice track | cut list; speed-ups; conform A-roll | - | generic [retro 0, PA 0, AT 0, RM 0] | 3 files, 1 scripts, SKILL.md 36 lines | - |
| `asset-licences-log` | Record licence, source and span of every clip, font, track and tool | licence log; sources; credits | - | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 36 lines | 1 dead ref |
| `automatest-shorts` | Automatest Zen-Automation Short brand playbook | Automatest Short; pixel companion | anime-portrait-talking-rig | automatest [retro 0, PA 0, AT 13, RM 5] | 3 files, 0 scripts, SKILL.md 31 lines | 1 dead ref; in dependency cycle |
| `automatest-training` | Automatest 16:9 course and workshop playbook, English dub edition | Automatest course; Udemy lecture; training video | anime-portrait-talking-rig, gpu-job-on-shared-workstation, meaning-first-dub-localization, tts-voice-clone-ab-tuning | automatest [retro 0, PA 0, AT 8, RM 0] | 5 files, 0 scripts, SKILL.md 29 lines | in dependency cycle |
| `avatar-hyperframes-character-eval` | Evaluation record: 2D character explainer rendered from HTML (HyperFrames) | HyperFrames; HTML character explainer | anime-portrait-talking-rig, avatar-likeness-voice-acceptance, avatar-pixel-companion | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 23 lines | - |
| `avatar-likeness-voice-acceptance` | Blind likeness and voice acceptance of a twin, avatar or cloned voice | accept avatar; accept voice; likeness | anime-portrait-talking-rig, avatar-pixel-companion, avatar-realistic-digital-twin | generic [retro 0, PA 0, AT 1, RM 0] | 2 files, 0 scripts, SKILL.md 34 lines | in dependency cycle; box mirror: 1 differ |
| `avatar-pixel-companion` | Pixel sprite of the presenter (pixel companion, pixel companion) beside the speaker | pixel sprite; mascot; pixel companion; pixel companion | anime-portrait-talking-rig, automatest-shorts, avatar-realistic-digital-twin, retro-shorts, shorts-producer | retro/automatest [retro 3, PA 5, AT 4, RM 6] | 2 files, 0 scripts, SKILL.md 40 lines | generic->brand dep: automatest-shorts, retro-shorts; in dependency cycle |
| `avatar-realistic-digital-twin` | Photoreal twin on real footage, owner's explicit choice only | digital twin; Ditto; LivePortrait | anime-portrait-talking-rig, automatest-training, avatar-pixel-companion, avatar-realistic-musetalk-rejected, presenter-plate-cleanup, workstation-gpu-session | generic [retro 0, PA 1, AT 2, RM 1] | 2 files, 0 scripts, SKILL.md 45 lines | generic->brand dep: automatest-training; in dependency cycle |
| `avatar-realistic-heygen-free-tier` | Hosted HeyGen twin or dub: limits, consent, licence checks | HeyGen; hosted avatar | anime-portrait-talking-rig, avatar-likeness-voice-acceptance, avatar-realistic-digital-twin | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 33 lines | in dependency cycle |
| `avatar-realistic-musetalk-rejected` | Record of rejected mouth-repaint lip-sync tools (do not use) | MuseTalk (rejected route); Wav2Lip; SadTalker proposed | anime-portrait-talking-rig, avatar-realistic-digital-twin, avatar-realistic-heygen-free-tier, avatar-realistic-synthetic-still, presenter-plate-cleanup | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 30 lines | in dependency cycle |
| `avatar-realistic-synthetic-still` | Photoreal still of a fictional presenter from local models | synthetic presenter still; Z-Image | anime-portrait-talking-rig, avatar-realistic-digital-twin, avatar-realistic-musetalk-rejected, workstation-gpu-session | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 32 lines | in dependency cycle |
| `bgm-vocal-pocket-mix` | Mix music under the voice with a vocal-pocket EQ, ducks and fades | music under voice; ducking; bed level | - | generic [retro 0, PA 0, AT 0, RM 0] | 3 files, 1 scripts, SKILL.md 38 lines | - |
| `brand-kit-manifest` | Create or check the brand kit manifest before any stage reads it | brand kit; style pack; colours, fonts, assets, rights | retro-shorts | generic [retro 2, PA 0, AT 2, RM 0] | 4 files, 1 scripts, SKILL.md 35 lines | generic->brand dep: retro-shorts; in dependency cycle |
| `brand-video-pipeline` | Stage order and gates for a branded vertical Short, naming the skill for each stage | plan a whole Short; which stage next; gates | - | generic [retro 1, PA 0, AT 0, RM 0] | 3 files, 1 scripts, SKILL.md 84 lines | box mirror: 1 differ, 1 only in repo |
| `broll-fair-use-sourcing` | Source short, muted, transformative fair-use B-roll and check it for HUD and logos | B-roll; gameplay clip; fair use; trailer | - | generic [retro 0, PA 0, AT 0, RM 0] | 3 files, 1 scripts, SKILL.md 62 lines | 1 dead ref; box mirror: 1 differ, 1 only in repo |
| `capture-brief-presenter` | Lighting and phone-settings brief for the presenter before a shoot (stub; card holds rules) | before shoot; lighting; phone settings | - | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 9 lines | stub-to-card |
| `colour-grade-node-chain` | Node-order grade for a presenter plate (stub; card holds rules) | grade; skin line; vectorscope | - | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 9 lines | stub-to-card |
| `end-card-stinger` | End card or outro plate placed after voice and video end | end card; outro; stinger; credit line | - | generic [retro 0, PA 0, AT 0, RM 0] | 4 files, 1 scripts, SKILL.md 34 lines | - |
| `expressive-voice-recording-script` | Write an expressive recording script for a flat clone or more training data | flat voice; recording script; more training data | automatest-training | generic [retro 0, PA 0, AT 2, RM 0] | 5 files, 0 scripts, SKILL.md 43 lines | generic->brand dep: automatest-training; box mirror: 1 differ, 3 only in repo |
| `external-review-triage` | Decide what is true in outside review feedback before changing anything | reviewer notes; fix pack; feedback | - | generic [retro 0, PA 0, AT 0, RM 0] | 3 files, 0 scripts, SKILL.md 71 lines | box mirror: 1 differ, 1 only in repo |
| `gpu-job-on-shared-workstation` | VRAM gate, one model at a time, thermal watch, rollback for jobs on a shared GPU | VRAM guard; shared workstation; ROLLBACK | workstation-gpu-session | generic [retro 0, PA 0, AT 1, RM 0] | 6 files, 3 scripts, SKILL.md 68 lines | in dependency cycle; box mirror: 1 differ, 4 only in repo |
| `loudness-mastering` | Master to house loudness and true peak; measure loudness per section | master audio; LUFS; true peak; limiter | - | generic [retro 0, PA 0, AT 0, RM 0] | 7 files, 5 scripts, SKILL.md 64 lines | - |
| `matte-temporal-smoothing` | Stop matte edge shimmer: motion-gated EMA, feather, light wrap | shimmer; crawling edges; alpha smoothing | - | generic [retro 0, PA 0, AT 0, RM 0] | 5 files, 3 scripts, SKILL.md 9 lines | 3 dead ref |
| `meaning-first-dub-localization` | Meaning-first dub text, sentence timing, no speed-up of speech | dub; translate speech; localisation | loudness-mastering, tts-best-of-n-take-selection | generic [retro 0, PA 0, AT 1, RM 0] | 6 files, 3 scripts, SKILL.md 67 lines | in dependency cycle; box mirror: 1 differ, 4 only in repo |
| `motion-graphics-beats` | Motion beats for Remotion: punch-in, kinetic word, pixel dissolve, shake | motion graphics; punch-in; kinetic word; dissolve | - | generic [retro 0, PA 0, AT 0, RM 0] | 3 files, 0 scripts, SKILL.md 9 lines | stub-to-card |
| `retro-shorts` | retro (the retro gaming channel) brand playbook, episode lessons and owner gates | retro Short; pixel companion; the retro gaming channel | ai-generated-asset-provenance, anime-portrait-talking-rig, aroll-edit-conform, asset-licences-log, automatest-shorts, automatest-training, avatar-pixel-companion, bgm-vocal-pocket-mix (+24) | retro [retro 75, PA 21, AT 0, RM 1] | 16 files, 0 scripts, SKILL.md 72 lines | 1 dead ref; in dependency cycle |
| `presenter-framing-vertical` | Face-exclusion zone, callout dock, headroom, top-anchored crops and splits | framing; headroom; face zone; callout dock | - | generic [retro 0, PA 0, AT 0, RM 0] | 4 files, 0 scripts, SKILL.md 41 lines | - |
| `presenter-matting` | Cut the presenter out of a messy room and place on a brand background | matte; cutout; studio look; background replace | matte-temporal-smoothing, retro-shorts | generic [retro 0, PA 0, AT 0, RM 0] | 5 files, 3 scripts, SKILL.md 71 lines | generic->brand dep: retro-shorts; in dependency cycle; box mirror: 1 differ, 3 only in repo |
| `presenter-plate-cleanup` | Clean up a presenter plate (conform, denoise, correct, grade, matte, composite); licence matrix | clean plate; restore footage; licence matrix | ai-video-restore-relight | generic [retro 0, PA 0, AT 0, RM 0] | 4 files, 0 scripts, SKILL.md 22 lines | in dependency cycle |
| `publish-metadata-preflight` | Draft and lint publish metadata and pass the preflight before asking for a yes | title; description; pinned comment; publish | - | generic [retro 0, PA 0, AT 0, RM 0] | 3 files, 1 scripts, SKILL.md 42 lines | - |
| `remotion-vertical-short` | Build and render a 1080x1920 Remotion Short from A-roll, B-roll, captions, audio | Remotion; compose; render a Short; templates | end-card-stinger, loudness-mastering, presenter-framing-vertical, short-cold-open | generic [retro 0, PA 0, AT 0, RM 0] | 17 files, 1 scripts, SKILL.md 102 lines | box mirror: 1 differ, 15 only in repo |
| `retro-bgm-sfx` | Self-synthesise an original chiptune background loop | chiptune loop; royalty-free music; BGM | - | generic [retro 0, PA 0, AT 0, RM 0] | 3 files, 1 scripts, SKILL.md 44 lines | box mirror: 1 differ, 1 only in repo |
| `retro-sfx-synth` | Self-synthesise a small original 8-bit SFX kit | 8-bit SFX; blip; whoosh; stinger | - | generic [retro 0, PA 0, AT 0, RM 0] | 3 files, 1 scripts, SKILL.md 33 lines | - |
| `workstation-fan-control` | Render fan curve and Balanced-profile handling on the GPU workstation (stub; card holds rules) | fans; thermals; heavy render | - | generic [retro 0, PA 0, AT 0, RM 0] | 8 files, 6 scripts, SKILL.md 8 lines | stub-to-card |
| `workstation-gpu-session` | One GPU job on the GPU workstation next to llama-coder: gate, run, restore, log | GPU job on workstation; TTS; ASR; upscale | gpu-job-on-shared-workstation, workstation-fan-control | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 34 lines | in dependency cycle |
| `short-cold-open` | Animated title or episode card before the presenter speaks | cold open; title card; frame 0 | - | generic [retro 0, PA 0, AT 0, RM 0] | 3 files, 0 scripts, SKILL.md 34 lines | - |
| `short-ending-freeze` | Freeze or fade on the last clean frame before the presenter looks away | ending; look-down; freeze frame | - | generic [retro 0, PA 0, AT 0, RM 0] | 4 files, 2 scripts, SKILL.md 35 lines | - |
| `shorts-producer` | Shared 9:16 Short engine: timeline phases, retention arc, QC list | any vertical Short or TikTok; beat plan; retention arc | avatar-realistic-musetalk-rejected, retro-shorts | generic [retro 3, PA 1, AT 2, RM 1] | 3 files, 0 scripts, SKILL.md 52 lines | generic->brand dep: retro-shorts; in dependency cycle |
| `shorts-retention-editing` | Retention editing rules for a Short (stub; rules live in the retention card) | first cut; change cadence; loop; YouTube rules | - | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 9 lines | stub-to-card |
| `subtitle-asr-draft` | ASR draft of Egyptian Arabic with English terms for subtitles or a dub source | transcribe; ASR; draft subtitles | meaning-first-dub-localization, word-captions-arabic-english | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 44 lines | in dependency cycle |
| `temporal-denoise` | Conform to CFR once, then temporal denoise (stub; card holds rules) | noisy footage; boiling skin | - | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 9 lines | stub-to-card |
| `tts-best-of-n-take-selection` | Render N seeds per line and pick the best by hard filters and metrics | best take; seeds; WER; ECAPA | meaning-first-dub-localization, tts-blind-ab-test, tts-voice-clone-ab-tuning | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 28 lines | in dependency cycle |
| `tts-blind-ab-test` | Blind A/B of two variants for the owner with a hidden key | A/B test; blind test; owner ear | tts-voice-clone-ab-tuning | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 28 lines | in dependency cycle |
| `tts-english-clone-english-recipe` | English narration in the owner's cloned voice with the English-clone TTS; benchmark anchor | English-clone; English narration recipe | tts-best-of-n-take-selection, tts-blind-ab-test, tts-voice-clone-ab-tuning | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 41 lines | - |
| `tts-voice-clone-ab-tuning` | Clone or improve a real person's voice with local TTS, blind A/B per variable; holds the approved English chain notes | clone voice; Chatterbox; LoRA; English voice | automatest-training, meaning-first-dub-localization, tts-best-of-n-take-selection, tts-blind-ab-test, voice-cleanup-loudness, voice-clone-lora-training | generic [retro 0, PA 0, AT 4, RM 0] | 10 files, 4 scripts, SKILL.md 70 lines | generic->brand dep: automatest-training; in dependency cycle; box mirror: 1 differ, 8 only in repo |
| `video-delivery-drive-and-publish` | Hand a finished video to the owner through a Drive folder and link | deliver; Drive link; hand off | - | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 52 lines | box mirror: 1 differ |
| `video-producer` | Legacy 3-mode router and workstation engine notes; superseded by the root entry and the media cards | old name video-producer; 3-mode router; digital twin plan; restoration engine notes | avatar-realistic-musetalk-rejected | generic [retro 2, PA 1, AT 1, RM 1] | 5 files, 0 scripts, SKILL.md 36 lines | redirect-target; in dependency cycle |
| `video-qa-gate` | QA pack and mechanical gate before showing or delivering any render | before showing a render; QA; gate; contact sheet | external-review-triage, loudness-mastering | generic [retro 0, PA 0, AT 0, RM 0] | 26 files, 24 scripts, SKILL.md 79 lines | box mirror: 1 differ, 24 only in repo |
| `voice-cleanup-loudness` | Clean a recorded presenter voice (room noise, music bleed) and level it | noisy voice; clean voice; DeepFilterNet | loudness-mastering, tts-voice-clone-ab-tuning | generic [retro 0, PA 0, AT 0, RM 0] | 5 files, 3 scripts, SKILL.md 73 lines | 1 dead ref; in dependency cycle; box mirror: 1 differ, 3 only in repo |
| `voice-clone-lora-training` | Fine-tune a local TTS into a single-speaker LoRA on a 6 GB GPU | LoRA voice training; Qwen3-TTS | workstation-gpu-session, tts-blind-ab-test, tts-voice-clone-ab-tuning | generic [retro 0, PA 0, AT 0, RM 0] | 2 files, 0 scripts, SKILL.md 27 lines | in dependency cycle |
| `word-captions-arabic-english` | Word-synced burned-in Arabic/English captions with inline LTR terms | captions; subtitles burned in; word timing; RTL | meaning-first-dub-localization, subtitle-asr-draft | generic [retro 0, PA 0, AT 0, RM 0] | 9 files, 7 scripts, SKILL.md 82 lines | in dependency cycle; box mirror: 1 differ, 7 only in repo |
<!-- SKILLMAP:SKILLS:END -->

### 3.1 Skill-internal references and templates (markdown, templates, schemas)

<!-- SKILLMAP:SKILLFILES:START -->
| File | Kind | What it is |
| --- | --- | --- |
| `skills/ai-generated-asset-provenance/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/ai-generated-asset-provenance/templates/PROVENANCE.md` | template | Provenance and licence check: <asset file> |
| `skills/ai-video-restore-relight/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/anime-art-upscale-x4/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/anime-drawn-mouth-set/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/anime-motion-expression-timeline/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/anime-portrait-layer-split/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/anime-portrait-talking-rig/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/anime-portrait-talking-rig/references/approved-v4-recipe.md` | reference | Approved anime presenter avatar: v4 recipe and decision record |
| `skills/anime-portrait-talking-rig/templates/expressions.example.json` | template |  |
| `skills/anime-portrait-talking-rig/templates/portrait.example.json` | template |  |
| `skills/anime-viseme-timing/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/aroll-edit-conform/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/asset-licences-log/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/brand-overlay-loader/SKILL.md` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/brand-overlay-loader/SKILL.md` | reference | Automatest Shorts Brand v1.1, Zen-Automation Music & 50/50 Framing Reference |
| `skills/brand-overlay-loader/SKILL.md` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/brand-overlay-loader/SKILL.md` | reference | English expressive script v2 |
| `skills/brand-overlay-loader/SKILL.md` | reference | Automatest course: English AI-dubbed edition (voice, dub, avatar, Udemy rules) |
| `skills/brand-overlay-loader/SKILL.md` | reference | Automatest 16:9 Studio Broadcast Training Specification |
| `skills/avatar-hyperframes-character-eval/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/avatar-likeness-voice-acceptance/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/avatar-pixel-companion/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/avatar-realistic-digital-twin/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/avatar-realistic-heygen-free-tier/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/avatar-realistic-musetalk-rejected/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/avatar-realistic-synthetic-still/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/bgm-vocal-pocket-mix/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/brand-kit-manifest/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/brand-kit-manifest/templates/brand-kit.example.json` | template |  |
| `skills/brand-video-pipeline/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/broll-fair-use-sourcing/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/capture-brief-presenter/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/colour-grade-node-chain/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/end-card-stinger/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/end-card-stinger/templates/EndCard.tsx` | template | End card = the LAST thing in the timeline, AFTER the final voice/video frame. No captions... |
| `skills/expressive-voice-recording-script/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/expressive-voice-recording-script/references/take-qc-before-cloning.md` | reference | QC of a delivered recording before it goes to any cloner (Orchestrator addition) |
| `skills/expressive-voice-recording-script/templates/lexicon.example.tsv` | template |  |
| `skills/expressive-voice-recording-script/templates/recording-script-template.md` | template | <Language> expressive recording script v<n> |
| `skills/external-review-triage/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/external-review-triage/templates/review_findings_log.md` | template | Review of <draft vN> (inputs/review_<vN>.md): each finding checked against real frames |
| `skills/gpu-job-on-shared-workstation/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/gpu-job-on-shared-workstation/templates/ROLLBACK.md` | template | ROLLBACK log - <task> (started <date time zone>) |
| `skills/loudness-mastering/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/matte-temporal-smoothing/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/meaning-first-dub-localization/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/meaning-first-dub-localization/templates/script-review.md` | template | Dub script review: <clip id> (<date>, times in clip seconds) |
| `skills/motion-graphics-beats/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/motion-graphics-beats/templates/Beats.tsx` | template | Motion-graphics beat templates (REVAMP 2026-12-11), from the measured prototype in refere... |
| `skills/brand-overlay-loader/SKILL.md` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/brand-overlay-loader/SKILL.md` | reference | retro Brand Palette, 4-Mode Framing Architecture, and Pixel Coordinates (Formula v8.0 Spec) |
| `skills/brand-overlay-loader/SKILL.md` | reference | Private-GitHub-First & Zero-Drive-Junk Episode Lifecycle (Formula v9.0) |
| `skills/brand-overlay-loader/SKILL.md` | reference | Digital Twin Multi-Plate A-Roll, Cinema Studio B-Roll Optics & Active-Pill Subtitles (For... |
| `skills/brand-overlay-loader/SKILL.md` | reference |  |
| `skills/brand-overlay-loader/SKILL.md` | reference | retro field lessons, episodes 1 (remake) and 2 (Mario Short) |
| `skills/brand-overlay-loader/SKILL.md` | reference | Field-tested overrides and open conflicts (retro) |
| `skills/brand-overlay-loader/SKILL.md` | reference | Field-tested stage skills for retro Shorts (added by Shorts Director, retro owner) |
| `skills/brand-overlay-loader/SKILL.md` | reference | HD video restoration and matting (stub) |
| `skills/brand-overlay-loader/SKILL.md` | reference | retro Gaming Flavor Reference (`@example-channel` Formula v8.1) |
| `skills/brand-overlay-loader/SKILL.md` | reference | OST-Referenced Adaptive Game Music & Natural Studio Voice Guide (Formula v6) |
| `skills/brand-overlay-loader/SKILL.md` | reference | retro owner preferences and hard gates (the shorts director's checklist) |
| `skills/brand-overlay-loader/SKILL.md` | reference | Top Game Essayist Craft & MIT-Licensed Skill Patterns (Formula v6) |
| `skills/brand-overlay-loader/SKILL.md` | reference | Remotion Architecture, Audio Mastering, FFmpeg Export, and 17-Point Formula v8.0 QC Gate |
| `skills/brand-overlay-loader/SKILL.md` | reference | retro Script Structure, Cold-Open to Mosaic-Outro Formula, and Google Drive Queue |
| `skills/presenter-framing-vertical/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/presenter-framing-vertical/templates/CalloutDock.tsx` | template | Callout / badge dock for PRESENTER shots. Default: the band below the face-exclusion zone... |
| `skills/presenter-framing-vertical/templates/PresenterFrame.tsx` | template | Presenter video (raw or matte-composited) framed the way that never crops more than the c... |
| `skills/presenter-matting/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/presenter-plate-cleanup/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/presenter-plate-cleanup/references/commercial-license-matrix.md` | reference | Commercial-Safe Open-Source AI Video Restoration & Re-lighting License Matrix |
| `skills/presenter-plate-cleanup/references/digital-twin-lipsync-and-cinema-optics.md` | reference | Commercial-Safe 6 GB VRAM Digital Twin, Lip-Sync, MediaPipe Swap & Cinema Studio Optics |
| `skills/publish-metadata-preflight/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/remotion-vertical-short/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/remotion-vertical-short/templates/PhraseCaption.tsx` | template | Phrase-chunk karaoke caption: one short phrase at a time, active word pops + takes its em... |
| `skills/remotion-vertical-short/templates/PixelCharacter.tsx` | template | Mascot / pixel presenter: one transparent sprite per state from brand-kit.assets.characte... |
| `skills/remotion-vertical-short/templates/Root.tsx` | template |  |
| `skills/remotion-vertical-short/templates/Short.tsx` | template | Composition: COLD OPEN (no voice) -> presenter timeline (shots, captions over speech only... |
| `skills/remotion-vertical-short/templates/bidiRuns.ts` | template | Group caption words into bidi runs: consecutive Latin (LTR) words become ONE ltr run so a... |
| `skills/remotion-vertical-short/templates/export_overlays.ts` | template | Export the QA inputs from the composition's own data and geometry (layout.ts), so the gat... |
| `skills/remotion-vertical-short/templates/fonts.ts` | template | Loads the kit's font files before the first frame renders (delayRender), so Arabic shapin... |
| `skills/remotion-vertical-short/templates/index.ts` | template |  |
| `skills/remotion-vertical-short/templates/layout.ts` | template | ONE geometry source for the composition AND the QA exports (overlays.json, captions.json,... |
| `skills/remotion-vertical-short/templates/package.json` | template |  |
| `skills/remotion-vertical-short/templates/remotion.config.ts` | template |  |
| `skills/remotion-vertical-short/templates/storyboard.example.json` | template |  |
| `skills/remotion-vertical-short/templates/theme.ts` | template | Brand-agnostic theme: everything comes from remotion/public/brand/brand-kit.json (see bra... |
| `skills/remotion-vertical-short/templates/tsconfig.json` | template |  |
| `skills/retro-bgm-sfx/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/retro-sfx-synth/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/workstation-fan-control/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/workstation-gpu-session/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/short-cold-open/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/short-cold-open/templates/ColdOpen.tsx` | template | Cold open BEFORE the voice: at least house minimum (cold_open.min_s) total = quick build-... |
| `skills/short-ending-freeze/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/shorts-producer/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/shorts-producer/references/shared-shorts-laws.md` | reference | Shared 9:16 Studio Master Short-Form Engineering Laws |
| `skills/shorts-retention-editing/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/subtitle-asr-draft/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/temporal-denoise/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/tts-best-of-n-take-selection/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/tts-blind-ab-test/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/tts-voice-clone-ab-tuning/SKILL.md` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/tts-voice-clone-ab-tuning/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/tts-voice-clone-ab-tuning/references/approved-voice-baseline-v.md` | reference | Automatest course English voice: baseline "V" (now the FALLBACK) |
| `skills/tts-voice-clone-ab-tuning/references/chatterbox-nano-default-voice.md` | reference | Default Automatest course English dub voice: Chatterbox Nano + DeepFilterNet3 cleanup (fa... |
| `skills/tts-voice-clone-ab-tuning/templates/ab-notes.md` | template | <Test name> A/B (<date>, <machine>, times <zone>) |
| `skills/tts-voice-clone-ab-tuning/templates/preset.example.json` | template |  |
| `skills/video-delivery-drive-and-publish/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/video-producer/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/video-producer/references/commercial-license-matrix.md` | reference | Commercial-Safe SPDX License Matrix (Video Producer v1.0) |
| `skills/video-producer/references/digital-twin-cinema-and-presets.md` | reference | 6 GB VRAM Digital Twin Lip-Sync, MediaPipe Swap, Cinema Optics & Production Presets |
| `skills/video-producer/references/restoration-and-3pt-re*.md` | reference | Restoration (stub; the old 3-point stage is gone) |
| `skills/video-qa-gate/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/voice-cleanup-loudness/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/voice-clone-lora-training/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
| `skills/word-captions-arabic-english/qa.yaml` | other | Skill QA declaration. Schema: docs/skill-map/QA_SCHEMA.md. Thresholds name house keys onl... |
<!-- SKILLMAP:SKILLFILES:END -->

### 3.2 Skill scripts

<!-- SKILLMAP:SCRIPTS:START -->
| Script | Skill | What it is |
| --- | --- | --- |
| `skills/ai-generated-asset-provenance/scripts/c2pa_probe.py` | ai-generated-asset-provenance | Quick, dependency-free check for an embedded C2PA / Content Credentials manifes... |
| `skills/anime-motion-expression-timeline/scripts/cue_check.py` | anime-motion-expression-timeline | cue_check.py EXPR.json WORDS.json DURATION_S [--write-glances] |
| `skills/anime-portrait-talking-rig/scripts/make_clip.sh` | anime-portrait-talking-rig | End to end, CPU only: Rhubarb mouth cues -> faster-whisper word times -> master... |
| `skills/anime-portrait-talking-rig/scripts/master_audio.sh` | anime-portrait-talking-rig | Master a voice wav to house integrated loudness, true peak <= house true-peak c... |
| `skills/anime-portrait-talking-rig/scripts/measure_grid.py` | anime-portrait-talking-rig | Gridded, labelled zoom crop of the ORIGINAL portrait for measuring the config c... |
| `skills/anime-portrait-talking-rig/scripts/prep.py` | anime-portrait-talking-rig | Make the rig layers ONCE from a portrait: figure alpha, background plate, clean... |
| `skills/anime-portrait-talking-rig/scripts/qa.py` | anime-portrait-talking-rig | QA pack for a rig clip: contact sheet, 2x head-tracked mouth crops, sync plot +... |
| `skills/anime-portrait-talking-rig/scripts/render.py` | anime-portrait-talking-rig | Talking 2D portrait rig (CPU only: numpy + OpenCV + ffmpeg). Generalised from a... |
| `skills/anime-portrait-talking-rig/scripts/upscale_x4.py` | anime-portrait-talking-rig | Real-ESRGAN x4 (RealESRGAN_x4plus_anime_6B, BSD-3) on CPU with PyTorch. RRDBNet... |
| `skills/anime-portrait-talking-rig/scripts/words.py` | anime-portrait-talking-rig | Word timings for the expression/head timeline: faster-whisper (MIT) on CPU. |
| `skills/aroll-edit-conform/scripts/build_edit.py` | aroll-edit-conform | Apply an EDL (cuts + speed-ups) to a presenter video AND its clean voice, produ... |
| `skills/bgm-vocal-pocket-mix/scripts/bgm_vocal_pocket.sh` | bgm-vocal-pocket-mix | Make the "under voice" BGM stem: highpass + 2.4 kHz vocal-pocket dip, then set... |
| `skills/brand-kit-manifest/scripts/brand_isolation_check.py` | brand-kit-manifest | brand_isolation_check.py [--allow retro/automatest] KIT.json [PATH ...]: fail (ex... |
| `skills/brand-video-pipeline/scripts/check_env.sh` | brand-video-pipeline | Preflight for the whole pipeline: tools, python modules, disk, GPU-sharing remi... |
| `skills/broll-fair-use-sourcing/scripts/cut_broll.sh` | broll-fair-use-sourcing | Cut ONE short, muted, pixel-downsampled B-roll clip from a public video and app... |
| `skills/end-card-stinger/scripts/key_stinger.sh` | end-card-stinger | Remove a stinger's flat grey/dark plate so it can be laid over your own backdro... |
| `skills/gpu-job-on-shared-workstation/scripts/gpu_session.sh` | gpu-job-on-shared-workstation | One GPU session on a shared workstation: stop a resident GPU service ONCE (user... |
| `skills/gpu-job-on-shared-workstation/scripts/thermal_watch.sh` | gpu-job-on-shared-workstation | Watch CPU and GPU temperature while a job runs; pause (SIGSTOP) the WHOLE job a... |
| `skills/gpu-job-on-shared-workstation/scripts/vram_guard_run.sh` | gpu-job-on-shared-workstation | Run one GPU job under a VRAM ceiling: poll nvidia-smi every 200 ms, kill the jo... |
| `skills/loudness-mastering/scripts/loudnorm_master.sh` | loudness-mastering | Two-pass (measured) loudnorm of the audio track, video stream-copied, AAC 192k/... |
| `skills/loudness-mastering/scripts/master_linear.sh` | loudness-mastering | Linear master that keeps the mixed section balance: measure integrated loudness... |
| `skills/loudness-mastering/scripts/measure_loudness.sh` | loudness-mastering | Measure integrated loudness, LRA, true peak and (optionally) the noise floor of... |
| `skills/loudness-mastering/scripts/peak_windows.sh` | loudness-mastering | Sample-peak of WINDOW-second hops on any audio/video file. Read-only. |
| `skills/loudness-mastering/scripts/segment_loudness.sh` | loudness-mastering | Integrated loudness (LUFS) and true peak of named time sections of ONE file. Re... |
| `skills/matte-temporal-smoothing/scripts/_vio.py` | matte-temporal-smoothing | Tiny streaming ffmpeg frame reader/writer shared by the matte scripts (gray or... |
| `skills/matte-temporal-smoothing/scripts/alpha_temporal_ema.py` | matte-temporal-smoothing | alpha_temporal_ema.py ALPHA.mkv SOURCE.mp4 OUT_ALPHA.mkv [--k 0.75] [--thr 6] [... |
| `skills/matte-temporal-smoothing/scripts/light_wrap.py` | matte-temporal-smoothing | light_wrap.py FG.mp4 ALPHA.mkv BG.mp4 OUT.mkv [--width 2.5] [--strength 0.08] [... |
| `skills/meaning-first-dub-localization/scripts/mix_bed.py` | meaning-first-dub-localization | Mix placed dub lines over a synthetic room-tone bed, then light mastering. Neve... |
| `skills/meaning-first-dub-localization/scripts/place_lines.py` | meaning-first-dub-localization | Place dubbed lines at NATURAL speed (atempo 1.0, never time-stretched) and pick... |
| `skills/meaning-first-dub-localization/scripts/wer.py` | meaning-first-dub-localization | Word error rate of an ASR read-back against the script that was meant to be spo... |
| `skills/presenter-matting/scripts/matte_headroom.py` | presenter-matting | Does the SOURCE already clip the presenter's head? Sample the alpha matte (gray... |
| `skills/presenter-matting/scripts/refine_matte.py` | presenter-matting | Soften matte edge shimmer cheaply on CPU from a SAVED matte (no re-run of segme... |
| `skills/presenter-matting/scripts/rvm_composite.py` | presenter-matting | BLOCKED by owner decision (2026-12-11): RobustVideoMatting (GPL-3.0). Kept for... |
| `skills/publish-metadata-preflight/scripts/publish_metadata_check.py` | publish-metadata-preflight | Lint a publish-metadata json BEFORE it is shown to the owner for a yes. Never p... |
| `skills/remotion-vertical-short/scripts/render_short.sh` | remotion-vertical-short | Render the Remotion composition (raw: house encode.remotion_raw), conform in ON... |
| `skills/retro-bgm-sfx/scripts/synth_chiptune.py` | retro-bgm-sfx | Synthesize an ORIGINAL chiptune BGM loop from oscillators (no samples => no lic... |
| `skills/retro-sfx-synth/scripts/synth_sfx.py` | retro-sfx-synth | Tiny 8-bit SFX kit (own work, no samples). Usage: synth_sfx.py OUTDIR [--only b... |
| `skills/workstation-fan-control/scripts/fan_bench.sh` | workstation-fan-control | fan_bench.sh [-d SECONDS=240] [-p power-saver/balanced] [-m "stock render full... |
| `skills/workstation-fan-control/scripts/fan_session.sh` | workstation-fan-control | fan_session.sh [--fan render/full/stock] [--profile power-saver/balanced] [--ho... |
| `skills/workstation-fan-control/scripts/fanlog.sh` | workstation-fan-control | fanlog.sh OUT.csv [INTERVAL_S=2] [STOP_C=92] : read-only sampler (no sudo). Exi... |
| `skills/workstation-fan-control/scripts/install-fans-during-jobs.sh` | workstation-fan-control | ONE-TIME, run by the owner (needs his sudo password; agents never see it): |
| `skills/workstation-fan-control/scripts/load_gpu.py` | workstation-fan-control | GPU load for fan benchmarks: fp16 matmul loop for D seconds, prints iterations.... |
| `skills/workstation-fan-control/scripts/fans-during-jobs` | workstation-fan-control | fans-during-jobs: ROOT helper for the asus-wmi Linux laptop workstation fans (asus-wmi hwmon).... |
| `skills/short-ending-freeze/scripts/lookaway_detect.py` | short-ending-freeze | Find the exact frame where a presenter stops performing (looks down / away, rea... |
| `skills/short-ending-freeze/scripts/map_edit_frames.py` | short-ending-freeze | Map edited A-roll frames back to SOURCE frames (MAE in a small search window). |
| `skills/tts-voice-clone-ab-tuning/scripts/blind_pair.py` | tts-voice-clone-ab-tuning | Make a blind A/B pair: mux two audio tracks onto the same video under neutral l... |
| `skills/tts-voice-clone-ab-tuning/scripts/pick_best_take.py` | tts-voice-clone-ab-tuning | Best-of-N auto-pick: render each line N times (different seeds), score every ta... |
| `skills/tts-voice-clone-ab-tuning/scripts/render_log.py` | tts-voice-clone-ab-tuning | Reproducibility: append one JSON line per TTS render. Import and call log_rende... |
| `skills/tts-voice-clone-ab-tuning/scripts/voice_metrics.py` | tts-voice-clone-ab-tuning | Screening metrics for a rendered voice (they screen candidates; the owner's ear... |
| `skills/video-qa-gate/scripts/alpha_check.py` | video-qa-gate | alpha_check.py ALPHA.mkv FINAL.mp4 [--plan PLAN.json] |
| `skills/video-qa-gate/scripts/alpha_shimmer.py` | video-qa-gate | alpha_shimmer.py ALPHA_VIDEO SOURCE_VIDEO [--max-frames 240]: static-edge alpha... |
| `skills/video-qa-gate/scripts/bgm_under_voice.py` | video-qa-gate | bgm_under_voice.py FINAL VOICE_STEM MUSIC_STEM [--plan PLAN.json] |
| `skills/video-qa-gate/scripts/caption_contrast.py` | video-qa-gate | caption_contrast.py FINAL.mp4 CAPTIONS.json |
| `skills/video-qa-gate/scripts/caption_crop.sh` | video-qa-gate | 2x zoom crop of a RENDERED frame, to inspect joined Arabic glyphs, the Arabic/L... |
| `skills/video-qa-gate/scripts/cfr_check.py` | video-qa-gate | cfr_check.py FILE [--max-jitter 0.05] [--frames 600]: is the video constant fra... |
| `skills/video-qa-gate/scripts/edge_halo.py` | video-qa-gate | edge_halo.py ALPHA.mkv FINAL.mp4 |
| `skills/video-qa-gate/scripts/enc_test.sh` | video-qa-gate | enc_test.sh REF_LOSSLESS.mkv OUT_DIR: re-run the REVAMP encode A/B (house final... |
| `skills/video-qa-gate/scripts/framing_stability.py` | video-qa-gate | framing_stability.py ALPHA.mkv: vertical bounce of the presenter against the ba... |
| `skills/video-qa-gate/scripts/grid_frame.sh` | video-qa-gate | Full-size still with a labelled y-grid (and a light x-grid) so you can MEASURE... |
| `skills/video-qa-gate/scripts/headroom.py` | video-qa-gate | headroom.py ALPHA.mkv --size WxH [--video FINAL.mp4] [--yunet MODEL.onnx] [--pl... |
| `skills/video-qa-gate/scripts/loop_seam_check.py` | video-qa-gate | loop_seam_check.py LOOP.mp4 [--max-ratio R] |
| `skills/video-qa-gate/scripts/luma_scan.sh` | video-qa-gate | Per-frame luma scan: min/avg luma, frames darker than a threshold (black / came... |
| `skills/video-qa-gate/scripts/overlay_face_overlap.py` | video-qa-gate | overlay_face_overlap.py OVERLAYS.json --alpha ALPHA.mkv [--render FINAL --clean... |
| `skills/video-qa-gate/scripts/presenter_track.py` | video-qa-gate | presenter_track.py ALPHA.mkv [--out track.json]: per-frame head+hair box of the... |
| `skills/video-qa-gate/scripts/preview_sheet.sh` | video-qa-gate | Optional 2x2 contact sheet for preview stills (house key qa_review.preview_stil... |
| `skills/video-qa-gate/scripts/qa_gate.sh` | video-qa-gate | Mechanical delivery gate on the FINAL file. Exit 1 if any check fails. Judge th... |
| `skills/video-qa-gate/scripts/qa_sheets.sh` | video-qa-gate | QA pack: per-time stills + N-up contact sheets WITH and WITHOUT guides drawn by... |
| `skills/video-qa-gate/scripts/reverbtail.py` | video-qa-gate | reverbtail.py FILE.wav [...]: median level 20-90 ms after speech offsets vs the... |
| `skills/video-qa-gate/scripts/sfx_density.py` | video-qa-gate | sfx_density.py PLAN.json: SFX density from the exported plan (house sfx_mix, de... |
| `skills/video-qa-gate/scripts/skinhue.py` | video-qa-gate | skinhue.py VIDEO [...] [--ss 4] [--crop W:H:X:Y]: mean Y, Cb, Cr, hue angle and... |
| `skills/video-qa-gate/scripts/split_headroom.py` | video-qa-gate | split_headroom.py ALPHA.mkv --panel Y0:Y1 --size WxH [--source-alpha PLATE_ALPH... |
| `skills/video-qa-gate/scripts/voiceqa.py` | video-qa-gate | voiceqa.py REF.wav [CAND.wav ...]: noise floor, speech level, SNR proxy, 4-8 kH... |
| `skills/video-qa-gate/scripts/vqmetrics.py` | video-qa-gate | Objective presenter-quality metrics (Shorts Director revamp). Usage: |
| `skills/voice-cleanup-loudness/scripts/demucs_vocals.py` | voice-cleanup-loudness | Demucs htdemucs vocal isolation (CPU), soundfile I/O, no torchaudio. |
| `skills/voice-cleanup-loudness/scripts/dfn_denoise.py` | voice-cleanup-loudness | Gentle DeepFilterNet3 denoise of a 48 kHz mono wav (CPU). MIT / Apache-2.0. |
| `skills/voice-cleanup-loudness/scripts/voice_chain.sh` | voice-cleanup-loudness | Voice chain: raw -> (Demucs vocals) -> highpass 80 Hz -> linear gain to TARGET... |
| `skills/word-captions-arabic-english/scripts/asr_profile.py` | word-captions-arabic-english | Pick the ASR profile from house file (key `asr`): GPU large-v3 int8_float16 whe... |
| `skills/word-captions-arabic-english/scripts/caption_sync.py` | word-captions-arabic-english | caption_sync.py check/fix AUDIO.wav WORDS.json [--out FIXED.json] |
| `skills/word-captions-arabic-english/scripts/ctc_align.py` | word-captions-arabic-english | ctc_align.py WAV WORDS.json OUT.json [--lang en/ar] [--device cuda/cpu] |
| `skills/word-captions-arabic-english/scripts/onset_snap.py` | word-captions-arabic-english | Energy-based onset snapping of word starts. ASR word starts are often 50-150 ms... |
| `skills/word-captions-arabic-english/scripts/remap_timeline.py` | word-captions-arabic-english | Remap word timestamps from the SOURCE timeline to the EDITED timeline using an... |
| `skills/word-captions-arabic-english/scripts/spoken_vs_script.py` | word-captions-arabic-english | spoken_vs_script.py SCRIPT.txt WORDS.json [--out report.json] |
| `skills/word-captions-arabic-english/scripts/transcribe_words.py` | word-captions-arabic-english | faster-whisper word timestamps -> RAW token json (never edited by hand; normali... |
<!-- SKILLMAP:SCRIPTS:END -->

## 4. Cards, shared code, references, tests

### 4.1 Cards (Level 1 media cards and Level 2 aspect cards)

<!-- SKILLMAP:CARDS:START -->
| Card | Kind | House keys owned | Skills it links |
| --- | --- | --- | --- |
| `cards/aspects/broll-licensing.md` | aspects | broll.max_clip_s | - |
| `cards/aspects/captions-ar-en.md` | aspects | asr, captions | word-captions-arabic-english |
| `cards/aspects/character-animation.md` | aspects | anime | anime-motion-expression-timeline, video-qa-gate |
| `cards/aspects/colour-correction.md` | aspects | picture.conform_vf, picture.hdr_tonemap_vf, picture.grade_balance_vf, picture.face_luma_target_8bit | video-qa-gate |
| `cards/aspects/colour-grading.md` | aspects | picture.order, picture.grade_look_vf, picture.grade_skin_vf, picture.grade_finish_vf, picture.skin_hue_target_deg, picture.luts, picture.vignette_rule | video-qa-gate |
| `cards/aspects/denoise.md` | aspects | picture.temporal_denoise_vf, picture.temporal_denoise_dark_take_sigma, picture.grain, picture.deband_vf, picture.deband_rule, picture.video_denoise | video-qa-gate |
| `cards/aspects/encoding-delivery.md` | aspects | encode.final, encode.draft, encode.remotion_concurrency, encode.remotion_raw, delivery, encode.rawvideo_pipe, encode.done_marker, encode.background_jobs, encode.inputs | remotion-vertical-short, video-qa-gate |
| `cards/aspects/explainer-structure.md` | aspects | explainer | - |
| `cards/aspects/framing-safe-zones.md` | aspects | safe_zones_1080x1920.top, safe_zones_1080x1920.bottom, safe_zones_1080x1920.right, safe_zones_1080x1920.left, framing | remotion-vertical-short, video-qa-gate |
| `cards/aspects/lighting-capture.md` | aspects | - | - |
| `cards/aspects/loudness-mastering.md` | aspects | loudness.integrated_lufs, loudness.true_peak_max_dbtp, loudness.limiter_dbfs, loudness.limiter_oversample_hz, loudness.method, bgm.under_voice_lufs, bgm.under_voice_mode, bgm.under_voice_lu, bgm.under_voice_lu_range, bgm.no_voice_music_lufs_range, bgm.under_voice_note, bgm.vocal_pocket_eq, bgm.highpass_hz, bgm.long_dialogue, sfx_mix | loudness-mastering |
| `cards/aspects/matting-cutout.md` | aspects | matte.coarse, matte.refine, matte.temporal, matte.feather_sigma_px, matte.light_wrap, matte.edge, matte.script | matte-temporal-smoothing, video-qa-gate |
| `cards/aspects/motion-graphics-beats.md` | aspects | motion, style_packs | motion-graphics-beats, remotion-vertical-short, video-qa-gate |
| `cards/aspects/qa-gate.md` | aspects | qa_thresholds, qa_review | video-qa-gate |
| `cards/aspects/retention-editing.md` | aspects | cold_open.min_s, cold_open.house_s, cold_open.voice_from_frame0, retention | video-qa-gate |
| `cards/aspects/shorts-formula.md` | aspects | shorts_formula | - |
| `cards/aspects/subtitles.md` | aspects | - | - |
| `cards/aspects/thermal-gpu-session.md` | aspects | workstation | gpu-job-on-shared-workstation, workstation-fan-control |
| `cards/aspects/upscaling-resize.md` | aspects | picture.upscale, picture.sharpen_last_vf, picture.sharpen_max | - |
| `cards/aspects/voice-cleanup.md` | aspects | denoise.deepfilternet_cmd, denoise.deepfilternet_atten_lim_db, denoise.drop, denoise.podcast_atten_lim_db, denoise.scope | video-qa-gate |
| `cards/media-types/long-form-explainer.md` | media-types | - | automatest-training |
| `cards/media-types/vertical-short.md` | media-types | - | automatest-shorts, shorts-producer |
| `cards/media-types/avatar-anime-cartoon.md` | media-types | - | ai-generated-asset-provenance, anime-drawn-mouth-set, anime-motion-expression-timeline, anime-portrait-talking-rig, anime-viseme-timing, avatar-likeness-voice-acceptance |
| `cards/media-types/avatar-digital-twin.md` | media-types | - | avatar-likeness-voice-acceptance, avatar-realistic-digital-twin, avatar-realistic-heygen-free-tier, avatar-realistic-musetalk-rejected, avatar-realistic-synthetic-still |
| `cards/media-types/avatar-pixel-companion.md` | media-types | - | avatar-pixel-companion |
| `cards/media-types/dub-localization.md` | media-types | - | meaning-first-dub-localization, subtitle-asr-draft, tts-best-of-n-take-selection, tts-blind-ab-test, tts-voice-clone-ab-tuning |
| `cards/media-types/long-form-explainer.md` | media-types | - | retro-shorts |
| `cards/media-types/vertical-short.md` | media-types | - | brand-kit-manifest, retro-shorts, video-delivery-drive-and-publish |
| `cards/media-types/unbranded.md` | media-types | - | brand-kit-manifest |
<!-- SKILLMAP:CARDS:END -->

### 4.2 Shared code, assets and references

<!-- SKILLMAP:SHARED:START -->
| File | What it is |
| --- | --- |
| `references/avatar-voice-dub-license-addendum.md` | Licence addendum: anime avatar, voice clone and dub tools |
| `references/commercial-license-matrix.md` | Commercial-Safe SPDX License Matrix (Video Producer v2.1.0) |
| `references/digital-twin-cinema-and-presets.md` | 4-Pass `<= 4.8 GB` Digital Twin Lip-Sync, MediaPipe Swap & 6x6 Cinema Studio Optics |
| `references/house/agy-anime-lessons.md` | agy anime-broadcast job: lessons verified against its source (2026-12-11) |
| `references/house/canonical-copies.md` | Canonical copies (Level 3) |
| `references/house/engine-overview.md` | Engine overview (Level 3 reference) |
| `references/house/repo-study-top10.md` | Video-skill repo study (top-10 ranking + Raycfu reel list), 2026-12-11 |
| `references/house/revamp-quality-findings.md` | retro REVAMP: presenter image-quality findings (Shorts Director, 2026-12-11, Africa/Cairo) |
| `references/house/router.md` | Full Task Router (Level 2 index) |
| `references/house/standard-way-of-working.md` | Unified Standard Way of Working (`v3.0.0` - Canonical 7-Stage Dual-Stack DAG) |
| `references/restoration-and-3pt-re*.md` | Restoration (stub; the old 3-point stage is gone) |
| `references/workstation-preflight-and-twin-bootstrap.md` | workstation Workstation Pre-Flight, Thermals, Media Pull & Digital-Twin Bootstrap Spec |
| `shared/brand/brand.json` |  |
| `shared/house-standards.json` |  |
| `shared/models-manifest.json` |  |
| `shared/qa-features.json` |  |
| `shared/remotion-template/AnimatedPixelCharacter.tsx` |  |
| `shared/remotion-template/CalloutDockTimed.tsx` | REVAMP decision 2026-12-11: NOT a second CalloutDock. The canonical presenter-shot dock (face-... |
| `shared/remotion-template/ColdOpenCard.tsx` |  |
| `shared/remotion-template/LivingPixelStudio.tsx` | Renders a clean 9:16 pixel studio wall + 8fps flickering torch + bobbing isometric game props... |
| `shared/remotion-template/MattedPresenter.tsx` |  |
| `shared/remotion-template/PixelMosaicOutro.tsx` | Deterministic 12x20 8-bit mosaic dissolve (14 frames = 0.45s) revealing the 1.95s retro Post-Spe... |
| `shared/remotion-template/RetroKaraokeCaption.tsx` |  |
| `shared/remotion/ActivePillCaption.tsx` |  |
| `shared/remotion/AutomatestShortComposition.tsx` |  |
| `shared/remotion/AutomatestTrainingComposition.tsx` |  |
| `shared/scripts/00_auth_gdrive_once.sh` | Formula v9.1 Private-Git-First Bootstrap (native ffmpeg + Remotion stack): |
| `shared/scripts/00_bootstrap_workstation_linux_mint.sh` | Bootstrap Linux Mint GPU workstation RTX 3060 (6 GB VRAM) workstation for video-producer v4.0.0+. |
| `<brand-overlay>/scripts/fetch-intro-stinger.sh` |  |
| `shared/scripts/02_local_matting_and_audio.sh` | Formula v3.0.0 - 10-Stage Commercial-Safe 48 kHz Podcast Voice Isolation & De-Reverb + -26.5 L... |
| `shared/scripts/03_render_and_qc_sheet.sh` | Remotion-UI Render (CRF 16 yuv420p) + one final BT.709 x264 encode (house encode.final: slow,... |
| `shared/scripts/build_continuous_audio_bus.py` | Builds a single click-free, zero-gap continuous master audio bus (audio/master_mix_48k.wav) |
| `shared/scripts/build_qa_checklist.py` | Build a video's QA checklist from the skills it uses (markdown plus JSON). |
| `shared/scripts/enhance_and_matte_presenter.py` | retro Formula v8.1 — 12-Stage Commercial-Free HD Presenter Restoration, 3-Point Re-lighting & Hal... |
| `shared/scripts/gdrive_episode_lifecycle.py` | retro Formula v9.0 — Private-GitHub-First Google Drive Episode I/O & Package Cleaner |
| `shared/scripts/house_standards.py` | Read house numbers from shared/house-standards.json (single source of truth). |
| `shared/scripts/install_local_skill.sh` | Symlinks all AutomatestHQ/chaos-cut skills into local coding agents (OpenCode, Gemini, Clau... |
| `shared/scripts/lossy_generation.py` | lossy_generation.py get FILE / next FILE: lossy-generation bookkeeping for the one-lossy-pass... |
| `shared/scripts/mediapipe_insightface_swap.py` | Apache-2.0 CPU MediaPipe Face Landmarker drop-in replacement for InsightFace (Ditto & LivePort... |
| `shared/scripts/patch_ditto_liveportrait_mediapipe.sh` | Replaces non-commercial InsightFace buffalo_l with Apache-2.0 CPU MediaPipe Face Landmarker. |
| `shared/scripts/podcast_voice_isolator.py` | 10-Stage Commercial-Safe 48 kHz Podcast Voice Isolation & De-Reverb Engine (v3.0.0) |
| `shared/scripts/prepare_episode_media.py` | retro Formula v8.1 — Shared Episode Media Packager & Closed-Hole / Glow-Unmixing Chroma-Key Guar... |
| `shared/scripts/prepare_presenter_matte_v3.py` | Zero-Glow, Halo-Free Presenter Matting, Variational Color Decontamination & BBox Geometry Prob... |
| `shared/scripts/produce_unified_episode.py` | Unified Single-Entrypoint Studio Video Producer (native stack only) (... |
| `shared/scripts/restore_and_relight_presenter.py` | Commercial-safe 12-Stage ffmpeg/OpenCV + Open-Source AI Presenter Restoration Planner. |
| `shared/scripts/digital_twin_runner.py` | workstation 6 GB VRAM Commercial-Safe Digital Twin, Lip-Sync, Cinema Studio Optics & Active-Pill Runne... |
| `shared/scripts/stage_done.sh` | Atomic stage output with a done marker (house key encode.done_marker; agy Retrospective Sessio... |
| `shared/scripts/stream_matte.py` | Streaming presenter matting worker (native stack): BiRefNet (coarse) then ViTMatte-Small (refi... |
| `shared/scripts/trim_clean_broll_no_logos.py` | retro Formula v6 — B-Roll Logo & Trailer Bumper Sanitizer: |
| `shared/scripts/verify_models.py` | verify_models.py NAME FILE [NAME FILE ...] / --list: check downloaded model files against shar... |
| `shared/scripts/video_producer_ctl.py` | Unified 3-Mode Video Producer Controller (v4.0.0). |
| `shared/templates/production_config.schema.json` |  |
<!-- SKILLMAP:SHARED:END -->

### 4.3 Tests (what guards the tree today)

<!-- SKILLMAP:TESTS:START -->
| Test | Guards |
| --- | --- |
| `tests/test_agy_lessons.py` | agy anime-broadcast lessons folded into the cards (PR #20): helpers, gates and drift guards. CPU on... |
| `tests/test_audio_scripts_run.py` | REVAMP: run the real audio scripts on a synthetic clip (not only grep their text). |
| `tests/test_avatar_voice_dub_skills.py` | Guards for the shared anime-avatar, voice-clone and dub skills (Course Producer sync 2026-12-11). |
| `tests/test_cards.py` | Card restructure drift guard (REVAMP 2026-12-11). |
| `tests/test_content_tracks.py` | Issue #18: retro-shorts is native-only; other stacks fail fast with a clear message. |
| `tests/test_orchestrator_voice_avatar_skills.py` | Checks for the orchestrator's granular voice, subtitle-ASR and avatar-experiment skills (router coverage is te... |
| `tests/test_mediapipe_swap.py` | Unit tests for Apache-2.0 CPU MediaPipe drop-in swap, SO(2) 2.2x crop, feathered jaw paste-back & 3... |
| `tests/test_no_duplicate_assets.py` | REVAMP drift guard: every script, template and config exists once. |
| `tests/test_omg_field_skills.py` | Structure and hygiene checks for the retro field-tested stage skills (single-purpose, granular). |
| `tests/test_qa_checklist.py` | Dynamic QA checklist: per-skill qa.yaml declarations, the builder, and the two video templates. |
| `tests/test_repo_hygiene.py` | Repo-wide hygiene gates: compilation, secret/private-path scanning, JSON manifest validity, packagi... |
| `tests/test_revamp_quality_tools.py` | REVAMP quality tools: decided house values, QA metric CLIs, matte smoothing (synthetic clips, CPU,... |
| `tests/test_review_round6.py` | Round 6 (Orchestrator + Course Producer review of e03ed08): caption bidi order, render wiring, no fallback numbers, h... |
| `tests/test_workstation_bootstrap.py` | Regression tests for Linux Mint GPU workstation bootstrap, uv-pip fallback, and pre-flight specs. |
| `tests/test_digital_twin_runner.py` | Unit tests for SPDX commercial license firewall, 4-pass <=4.8 GB Digital Twin, 6x6 Cinema compiler... |
| `tests/test_round10.py` | Round 10: house standards (b) headroom band + golden-ratio eye line, (d) final encode rate cap, (f)... |
| `tests/test_round10_producer.py` | the course producer's re-review of e79c51c: ASR VRAM query failure -> CPU (P1), peak-aware free-VRAM requirement (... |
| `tests/test_round8.py` | Round 8 (PR #20 open review items): exported QA inputs, edge-halo wiring, new QA checks, the course producer's re-... |
| `tests/test_round9.py` | Round 9: house literals leave the scripts (item 4), the drift scan covers scripts (item 2), VRAM un... |
| `tests/test_skill_router.py` | Router completeness: every skills/*/SKILL.md is listed in the top-level SKILL.md Task Router and ha... |
| `tests/test_v2_2_git_first_workflow.py` |  |
| `tests/test_v3_0_unified_v2_enhancements.py` |  |
| `tests/test_video_producer_modes.py` | Unit tests for v4.0.0 3-mode router, beat/training planners, logo firewall, bidi captions, sprites... |
<!-- SKILLMAP:TESTS:END -->

Tests that a reorganisation must keep green or deliberately update: `test_skill_router` (globs `skills/*/SKILL.md`, root capped at 60 lines), `test_cards` (every house value lives only in its owner card), `test_no_duplicate_assets` (identical code copies, drifted same-name scripts under `shared/` and `skills/`), `test_repo_hygiene` (private paths and secrets), `test_omg_field_skills`, `test_round8` to `test_round10_producer` (leftover scans over many files).

## 5. Duplicates, overlaps and tangles (verified this run)

1. **Same-basename reference copies that drifted** (no two are byte-identical): `commercial-license-matrix.md` in `references/` (21 lines), `skills/video-producer/references/` (21 lines) and `skills/presenter-plate-cleanup/references/` (48 lines); `digital-twin-cinema-and-presets.md` in `references/` (32 lines) and `skills/video-producer/references/` (80 lines); `restoration-and-3pt-relighting.md` in the same two places (6 lines each). `test_no_duplicate_assets` does not catch them because it checks only code suffixes.
2. **Four routers.** Root SKILL.md (media cards), AGENTS.md section 1 and README (3-mode), `references/house/router.md` (per skill), `skills/video-producer` (legacy 3-mode). Four copies of the "21 field skills" list (section 2).
3. **One dependency knot.** 27 skills form one strongly connected component through text mentions: all six `anime-*` steps, the five `avatar-realistic-*` and pixel/likeness skills, the TTS family, `word-captions-arabic-english`, `subtitle-asr-draft`, `presenter-matting`, `shorts-producer`, `video-producer`, `brand-kit-manifest` and the three brand skills. Two further pairs: `presenter-plate-cleanup` and `ai-video-restore-relight`, `workstation-gpu-session` and `gpu-job-on-shared-workstation`.
4. **Generic skills that depend on a brand skill** (breaks "brand specifics live in brand kits"): `anime-portrait-talking-rig` and `avatar-pixel-companion` to `automatest-shorts` (and to `retro-shorts` for the pixel companion), `avatar-realistic-digital-twin`, `expressive-voice-recording-script` and `tts-voice-clone-ab-tuning` to `automatest-training`, `brand-kit-manifest`, `presenter-matting` and `shorts-producer` to `retro-shorts`. Conversely `retro-shorts` names 32 other skills and also `automatest-shorts` and `automatest-training` (a cross-brand mention).
5. **GPU and thermal rules in four places** plus two incoming ones: `workstation-gpu-session`, `gpu-job-on-shared-workstation` (scripts `gpu_session.sh`, `thermal_watch.sh`, `vram_guard_run.sh`), `workstation-fan-control` (stub with six scripts) and the card `cards/aspects/thermal-gpu-session.md`; incoming `shared/scripts/workstation_gpu_job.sh` (branch `ChaosEngine/english-dub-chain`) and `skills/gpu-watch` (branch `ChaosEngine/gpu-watch`).
6. **Anime: one rig skill plus five one-file step skills that restate its steps** (`anime-art-upscale-x4`, `anime-portrait-layer-split`, `anime-viseme-timing`, `anime-drawn-mouth-set`, `anime-motion-expression-timeline`; only the last has a script), and an incoming `anime-character-package` that replaces the single-still route for deliverables.
7. **Avatar family of five one-file skills** (`avatar-realistic-*` and likeness acceptance), each one a record, not a procedure.
8. **TTS family**: `tts-voice-clone-ab-tuning` (9 files) plus `tts-best-of-n-take-selection`, `tts-blind-ab-test`, `tts-english-clone-english-recipe`, `voice-clone-lora-training` (one file each) and the approved English chain, which is a reference file today (`chatterbox-nano-default-voice.md`) and a script folder on a branch.
9. **Three caption renderers**: `shared/remotion/ActivePillCaption.tsx`, `shared/remotion-template/RetroKaraokeCaption.tsx`, `skills/remotion-vertical-short/templates/PhraseCaption.tsx`; three Remotion template locations (`shared/remotion`, `shared/remotion-template`, the skill's `templates/`).
10. **Legacy "Formula" scripts in `shared/scripts`** that overlap newer skills: `enhance_and_matte_presenter.py`, `prepare_presenter_matte_v3.py`, `stream_matte.py` and `restore_and_relight_presenter.py` (presenter matting and plate cleanup), `podcast_voice_isolator.py` and `02_local_matting_and_audio.sh` (voice cleanup), `trim_clean_broll_no_logos.py` (B-roll), `produce_unified_episode.py` and `video_producer_ctl.py` (planning).
11. **Brand assets inside generic folders**: `shared/brand/`, `shared/luts/omg_studio_hd_haldclut.png`, `shared/overlays/crt_presenter_window_base_1080x1920.png`, `shared/remotion/Automatest*Composition.tsx`, `<brand-overlay>/scripts/fetch-intro-stinger.sh`, and the whole `skills/brand-overlay-loader/SKILL.md` folder (14 files, several of which read as generic: script and retention playbook, Remotion and ffmpeg QC rules, HD restoration, cloud drive lifecycle).
12. **Oversized skills** (candidates to split): `video-qa-gate` (24 scripts, 91 KB; presenter, audio, caption, sprite and encode gates in one folder), `retro-shorts` (15 files, 76 KB), `anime-portrait-talking-rig` (8 scripts, 82 KB), `remotion-vertical-short` (16 files, 45 KB), `word-captions-arabic-english` (7 scripts, ASR plus alignment plus caption build), `automatest-training` (4 files, 26 KB).
13. **Reachability.** 37 of the 59 skills are linked from no media card (they are reachable only through `references/house/router.md`), including `video-qa-gate`, `loudness-mastering`, `word-captions-arabic-english`, `remotion-vertical-short` and the three workstation skills. Three tracked files are mentioned nowhere else: `shared/overlays/face_safe_zone_guide_v4_1080x1920.png`, `shared/remotion-template/PixelMosaicOutro.tsx`, `skills/expressive-voice-recording-script/references/take-qc-before-cloning.md`.
14. **Install script is flat**: `shared/scripts/install_local_skill.sh` symlinks `skills/*` (depth 1) into the agent skill folders by basename. A category level needs it changed to a recursive find (names stay unique and frontmatter name equals folder name, both enforced by `test_skill_router`).
15. **Rewrite cost of a move**: `skills/<name>` strings appear 209 times inside skills, 119 in cards, 90 in tests, 88 in references, 21 in shared, 9 in README.md, 7 in AGENTS.md, 2 in SKILL.md, 1 in the CI workflow (counted at the snapshot).

### 5.1 Dependency cycles (text-detected)

<!-- SKILLMAP:CYCLES:START -->
- ai-video-restore-relight, presenter-plate-cleanup
- gpu-job-on-shared-workstation, workstation-gpu-session
- 27 skills: anime-art-upscale-x4, anime-drawn-mouth-set, anime-motion-expression-timeline, anime-portrait-layer-split, anime-portrait-talking-rig, anime-viseme-timing, automatest-shorts, automatest-training, avatar-likeness-voice-acceptance, avatar-pixel-companion, avatar-realistic-digital-twin, avatar-realistic-heygen-free-tier, avatar-realistic-musetalk-rejected, avatar-realistic-synthetic-still, brand-kit-manifest, meaning-first-dub-localization, retro-shorts, presenter-matting, shorts-producer, subtitle-asr-draft, tts-best-of-n-take-selection, tts-blind-ab-test, tts-voice-clone-ab-tuning, video-producer, voice-cleanup-loudness, voice-clone-lora-training, word-captions-arabic-english
<!-- SKILLMAP:CYCLES:END -->

## 6. Dead references (12)

Backticked repo paths and markdown links that resolve nowhere (a path also counts as resolved when it exists relative to the skill's own folder).

<!-- SKILLMAP:DEAD:START -->
| File | Kind | Target | Cause |
| --- | --- | --- | --- |
| `cards/aspects/captions-ar-en.md` | path | `skills/speech-clip-content-qa` | box-level skill only (not in this repo) |
| `references/house/repo-study-top10.md` | path | `skills/creative/long-form.md` | quoted path from an outside repo in the study evidence file |
| `references/house/repo-study-top10.md` | path | `skills/creative/storytelling.md` | quoted path from an outside repo in the study evidence file |
| `references/house/repo-study-top10.md` | path | `references/gotchas.md` | quoted path from an outside repo in the study evidence file |
| `skills/asset-licences-log/SKILL.md` | path | `skills/dubbing-voice-avatar` | stale name: no such skill; the provenance rules are skills/ai-generated-asset-provenance |
| `skills/brand-overlay-loader/SKILL.md` | path | `references/approved-v4-recipe.md` | relative to skills/anime-portrait-talking-rig/references/, written without its prefix |
| `skills/broll-fair-use-sourcing/SKILL.md` | path | `skills/dubbing-voice-avatar` | stale name: no such skill; the provenance rules are skills/ai-generated-asset-provenance |
| `skills/matte-temporal-smoothing/SKILL.md` | path | `scripts/__pycache__/_vio.cpython-313.pyc` | stale listing of untracked .pyc files in the stub text |
| `skills/matte-temporal-smoothing/SKILL.md` | path | `scripts/__pycache__/alpha_temporal_ema.cpython-313.pyc` | stale listing of untracked .pyc files in the stub text |
| `skills/matte-temporal-smoothing/SKILL.md` | path | `scripts/__pycache__/light_wrap.cpython-313.pyc` | stale listing of untracked .pyc files in the stub text |
| `skills/brand-overlay-loader/SKILL.md` | path | `shared/audio_samples/bgm_retro_8bit_block_adventure_reference_48k.wav` | audio is git-ignored (*.wav); reference sample is not tracked |
| `skills/voice-cleanup-loudness/SKILL.md` | path | `skills/dubbing-voice-avatar` | stale name: no such skill; the provenance rules are skills/ai-generated-asset-provenance |
| `templates/automatest-anime-short/README.md` | path | `skills/english-dub-chain` | TODO-link: pending component english-dub-chain lands from branch ChaosEngine/english-dub-chain |
| `templates/automatest-anime-short/README.md` | path | `shared/scripts/english_dub_chain` | TODO-link: lands in phase 2 or with a pending branch (named next to it in the file) |
| `templates/automatest-anime-short/README.md` | path | `skills/anime-character-package` | TODO-link: pending component anime-character-package lands from branch ChaosEngine/anime-pkg-spec |
| `templates/automatest-anime-short/README.md` | path | `skills/ambient-background-package` | TODO-link: pending component ambient-background-package lands from branch none yet |
| `templates/automatest-anime-short/README.md` | path | `skills/pixel-sprite-motion-rule` | TODO-link: pending component pixel-sprite-motion-rule lands from branch ChaosEngine/sprite-motion |
| `templates/automatest-anime-short/README.md` | path | `skills/text-alignment-gate` | TODO-link: pending component text-alignment-gate lands from branch ChaosEngine/text-align |
| `templates/automatest-anime-short/README.md` | path | `brands/automatest/kit/brand-kit.json` | TODO-link: lands in phase 2 or with a pending branch (named next to it in the file) |
| `templates/automatest-anime-short/README.md` | path | `skills/gpu-watch` | TODO-link: pending component gpu-watch lands from branch ChaosEngine/gpu-watch |
| `templates/automatest-anime-short/RUN_CHECKLIST.md` | path | `skills/english-dub-chain` | TODO-link: pending component english-dub-chain lands from branch ChaosEngine/english-dub-chain |
| `templates/automatest-anime-short/RUN_CHECKLIST.md` | path | `skills/anime-character-package` | TODO-link: pending component anime-character-package lands from branch ChaosEngine/anime-pkg-spec |
| `templates/automatest-anime-short/RUN_CHECKLIST.md` | path | `skills/ambient-background-package` | TODO-link: pending component ambient-background-package lands from branch none yet |
| `templates/automatest-anime-short/RUN_CHECKLIST.md` | path | `skills/pixel-sprite-motion-rule` | TODO-link: pending component pixel-sprite-motion-rule lands from branch ChaosEngine/sprite-motion |
| `templates/automatest-anime-short/RUN_CHECKLIST.md` | path | `skills/text-alignment-gate` | TODO-link: pending component text-alignment-gate lands from branch ChaosEngine/text-align |
| `templates/automatest-anime-short/RUN_CHECKLIST.md` | path | `scripts/render_short.sh` | script of the skill named on the same line, written without its skill prefix |
| `templates/automatest-anime-short/plan.example.yaml` | path | `brands/retro/kit/` | TODO-link: lands in phase 2 or with a pending branch (named next to it in the file) |
| `templates/automatest-anime-short/plan.example.yaml` | path | `references/house/text-alignment-symmetry.md` | TODO-link: lands in phase 2 or with a pending branch (named next to it in the file) |
| `templates/automatest-anime-short/plan.example.yaml` | path | `skills/video-qa-gate/scripts/text_alignment.py` | TODO-link: lands in phase 2 or with a pending branch (named next to it in the file) |
| `templates/automatest-anime-short/plan.example.yaml` | path | `scripts/brand_isolation_check.py` | script of the skill named on the same line, written without its skill prefix |
| `templates/automatest-anime-short/plan.example.yaml` | path | `scripts/voice_chain.sh` | script of the skill named on the same line, written without its skill prefix |
| `templates/automatest-anime-short/plan.example.yaml` | path | `scripts/dfn_denoise.py` | script of the skill named on the same line, written without its skill prefix |
| `templates/automatest-anime-short/plan.example.yaml` | path | `scripts/build_edit.py` | script of the skill named on the same line, written without its skill prefix |
| `templates/automatest-anime-short/plan.example.yaml` | path | `scripts/lookaway_detect.py` | script of the skill named on the same line, written without its skill prefix |
| `templates/automatest-anime-short/plan.example.yaml` | path | `skills/gpu-watch` | TODO-link: pending component gpu-watch lands from branch ChaosEngine/gpu-watch |
| `templates/automatest-anime-short/plan.example.yaml` | path | `scripts/cut_broll.sh` | script of the skill named on the same line, written without its skill prefix |
| `templates/automatest-anime-short/plan.example.yaml` | path | `skills/video-qa-gate/scripts/text_alignment.py` | TODO-link: lands in phase 2 or with a pending branch (named next to it in the file) |
| `templates/automatest-anime-short/plan.example.yaml` | path | `scripts/synth_chiptune.py` | script of the skill named on the same line, written without its skill prefix |
| `templates/automatest-anime-short/plan.example.yaml` | path | `scripts/synth_sfx.py` | script of the skill named on the same line, written without its skill prefix |
| `templates/automatest-anime-short/plan.example.yaml` | path | `scripts/bgm_vocal_pocket.sh` | script of the skill named on the same line, written without its skill prefix |
| `templates/automatest-anime-short/plan.example.yaml` | path | `scripts/key_stinger.sh` | script of the skill named on the same line, written without its skill prefix |
| `templates/automatest-anime-short/plan.example.yaml` | path | `scripts/render_short.sh` | script of the skill named on the same line, written without its skill prefix |
| `templates/automatest-anime-short/plan.example.yaml` | path | `scripts/publish_metadata_check.py` | script of the skill named on the same line, written without its skill prefix |
<!-- SKILLMAP:DEAD:END -->

## 7. Box-level skills (`<box>/agent-data/workflows`)

The video pipeline also depends on skills that live on the box, outside this repo. Seventeen are SKILL.md-only mirrors of repo skills whose SKILL.md text has drifted from the repo copy; the other eighteen are box-only.

<!-- SKILLMAP:BOX:START -->
| Box-level skill | Relation to this repo | Target home |
| --- | --- | --- |
| `ai-generated-asset-provenance` | SKILL.md-only mirror of the repo skill; SKILL.md has drifted, scripts and references exist only in the repo | skills/governance/ai-generated-asset-provenance |
| `anime-portrait-talking-rig` | SKILL.md-only mirror of the repo skill; SKILL.md has drifted, scripts and references exist only in the repo | skills/animation/anime-portrait-talking-rig |
| `arabic-rtl-copy-and-render-qa` | Box-only; video-relevant: Arabic and RTL copy and render QA (the captions skill and cards rely on its rules) | Proposed: bring into the repo as skills/captions/arabic-rtl-copy-and-render-qa, or keep box-level and link it as external |
| `automatest-voice` | Box-only; Automatest brand voice for written copy (emails, page replies), not video | Stay box-level; link from brands/automatest/kit as the written-voice reference |
| `avatar-likeness-voice-acceptance` | SKILL.md-only mirror of the repo skill; SKILL.md has drifted, scripts and references exist only in the repo | skills/avatars/avatar-likeness-voice-acceptance |
| `bots-brain-contribution` | Retired 2026-12-21 (`bots-brain` archived); shared harness lessons route to `AutomatestHQ/chaos-engine` | Retired-level (governance); listed in the entry as external |
| `brand-video-pipeline` | SKILL.md-only mirror of the repo skill; SKILL.md has drifted, scripts and references exist only in the repo | skills/pipeline/brand-video-pipeline |
| `broll-fair-use-sourcing` | SKILL.md-only mirror of the repo skill; SKILL.md has drifted, scripts and references exist only in the repo | skills/pipeline/broll-fair-use-sourcing |
| `chaosengine-bot-entry` | Box-only governance: harness entry and delete guard | Stay box-level (governance); the entry points to it first |
| `cms-website-live-acceptance` | Box-only; website work, not video | Out of scope for the video tree |
| `delegate-via-grok-cli` | Box-only governance: delegation through Grok CLI | Stay box-level (governance) |
| `expressive-voice-recording-script` | SKILL.md-only mirror of the repo skill; SKILL.md has drifted, scripts and references exist only in the repo | skills/voice/expressive-voice-recording-script |
| `external-review-triage` | SKILL.md-only mirror of the repo skill; SKILL.md has drifted, scripts and references exist only in the repo | skills/qa/external-review-triage |
| `gpu-job-on-shared-workstation` | SKILL.md-only mirror of the repo skill; SKILL.md has drifted, scripts and references exist only in the repo | skills/hardware/gpu-job-on-shared-workstation |
| `inbox-reply-hygiene` | Box-only; inbox replies, not video | Out of scope for the video tree |
| `job-applications` | Box-only; job applications, not video | Out of scope for the video tree |
| `job-lead-triage-and-verification` | Box-only; job leads, not video | Out of scope for the video tree |
| `meaning-first-dub-localization` | SKILL.md-only mirror of the repo skill; SKILL.md has drifted, scripts and references exist only in the repo | skills/voice/meaning-first-dub-localization |
| `orchestrator-delivery-discipline` | Box-only governance: orchestration and proof of done | Stay box-level (governance) |
| `presenter-matting` | SKILL.md-only mirror of the repo skill; SKILL.md has drifted, scripts and references exist only in the repo | skills/presenter/presenter-matting |
| `privacy-safe-skill-authoring` | Box-only governance: keeps private data out of skills | Stay box-level; applies to every skill in this repo |
| `remotion-vertical-short` | SKILL.md-only mirror of the repo skill; SKILL.md has drifted, scripts and references exist only in the repo | skills/pipeline/remotion-vertical-short |
| `repo-consolidation-with-history` | Box-only governance: repo merges with history | Stay box-level (governance) |
| `retro-bgm-sfx` | SKILL.md-only mirror of the repo skill; SKILL.md has drifted, scripts and references exist only in the repo | skills/audio/retro-bgm-sfx |
| `safe-delete-and-backup-verification` | Box-only governance: delete guard and backup checks | Stay box-level (governance) |
| `scoped-adversarial-signoff` | Box-only governance: scoped sign-off and fresh adversarial review | Stay box-level (governance); video-qa-gate cites the idea |
| `social-posting-readback-and-scheduling` | Box-only; posting readback and scheduler rules (publish side) | Stay box-level; link from skills/delivery/publish-metadata-preflight as an external prerequisite |
| `speech-clip-content-qa` | Box-only; QA of clips cut from recorded speech; referenced (dead) by cards/aspects/captions-ar-en.md | Proposed: bring into repo as skills/qa/speech-clip-content-qa, or keep box-level and mark the card link as external |
| `training-deck-design` | Box-only; slide decks for courses (Automatest), not video | Out of scope for the video tree; may be linked from brands/automatest/kit |
| `tts-voice-clone-ab-tuning` | SKILL.md-only mirror of the repo skill; SKILL.md has drifted, scripts and references exist only in the repo | skills/voice/tts-voice-clone-ab-tuning |
| `usage-and-context-economy` | Box-only governance: checkpoints and context economy | Stay box-level (governance) |
| `video-delivery-drive-and-publish` | SKILL.md-only mirror of the repo skill; SKILL.md has drifted, scripts and references exist only in the repo | skills/delivery/video-delivery-drive-and-publish |
| `video-qa-gate` | SKILL.md-only mirror of the repo skill; SKILL.md has drifted, scripts and references exist only in the repo | skills/qa/video-qa-gate |
| `voice-cleanup-loudness` | SKILL.md-only mirror of the repo skill; SKILL.md has drifted, scripts and references exist only in the repo | skills/audio/voice-cleanup-loudness |
| `word-captions-arabic-english` | SKILL.md-only mirror of the repo skill; SKILL.md has drifted, scripts and references exist only in the repo | skills/captions/word-captions-arabic-english |
<!-- SKILLMAP:BOX:END -->

## 8. Pending work on topic branches (not on this branch yet)

| Item | Branch | Intended paths (TODO-link until merged) |
| --- | --- | --- |
| Anime character and ambient background package (fframes, never text) | `ChaosEngine/anime-pkg-spec` (local; commits exist) | `skills/anime-character-package/` (SKILL.md, references/SPEC.md, FFRAMES-BUILD.md, schemas, scripts incl. `validate_anime_package.py`, templates, `fframes-template/`), `tests/test_anime_character_package.py`. The ambient background spec has no folder yet: `skills/ambient-background-package/` is TODO-link |
| Text alignment and symmetry gate | `ChaosEngine/text-align` (pushed) | `shared/scripts/text_layout.py`, `shared/scripts/broadcast_text.py`, `skills/video-qa-gate/scripts/text_alignment.py`, `references/house/text-alignment-symmetry.md` |
| English dub chain plus GPU session integration | `ChaosEngine/english-dub-chain` (local) | `shared/scripts/english_dub_chain/` (driver `run_english_dub_chain.sh`), `shared/scripts/workstation_gpu_job.sh`, `skills/tts-voice-clone-ab-tuning/references/english-dub-chain.md` |
| workstation GPU and thermal watcher and scheduler | `ChaosEngine/gpu-watch` (no commits yet) | `skills/gpu-watch/` TODO-link |
| Pixel sprite motion rule (pixel companion required in retro; optional presenter sprite elsewhere; no two-frame loops) | `ChaosEngine/sprite-motion` (no commits yet) | rule text in `skills/avatar-pixel-companion/SKILL.md` plus a gate script, path TODO-link |

## 9. Gaps the map must fill

- No single document says which skills a given Short needs from plan to delivery; the media cards do for 9 media types but skip stage skills such as `video-qa-gate`'s scripts, `loudness-mastering` or `remotion-vertical-short` by link.
- No machine-readable skill list exists (`references/house/router.md` is prose with regex-checked rows).
- No link checker and no orphan test exist; the 12 dead references above were not caught.
- No rule keeps a generic skill from depending on a brand skill.

## QA declarations (dynamic QA checklist)
All 59 skills now carry a qa.yaml: 45 declare 81 QA items in total, 14 declare none with a reason (orchestrators, decision records, a recording-script writer). Schema: [QA_SCHEMA.md](QA_SCHEMA.md); builder: shared/scripts/build_qa_checklist.py; per-skill status is the qa field of each skills.manifest.json entry. The pending components (anime-character-package, ambient-background-package, english-dub-chain, text-alignment-gate, gpu-watch, pixel-sprite-motion-rule) have no folder here yet and register their qa.yaml when they merge.
