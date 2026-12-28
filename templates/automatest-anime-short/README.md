# Template: Automatest voice-generated anime Short (vertical)

For reviving the Automatest podcast as 9:16 Shorts: a short podcast segment, re-voiced in the owner's cloned English voice (or an Arabic option the owner records), spoken by one or more **anime characters** in front of a **living ambient background** (birds, flickering fire, smoke; never a still photo). Captions and text cards are Remotion text, never part of the character renderer.

Nothing in this folder renders or publishes anything. Nothing is published, uploaded or posted without the owner's explicit yes naming the channel and the final text. retro assets, pixel companion and the retro brand kit are never used here (brand isolation).

## Files
| File | Use |
| --- | --- |
| `plan.yaml` | fill-in plan (every `FILL` must go). Copy this folder to the episode workspace; never edit the template in place |
| `plan.example.yaml` | a complete synthetic plan that passes the validator (shape reference) |
| `plan.schema.json` | JSON Schema of the plan (contract for other tools; numeric rules are enforced by the validator) |
| `BEAT_SHEET.md` | the timeline: cold open, hook, dialogue beats, payoff, end card, with the timing rules |
| `RUN_CHECKLIST.md` | step by step, each step names the skill to open |
| `QA_CHECKLIST.md` | how the QA checklist is **generated** from the skills in the plan (never hand-written) |
| `../check_plan.py` | validator: `python3 templates/check_plan.py <plan.yaml>` (exit 0 ok, 1 rule broken, 2 FILL left) |

## Quick start
1. Harness entry first (`chaosengine-bot-entry`), then `export VP=$PWD`.
2. `cp -r templates/automatest-anime-short <episode-workspace>/plan` and fill `plan.yaml` (timings from [BEAT_SHEET.md](BEAT_SHEET.md)).
3. `python3 templates/check_plan.py <episode-workspace>/plan/plan.yaml` until it says `plan: ok`.
4. Walk [RUN_CHECKLIST.md](RUN_CHECKLIST.md); build the checklist with `python3 shared/scripts/build_qa_checklist.py --plan <plan.yaml>` (see [QA_CHECKLIST.md](QA_CHECKLIST.md)) and pass it; say "for your approval", never "final".

## The pieces
- **Podcast source:** one segment (`episode.source_ref`, start and end in seconds). Choose publishable speech (no private remarks, no third-party audio we cannot use); the transcript is kept raw and normalised separately (box skill `speech-clip-content-qa`).
- **Voice:** route `english-dub-chain`: the owner's cloned English voice through Chatterbox Nano with the approved reference, room tone and DeepFilterNet 3; best-of-N takes, blind A/B decided by the owner's ear. Meaning-first localisation of the lines (`skills/meaning-first-dub-localization`); fit by rephrasing, never by speeding up. AI-audio disclosure and the Perth watermark stay on. Skills: `skills/tts-voice-clone-ab-tuning`, `skills/tts-best-of-n-take-selection`, `skills/tts-voice-clone-ab-tuning/SKILL.md`; TODO-link `skills/english-dub-chain` (branch `ChaosEngine/english-dub-chain`) promotes the reference and `shared/scripts/english_dub_chain`.
- **Anime characters:** layered character resource package (TODO-link `skills/anime-character-package`, branch `ChaosEngine/anime-pkg-spec`), art generated with AI image tools and **approved by the owner** before it is called final (`characters[].approved_by_owner`); provenance recorded (`skills/ai-generated-asset-provenance`). Rendered with **fframes** at 60 fps (house key anime.fps) with drawn mouth shapes swapped on viseme timing: **no neural lip-sync**. Skills: `skills/anime-portrait-layer-split`, `skills/anime-drawn-mouth-set`, `skills/anime-viseme-timing`, `skills/anime-motion-expression-timeline`, `skills/anime-portrait-talking-rig`, `skills/anime-art-upscale-x4`.
- **Living background:** looped ambient motion over the chosen still (TODO-link `skills/ambient-background-package`, no branch yet; it may land inside the character package). Rendered at 60 fps (house key anime.living_background_fps).
- **Presenter sprite (optional):** a pixel sprite of the video's presenter (the owner or a guest, never pixel companion) is an optional add-on: `sprite.use: true` and a mode of real movement or a clean pop in, hold, pop out. A two-frame loop is banned. Skill: `skills/avatar-pixel-companion`; TODO-link `skills/pixel-sprite-motion-rule` (branch `ChaosEngine/sprite-motion`).
- **Captions and cards:** Remotion (never fframes), word-synced, English or Arabic with inline LTR terms; alignment and symmetry are a hard rule (one baseline, even word slots, ink-centred block, equal padding, highlight never moves the line; same for every name card and chapter card). TODO-link `skills/text-alignment-gate` (branch `ChaosEngine/text-align`).
- **Brand kit:** Automatest kit, style pack `automatest-tech` (house key style_packs.automatest-tech.brand); today TODO-link `brands/automatest/kit/brand-kit.json` (the kit moves into the brand tree in phase 2). Check with `skills/brand-kit-manifest`.
- **B-roll:** required. Anime Shorts follow the full B-roll formula, with no exemption (owner decision, the owner, 2026-12-12). At least `shorts_formula.broll.min_clips_per_38s` clips per 38 s, every B-roll beat in the top/bottom split; the validator fails a plan below that density. Fair use applies as everywhere: every clip is 3 s or less (house key broll.max_clip_s), muted, transformative, with source and licence logged (`skills/broll-fair-use-sourcing`, `skills/asset-licences-log`).
- **GPU work on the GPU workstation:** every GPU step runs inside `skills/workstation-gpu-session` with the render fan preset (`skills/workstation-fan-control`) and the thermal limits of house key workstation.thermal.pause_c / workstation.thermal.abort_c; llama-coder stays **off** (stopped, never restarted after a job); TODO-link `skills/gpu-watch` (branch `ChaosEngine/gpu-watch`). Agy stays signed in with the owner's Google account.

## The standards this template enforces (all values read from `shared/house-standards.json`)
Format: width 1080 (house key delivery.short_width), height 1920 (house key delivery.short_height), 30 fps (house key delivery.short_fps), at most 60 s (house key delivery.short_max_s).

- Cold open at least 3 s (house key cold_open.min_s) with no voice; end card at least 1.8 s (house key qa_thresholds.end_card_min_s), after the last spoken frame, no captions.
- Loudness master -14 LUFS (house key loudness.integrated_lufs) with true peak at or below -1.5 dBTP (house key loudness.true_peak_max_dbtp); music 11 LU under the voice (house key bgm.under_voice_lu); SFX caps at most 5 hits per 10 s (house key sfx_mix.hits_per_10s_max) and 18 per minute (house key sfx_mix.hits_per_min_max).
- Safe zones top 180 px (house key safe_zones_1080x1920.top), bottom 420 px (house key safe_zones_1080x1920.bottom), right 144 px (house key safe_zones_1080x1920.right); captions at least 48 px (house key captions.min_px_1080), contrast at least 3 (house key captions.min_contrast_ratio).
- Anime: cue coverage at least 70 percent (house key anime.cue_coverage_pct_min); pause glances at least 0.35 s apart (house key anime.pause_glance_min_gap_s).
- Encode and lossy generations: house keys encode.final.crf and qa_thresholds.max_lossy_generations.

## Where the rules live
Cards: `cards/media-types/` (the Automatest media card) and `cards/aspects/`. Playbook and owner lessons: `skills/brand-overlay-loader/SKILL.md`. If a card and this file differ, the card and the house file win; fix this file.
