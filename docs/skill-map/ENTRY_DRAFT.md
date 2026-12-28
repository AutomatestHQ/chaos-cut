---
name: video-producer
license: Apache-2.0
description: Use when planning, producing, restoring, captioning, dubbing, mastering, animating or reviewing any video for the owner's channels and projects (retro Shorts, Automatest Shorts and courses, voice-generated anime-character Shorts, dubs, avatars). Single entry point: it routes to one media card or skill and carries the map of every skill.
---
# Video Producer (single entry point) - DRAFT for phase 2

> Status: draft in `docs/skill-map/ENTRY_DRAFT.md`. It replaces the body of the root `SKILL.md` in phase 2 (see [PROPOSAL.md](PROPOSAL.md)). Paths below are the TARGET paths after the phase-2 move; the current path of every skill is the `path` field in [skills.manifest.json](skills.manifest.json). Items marked TODO-link live on topic branches and are not merged yet.

One portable repo for all of the owner's video work. Quality comes from the repo plus the ChaosEngine harness, not from the agent: follow the card, the skill and the gates exactly, whichever agent or model you are (Grok Bot, Claude Code, Cursor, agy, Grok CLI, a human).

## 1. How to use this repo (read in this order, stop when you have what you need)
1. **Harness first.** Run the ChaosEngine entry (`python3 <payload>/tool.py entry --full`; skill `chaosengine-bot-entry` on the box). Never publish, upload or post without the owner's explicit yes naming channel and final text.
2. **Set the repo variable:** `export VP=$PWD`. Every house number lives in `shared/house-standards.json` (read it through `shared/scripts/house_standards.py`); no number is copied into prose except next to its house key.
3. **Pick the output in the decision router (section 2).** It gives ONE start: a template, a media card, or a skill. Load nothing else yet.
4. **Templates first for the two common jobs.** Fill `templates/automatest-anime-short/plan.example.yaml` or `templates/automatest-anime-short/plan.yaml`, then walk that template's RUN checklist; each step names the skill to open.
5. **Cards hold rules, skills hold tools.** The media card lists aspect cards in order (`cards/media-types/` -> `cards/aspects/`); the aspect card is the only home of a rule and its house keys; the skill it points to has scripts, templates and field lessons. Open a skill only when its stage runs.
6. **Find any skill** in the pipeline diagram (section 3), the tree (section 4) or the full table (section 6); the same data is in `docs/skill-map/skills.manifest.json` (name, category, stages, brands, depends_on, triggers).
7. **Gate before you show anything:** `skills/qa/video-qa-gate` (mechanical gate) and the QA checklist **built from the skills you used** (`python3 shared/scripts/build_qa_checklist.py --plan <plan.yaml>`; each skill declares its own items in its `qa.yaml`, schema in `docs/skill-map/QA_SCHEMA.md`). Never present a render as final: say "for your approval".

## 2. Decision router: task -> where to start
| If the task is | Start here | Then |
| --- | --- | --- |
| An retro (the retro gaming channel) vertical Short with pixel companion | `templates/automatest-anime-short/plan.example.yaml` and `cards/media-types/vertical-short.md` | `brands/retro/retro-shorts`, `skills/pipeline/brand-video-pipeline` |
| An retro long-form story (16:9) | `cards/media-types/long-form-explainer.md` | `brands/retro/retro-shorts` |
| An Automatest voice-generated Short with an anime character (podcast revival) | `templates/automatest-anime-short/` | `cards/media-types/avatar-anime-cartoon.md`, `brands/automatest/automatest-shorts`, TODO-link `skills/animation/anime-character-package` |
| An Automatest talking-presenter Short (9:16) | `cards/media-types/vertical-short.md` | `brands/automatest/automatest-shorts`, `skills/pipeline/shorts-producer` |
| An Automatest course or workshop (16:9) | `cards/media-types/long-form-explainer.md` | `brands/automatest/automatest-training` |
| English voice or English dub for Automatest | `skills/voice/tts-voice-clone-ab-tuning` (approved chain) | TODO-link `skills/voice/english-dub-chain`, `skills/voice/meaning-first-dub-localization` |
| Translate or dub speech into another language | `cards/media-types/dub-localization.md` | `skills/voice/meaning-first-dub-localization`, `skills/voice/tts-best-of-n-take-selection` |
| An anime or cartoon character that talks (never retro) | `cards/media-types/avatar-anime-cartoon.md` | TODO-link `skills/animation/anime-character-package`; preview only: `skills/animation/anime-portrait-talking-rig` |
| A living ambient background (birds, fire, smoke, sway) | TODO-link `skills/animation/ambient-background-package` | TODO-link `skills/animation/anime-character-package` (fframes route) |
| A pixel sprite of the presenter (required in retro, optional elsewhere) | `skills/animation/avatar-pixel-companion` | TODO-link sprite motion rule: real movement or clean pop in and out, never a two-frame loop |
| A photoreal digital twin (owner's explicit choice only) | `cards/media-types/avatar-digital-twin.md` | `skills/avatars/avatar-realistic-digital-twin`, `skills/avatars/avatar-likeness-voice-acceptance` |
| Any other short or long video with no brand | `cards/media-types/unbranded.md` | `skills/pipeline/shorts-producer` |
| Burned-in captions, Arabic and English | `cards/aspects/captions-ar-en.md` | `skills/captions/word-captions-arabic-english`; text alignment: TODO-link `skills/qa/video-qa-gate/scripts/text_alignment.py` |
| Clean a noisy voice | `cards/aspects/voice-cleanup.md` | `skills/audio/voice-cleanup-loudness` |
| Master or measure loudness | `cards/aspects/loudness-mastering.md` | `skills/audio/loudness-mastering` |
| Music or SFX under the voice | `skills/audio/bgm-vocal-pocket-mix` | `skills/audio/retro-bgm-sfx`, `skills/audio/retro-sfx-synth` |
| Restore, denoise, grade, matte or frame presenter footage | `skills/presenter/presenter-plate-cleanup` | `skills/presenter/presenter-matting`, `skills/presenter/presenter-framing-vertical` |
| B-roll from games or videos | `cards/aspects/broll-licensing.md` | `skills/pipeline/broll-fair-use-sourcing`, `skills/governance/asset-licences-log` |
| Build or render the Remotion composition | `skills/pipeline/remotion-vertical-short` | `skills/pipeline/short-cold-open`, `skills/pipeline/short-ending-freeze`, `skills/pipeline/end-card-stinger` |
| A GPU job on the GPU workstation (TTS, ASR, upscale, render) | `skills/hardware/workstation-gpu-session` | `skills/hardware/gpu-job-on-shared-workstation`, `skills/hardware/workstation-fan-control`, TODO-link `skills/hardware/gpu-watch` |
| Check a render before showing it | `skills/qa/video-qa-gate` | `cards/aspects/qa-gate.md` |
| Outside review notes on a render | `skills/qa/external-review-triage` | |
| Hand the finished video to the owner | `skills/delivery/video-delivery-drive-and-publish` | `skills/delivery/publish-metadata-preflight` (publishing needs the owner's yes) |
| Licence, credit or provenance of an AI asset | `skills/governance/ai-generated-asset-provenance` | `skills/governance/asset-licences-log` |
| New brand or brand kit | `skills/pipeline/brand-kit-manifest` | `brands/<brand>/kit/` |
| One aspect rule, one skill, or "what exists?" | [skills.manifest.json](skills.manifest.json) | section 6 table |

## 3. Pipeline flow (stages and the skills that run them)
```mermaid
flowchart LR
  PLAN["1 PLAN<br/>brand-video-pipeline<br/>brand-kit-manifest<br/>shorts-producer<br/>brand playbook"] --> SCRIPT["2 SCRIPT<br/>shorts-retention-editing<br/>meaning-first-dub-localization<br/>subtitle-asr-draft"]
  SCRIPT --> VOICE["3 VOICE<br/>tts-voice-clone-ab-tuning<br/>english-dub-chain (TODO-link)<br/>voice-cleanup-loudness"]
  VOICE --> AROLL["4 A-ROLL / CHARACTER<br/>aroll-edit-conform<br/>presenter-plate-cleanup<br/>presenter-matting<br/>anime-character-package (TODO-link)"]
  AROLL --> BROLL["5 B-ROLL<br/>broll-fair-use-sourcing<br/>asset-licences-log"]
  BROLL --> CAPT["6 CAPTIONS<br/>word-captions-arabic-english<br/>text alignment gate (TODO-link)"]
  CAPT --> COMPOSE["7 COMPOSE<br/>remotion-vertical-short<br/>short-cold-open<br/>end-card-stinger<br/>avatar-pixel-companion<br/>bgm-vocal-pocket-mix<br/>retro-bgm-sfx / retro-sfx-synth"]
  COMPOSE --> RENDER["8 RENDER<br/>render_short.sh<br/>loudness-mastering<br/>fframes anime layer (TODO-link)"]
  RENDER --> QA["9 QA GATE<br/>video-qa-gate<br/>external-review-triage"]
  QA -- fail --> COMPOSE
  QA -- pass --> DELIVER["10 DELIVER<br/>video-delivery-drive-and-publish<br/>publish-metadata-preflight"]
  DELIVER --> YES{{"owner's explicit yes?"}}
  YES -- yes --> PUB["publish (owner-approved only)"]
  YES -- no --> HOLD["hold: nothing is published"]
  HW["HARDWARE: workstation-gpu-session, workstation-fan-control, gpu-job-on-shared-workstation, gpu-watch (TODO-link)"] -.-> VOICE
  HW -.-> AROLL
  HW -.-> RENDER
  GOV["GOVERNANCE: ai-generated-asset-provenance, asset-licences-log, ChaosEngine delete guard"] -.-> QA
```

## 4. Skill tree (categories and members)
<!-- SKILLMAP:MERMAID_TREE:START -->
```mermaid
graph LR
  ENTRY["SKILL.md<br/>entry + router"]
  subgraph pipeline_g["pipeline"]
    aroll_edit_conform["aroll-edit-conform"]
    brand_kit_manifest["brand-kit-manifest"]
    brand_video_pipeline["brand-video-pipeline"]
    broll_fair_use_sourcing["broll-fair-use-sourcing"]
    end_card_stinger["end-card-stinger"]
    motion_graphics_beats["motion-graphics-beats"]
    remotion_vertical_short["remotion-vertical-short"]
    short_cold_open["short-cold-open"]
    short_ending_freeze["short-ending-freeze"]
    shorts_producer["shorts-producer"]
    shorts_retention_editing["shorts-retention-editing"]
    video_producer["video-producer"]
  end
  ENTRY --> pipeline_g
  subgraph audio_g["audio"]
    bgm_vocal_pocket_mix["bgm-vocal-pocket-mix"]
    loudness_mastering["loudness-mastering"]
    retro_bgm_sfx["retro-bgm-sfx"]
    retro_sfx_synth["retro-sfx-synth"]
    voice_cleanup_loudness["voice-cleanup-loudness"]
  end
  ENTRY --> audio_g
  subgraph voice_g["voice"]
    expressive_voice_recording_script["expressive-voice-recording-script"]
    meaning_first_dub_localization["meaning-first-dub-localization"]
    tts_best_of_n_take_selection["tts-best-of-n-take-selection"]
    tts_blind_ab_test["tts-blind-ab-test"]
    tts_english-clone_english_recipe["tts-english-clone-english-recipe"]
    tts_voice_clone_ab_tuning["tts-voice-clone-ab-tuning"]
    voice_clone_lora_training["voice-clone-lora-training"]
    english_dub_chain["english-dub-chain (pending)"]:::pending
  end
  ENTRY --> voice_g
  subgraph captions_g["captions"]
    subtitle_asr_draft["subtitle-asr-draft"]
    word_captions_arabic_english["word-captions-arabic-english"]
  end
  ENTRY --> captions_g
  subgraph presenter_g["presenter"]
    ai_video_restore_relight["ai-video-restore-relight"]
    capture_brief_presenter["capture-brief-presenter"]
    colour_grade_node_chain["colour-grade-node-chain"]
    matte_temporal_smoothing["matte-temporal-smoothing"]
    presenter_framing_vertical["presenter-framing-vertical"]
    presenter_matting["presenter-matting"]
    presenter_plate_cleanup["presenter-plate-cleanup"]
    temporal_denoise["temporal-denoise"]
  end
  ENTRY --> presenter_g
  subgraph animation_g["animation"]
    anime_art_upscale_x4["anime-art-upscale-x4"]
    anime_drawn_mouth_set["anime-drawn-mouth-set"]
    anime_motion_expression_timeline["anime-motion-expression-timeline"]
    anime_portrait_layer_split["anime-portrait-layer-split"]
    anime_portrait_talking_rig["anime-portrait-talking-rig"]
    anime_viseme_timing["anime-viseme-timing"]
    avatar_hyperframes_character_eval["avatar-hyperframes-character-eval"]
    avatar_pixel_companion["avatar-pixel-companion"]
    anime_character_package["anime-character-package (pending)"]:::pending
    ambient_background_package["ambient-background-package (pending)"]:::pending
    pixel_sprite_motion_rule["pixel-sprite-motion-rule (pending)"]:::pending
  end
  ENTRY --> animation_g
  subgraph avatars_g["avatars"]
    avatar_likeness_voice_acceptance["avatar-likeness-voice-acceptance"]
    avatar_realistic_digital_twin["avatar-realistic-digital-twin"]
    avatar_realistic_heygen_free_tier["avatar-realistic-heygen-free-tier"]
    avatar_realistic_musetalk_rejected["avatar-realistic-musetalk-rejected"]
    avatar_realistic_synthetic_still["avatar-realistic-synthetic-still"]
  end
  ENTRY --> avatars_g
  subgraph qa_g["qa"]
    external_review_triage["external-review-triage"]
    video_qa_gate["video-qa-gate"]
    text_alignment_gate["text-alignment-gate (pending)"]:::pending
  end
  ENTRY --> qa_g
  subgraph hardware_g["hardware"]
    gpu_job_on_shared_workstation["gpu-job-on-shared-workstation"]
    workstation_fan_control["workstation-fan-control"]
    workstation_gpu_session["workstation-gpu-session"]
    gpu_watch["gpu-watch (pending)"]:::pending
  end
  ENTRY --> hardware_g
  subgraph brands_g["brands"]
    automatest_shorts["automatest-shorts"]
    automatest_training["automatest-training"]
    retro_shorts["retro-shorts"]
  end
  ENTRY --> brands_g
  subgraph delivery_g["delivery"]
    publish_metadata_preflight["publish-metadata-preflight"]
    video_delivery_drive_and_publish["video-delivery-drive-and-publish"]
  end
  ENTRY --> delivery_g
  subgraph governance_g["governance"]
    ai_generated_asset_provenance["ai-generated-asset-provenance"]
    asset_licences_log["asset-licences-log"]
  end
  ENTRY --> governance_g
  classDef pending stroke-dasharray: 4 3,fill:#fff7e0
```
<!-- SKILLMAP:MERMAID_TREE:END -->

## 5. Non-negotiables (details live in the aspect cards)
- Loudness: master with `skills/audio/loudness-mastering/scripts/master_linear.sh`, gate with `skills/qa/video-qa-gate/scripts/qa_gate.sh`. Never ship a single-pass `loudnorm` master.
- Never publish, upload or post without the owner's explicit yes. Deliveries the owner asks for go to Drive.
- Arabic renders with connected glyphs; LTR terms are isolated inline. Safe zones come from the house file. Text alignment and symmetry are a hard rule (`references/house/text-alignment-symmetry.md`, TODO-link until merged).
- Fair-use B-roll only (length: `cards/aspects/broll-licensing.md`); music and SFX royalty-free or self-synthesised.
- Anime and cartoon characters: no neural lip-sync, drawn mouth shapes at 60 fps, never in retro videos; fframes renders characters and backgrounds, never text.
- Pixel sprite: pixel companion is required in every retro video; for Automatest and other projects a pixel sprite of that video's presenter is optional. Motion is real movement or a clean pop in, hold and pop out; a two-frame loop is banned.
- GPU work on the GPU workstation goes through the session and fan skills; llama-coder stays off.
- Shared invariants: `references/house/standard-way-of-working.md`. Owners: Shorts Director (retro), Course Producer (Automatest, anime rig, voice clone, dub), Orchestrator (dub, voice and avatar lessons; merges).

## 6. All skills by category (generated from the manifest; do not edit by hand)
<!-- SKILLMAP:TABLE:START -->
### pipeline: Orchestration and the edit/compose/render stages of a Short

| Skill | One-line purpose | Use when | Brands | Target path |
| --- | --- | --- | --- | --- |
| `aroll-edit-conform` | Conform a presenter take to an edit list into vertical A-roll plus voice track | cut list; speed-ups; conform A-roll | generic | `skills/pipeline/aroll-edit-conform` |
| `brand-kit-manifest` | Create or check the brand kit manifest before any stage reads it | brand kit; style pack; colours, fonts, assets, rights | generic | `skills/pipeline/brand-kit-manifest` |
| `brand-video-pipeline` | Stage order and gates for a branded vertical Short, naming the skill for each stage | plan a whole Short; which stage next; gates | generic | `skills/pipeline/brand-video-pipeline` |
| `broll-fair-use-sourcing` | Source short, muted, transformative fair-use B-roll and check it for HUD and logos | B-roll; gameplay clip; fair use; trailer | generic | `skills/pipeline/broll-fair-use-sourcing` |
| `end-card-stinger` | End card or outro plate placed after voice and video end | end card; outro; stinger; credit line | generic | `skills/pipeline/end-card-stinger` |
| `motion-graphics-beats` (stub, rules in a card) | Motion beats for Remotion: punch-in, kinetic word, pixel dissolve, shake | motion graphics; punch-in; kinetic word; dissolve | generic | `skills/pipeline/motion-graphics-beats` |
| `remotion-vertical-short` | Build and render a 1080x1920 Remotion Short from A-roll, B-roll, captions, audio | Remotion; compose; render a Short; templates | generic | `skills/pipeline/remotion-vertical-short` |
| `short-cold-open` | Animated title or episode card before the presenter speaks | cold open; title card; frame 0 | generic | `skills/pipeline/short-cold-open` |
| `short-ending-freeze` | Freeze or fade on the last clean frame before the presenter looks away | ending; look-down; freeze frame | generic | `skills/pipeline/short-ending-freeze` |
| `shorts-producer` | Shared 9:16 Short engine: timeline phases, retention arc, QC list | any vertical Short or TikTok; beat plan; retention arc | generic | `skills/pipeline/shorts-producer` |
| `shorts-retention-editing` (stub, rules in a card) | Retention editing rules for a Short (stub; rules live in the retention card) | first cut; change cadence; loop; YouTube rules | generic | `skills/pipeline/shorts-retention-editing` |
| `video-producer` | Legacy 3-mode router and workstation engine notes; superseded by the root entry and the media cards | old name video-producer; 3-mode router; digital twin plan; restoration engine notes | generic | `skills/pipeline/video-producer` |

### audio: Voice cleanup, music, SFX, mix and loudness mastering

| Skill | One-line purpose | Use when | Brands | Target path |
| --- | --- | --- | --- | --- |
| `bgm-vocal-pocket-mix` | Mix music under the voice with a vocal-pocket EQ, ducks and fades | music under voice; ducking; bed level | generic | `skills/audio/bgm-vocal-pocket-mix` |
| `loudness-mastering` | Master to house loudness and true peak; measure loudness per section | master audio; LUFS; true peak; limiter | generic | `skills/audio/loudness-mastering` |
| `retro-bgm-sfx` | Self-synthesise an original chiptune background loop | chiptune loop; royalty-free music; BGM | generic | `skills/audio/retro-bgm-sfx` |
| `retro-sfx-synth` | Self-synthesise a small original 8-bit SFX kit | 8-bit SFX; blip; whoosh; stinger | generic | `skills/audio/retro-sfx-synth` |
| `voice-cleanup-loudness` | Clean a recorded presenter voice (room noise, music bleed) and level it | noisy voice; clean voice; DeepFilterNet | generic | `skills/audio/voice-cleanup-loudness` |

### voice: Voice generation: TTS cloning, best-of-N, dubbing, recording scripts

| Skill | One-line purpose | Use when | Brands | Target path |
| --- | --- | --- | --- | --- |
| `expressive-voice-recording-script` | Write an expressive recording script for a flat clone or more training data | flat voice; recording script; more training data | generic | `skills/voice/expressive-voice-recording-script` |
| `meaning-first-dub-localization` | Meaning-first dub text, sentence timing, no speed-up of speech | dub; translate speech; localisation | generic | `skills/voice/meaning-first-dub-localization` |
| `tts-best-of-n-take-selection` | Render N seeds per line and pick the best by hard filters and metrics | best take; seeds; WER; ECAPA | generic | `skills/voice/tts-best-of-n-take-selection` |
| `tts-blind-ab-test` | Blind A/B of two variants for the owner with a hidden key | A/B test; blind test; owner ear | generic | `skills/voice/tts-blind-ab-test` |
| `tts-english-clone-english-recipe` | English narration in the owner's cloned voice with the English-clone TTS; benchmark anchor | English-clone; English narration recipe | generic | `skills/voice/tts-english-clone-english-recipe` |
| `tts-voice-clone-ab-tuning` | Clone or improve a real person's voice with local TTS, blind A/B per variable; holds the approved English chain notes | clone voice; Chatterbox; LoRA; English voice | generic | `skills/voice/tts-voice-clone-ab-tuning` |
| `voice-clone-lora-training` | Fine-tune a local TTS into a single-speaker LoRA on a 6 GB GPU | LoRA voice training; Qwen3-TTS | generic | `skills/voice/voice-clone-lora-training` |
| `english-dub-chain` (PENDING, branch `ChaosEngine/english-dub-chain`) | Approved English voice chain: Chatterbox Nano clone, room tone, DFN3, loudness, on the GPU workstation GPU | English voice; English dub; Automatest voice | automatest | TODO-link: shared/scripts/english_dub_chain/ and skills/tts-voice-clone-ab-tuning/references/english-dub-chain.md |

### captions: Word-synced captions, ASR drafts, text layout

| Skill | One-line purpose | Use when | Brands | Target path |
| --- | --- | --- | --- | --- |
| `subtitle-asr-draft` | ASR draft of Egyptian Arabic with English terms for subtitles or a dub source | transcribe; ASR; draft subtitles | generic | `skills/captions/subtitle-asr-draft` |
| `word-captions-arabic-english` | Word-synced burned-in Arabic/English captions with inline LTR terms | captions; subtitles burned in; word timing; RTL | generic | `skills/captions/word-captions-arabic-english` |

### presenter: Presenter footage: capture, denoise, grade, matte, frame

| Skill | One-line purpose | Use when | Brands | Target path |
| --- | --- | --- | --- | --- |
| `ai-video-restore-relight` (redirect stub) | Redirect stub for the old name; use presenter-plate-cleanup | old link ai-video-restore-relight | generic | `skills/presenter/ai-video-restore-relight` |
| `capture-brief-presenter` (stub, rules in a card) | Lighting and phone-settings brief for the presenter before a shoot (stub; card holds rules) | before shoot; lighting; phone settings | generic | `skills/presenter/capture-brief-presenter` |
| `colour-grade-node-chain` (stub, rules in a card) | Node-order grade for a presenter plate (stub; card holds rules) | grade; skin line; vectorscope | generic | `skills/presenter/colour-grade-node-chain` |
| `matte-temporal-smoothing` | Stop matte edge shimmer: motion-gated EMA, feather, light wrap | shimmer; crawling edges; alpha smoothing | generic | `skills/presenter/matte-temporal-smoothing` |
| `presenter-framing-vertical` | Face-exclusion zone, callout dock, headroom, top-anchored crops and splits | framing; headroom; face zone; callout dock | generic | `skills/presenter/presenter-framing-vertical` |
| `presenter-matting` | Cut the presenter out of a messy room and place on a brand background | matte; cutout; studio look; background replace | generic | `skills/presenter/presenter-matting` |
| `presenter-plate-cleanup` | Clean up a presenter plate (conform, denoise, correct, grade, matte, composite); licence matrix | clean plate; restore footage; licence matrix | generic | `skills/presenter/presenter-plate-cleanup` |
| `temporal-denoise` (stub, rules in a card) | Conform to CFR once, then temporal denoise (stub; card holds rules) | noisy footage; boiling skin | generic | `skills/presenter/temporal-denoise` |

### animation: Anime characters, ambient backgrounds, pixel sprites

| Skill | One-line purpose | Use when | Brands | Target path |
| --- | --- | --- | --- | --- |
| `anime-art-upscale-x4` | Sharpen an anime portrait once with Real-ESRGAN anime x4 | upscale anime art | generic | `skills/animation/anime-art-upscale-x4` |
| `anime-drawn-mouth-set` | Draw the mouth shape set A-H, X matching the line art | mouth shapes; drawn mouth | generic | `skills/animation/anime-drawn-mouth-set` |
| `anime-motion-expression-timeline` | Head motion, blinks, glances and expressions at 60 fps with a cue check | blinks; nods; expression cues; 60 fps | generic | `skills/animation/anime-motion-expression-timeline` |
| `anime-portrait-layer-split` | Split a portrait into rig layers | layer split; rig layers; clean plate | generic | `skills/animation/anime-portrait-layer-split` |
| `anime-portrait-talking-rig` | Single-still anime talking rig (preview route only under the no-warp rule) | anime preview; animatic; Rhubarb; talking portrait | generic | `skills/animation/anime-portrait-talking-rig` |
| `anime-viseme-timing` | Time drawn mouth shapes to a voice with Rhubarb and word gating | visemes; mouth timing; Rhubarb | generic | `skills/animation/anime-viseme-timing` |
| `avatar-hyperframes-character-eval` | Evaluation record: 2D character explainer rendered from HTML (HyperFrames) | HyperFrames; HTML character explainer | generic | `skills/animation/avatar-hyperframes-character-eval` |
| `avatar-pixel-companion` | Pixel sprite of the presenter (pixel companion, pixel companion) beside the speaker | pixel sprite; mascot; pixel companion; pixel companion | retro, automatest | `skills/animation/avatar-pixel-companion` |
| `anime-character-package` (PENDING, branch `ChaosEngine/anime-pkg-spec`) | Layered anime character resource package: spec, validator, timeline, fframes render (never retro) | anime character; Persona style; layered package; fframes | automatest | TODO-link: skills/anime-character-package/SKILL.md |
| `ambient-background-package` (PENDING, branch `none yet`) | Living ambient backgrounds (birds, fire flicker, smoke, sway) rendered with fframes | living background; ambient; WW2 still alive | automatest | TODO-link: skills/ambient-background-package/SKILL.md (may instead land as a section of anime-character-package) |
| `pixel-sprite-motion-rule` (PENDING, branch `ChaosEngine/sprite-motion`) | Sprite motion rule: smooth real movement or clean pop in/hold/pop out, never a two-frame loop; pixel companion required in retro, optional elsewhere | sprite motion; pixel companion; two-frame loop | retro, automatest | TODO-link: skills/avatar-pixel-companion/SKILL.md (rule) plus a check script, path TBD by that branch |

### avatars: Realistic twin family and avatar acceptance

| Skill | One-line purpose | Use when | Brands | Target path |
| --- | --- | --- | --- | --- |
| `avatar-likeness-voice-acceptance` | Blind likeness and voice acceptance of a twin, avatar or cloned voice | accept avatar; accept voice; likeness | generic | `skills/avatars/avatar-likeness-voice-acceptance` |
| `avatar-realistic-digital-twin` | Photoreal twin on real footage, owner's explicit choice only | digital twin; Ditto; LivePortrait | generic | `skills/avatars/avatar-realistic-digital-twin` |
| `avatar-realistic-heygen-free-tier` | Hosted HeyGen twin or dub: limits, consent, licence checks | HeyGen; hosted avatar | generic | `skills/avatars/avatar-realistic-heygen-free-tier` |
| `avatar-realistic-musetalk-rejected` | Record of rejected mouth-repaint lip-sync tools (do not use) | MuseTalk (rejected route); Wav2Lip; SadTalker proposed | generic | `skills/avatars/avatar-realistic-musetalk-rejected` |
| `avatar-realistic-synthetic-still` | Photoreal still of a fictional presenter from local models | synthetic presenter still; Z-Image | generic | `skills/avatars/avatar-realistic-synthetic-still` |

### qa: Mechanical gates, review triage

| Skill | One-line purpose | Use when | Brands | Target path |
| --- | --- | --- | --- | --- |
| `external-review-triage` | Decide what is true in outside review feedback before changing anything | reviewer notes; fix pack; feedback | generic | `skills/qa/external-review-triage` |
| `video-qa-gate` | QA pack and mechanical gate before showing or delivering any render | before showing a render; QA; gate; contact sheet | generic | `skills/qa/video-qa-gate` |
| `text-alignment-gate` (PENDING, branch `ChaosEngine/text-align`) | Alignment and symmetry gate for captions and text cards, plus shared layout module | caption alignment; text card; symmetry; baseline | generic | TODO-link: shared/scripts/text_layout.py; skills/video-qa-gate/scripts/text_alignment.py; references/house/text-alignment-symmetry.md |

### hardware: workstation GPU, thermal and fan management

| Skill | One-line purpose | Use when | Brands | Target path |
| --- | --- | --- | --- | --- |
| `gpu-job-on-shared-workstation` | VRAM gate, one model at a time, thermal watch, rollback for jobs on a shared GPU | VRAM guard; shared workstation; ROLLBACK | generic | `skills/hardware/gpu-job-on-shared-workstation` |
| `workstation-fan-control` (stub, rules in a card) | Render fan curve and Balanced-profile handling on the GPU workstation (stub; card holds rules) | fans; thermals; heavy render | generic | `skills/hardware/workstation-fan-control` |
| `workstation-gpu-session` | One GPU job on the GPU workstation next to llama-coder: gate, run, restore, log | GPU job on workstation; TTS; ASR; upscale | generic | `skills/hardware/workstation-gpu-session` |
| `gpu-watch` (PENDING, branch `ChaosEngine/gpu-watch`) | GPU and thermal watcher and scheduler on the GPU workstation: GPU first, CPU as a parallel lane, fans and power mode | schedule GPU jobs; thermal watch; CPU lane | generic | TODO-link: skills/gpu-watch/SKILL.md |

### brands: Brand playbooks and brand kits (retro, Automatest)

| Skill | One-line purpose | Use when | Brands | Target path |
| --- | --- | --- | --- | --- |
| `automatest-shorts` | Automatest Zen-Automation Short brand playbook | Automatest Short; pixel companion | automatest | `brands/automatest/automatest-shorts` |
| `automatest-training` | Automatest 16:9 course and workshop playbook, English dub edition | Automatest course; Udemy lecture; training video | automatest | `brands/automatest/automatest-training` |
| `retro-shorts` | retro (the retro gaming channel) brand playbook, episode lessons and owner gates | retro Short; pixel companion; the retro gaming channel | retro | `brands/retro/retro-shorts` |

### delivery: Drive hand-off and publish metadata preflight

| Skill | One-line purpose | Use when | Brands | Target path |
| --- | --- | --- | --- | --- |
| `publish-metadata-preflight` | Draft and lint publish metadata and pass the preflight before asking for a yes | title; description; pinned comment; publish | generic | `skills/delivery/publish-metadata-preflight` |
| `video-delivery-drive-and-publish` | Hand a finished video to the owner through a Drive folder and link | deliver; Drive link; hand off | generic | `skills/delivery/video-delivery-drive-and-publish` |

### governance: Provenance, licences, and the box-level governance skills

| Skill | One-line purpose | Use when | Brands | Target path |
| --- | --- | --- | --- | --- |
| `ai-generated-asset-provenance` | Provenance, terms and credit for AI-generated assets | AI-generated asset; C2PA; commercial use | generic | `skills/governance/ai-generated-asset-provenance` |
| `asset-licences-log` | Record licence, source and span of every clip, font, track and tool | licence log; sources; credits | generic | `skills/governance/asset-licences-log` |
<!-- SKILLMAP:TABLE:END -->

## 7. External skills (box level, not in this repo)
Linked, never copied: `chaosengine-bot-entry` (harness entry and delete guard), `safe-delete-and-backup-verification`, `scoped-adversarial-signoff`, `orchestrator-delivery-discipline`, `usage-and-context-economy`, `privacy-safe-skill-authoring`, `self-improve` (`AutomatestHQ/chaos-engine`), `arabic-rtl-copy-and-render-qa` (Arabic and RTL copy QA), `speech-clip-content-qa` (clips cut from recorded speech), `social-posting-readback-and-scheduling` (publish side), `automatest-voice` (Automatest written voice, not video). Where they live: `<box>/agent-data/workflows/<name>/SKILL.md`.
