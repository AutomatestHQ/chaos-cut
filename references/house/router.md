# Full Task Router (Level 2 index)

Every skill, one row each, grouped by owner. The root `SKILL.md` routes to a playbook first; come here only to find a single stage skill.

## Aspect cards (Level 2: the only home of each aspect's rules and numbers)
| Aspect | Card |
| --- | --- |
| broll licensing | [`cards/aspects/broll-licensing.md`](../../cards/aspects/broll-licensing.md) |
| captions ar en | [`cards/aspects/captions-ar-en.md`](../../cards/aspects/captions-ar-en.md) |
| character animation | [`cards/aspects/character-animation.md`](../../cards/aspects/character-animation.md) |
| colour correction | [`cards/aspects/colour-correction.md`](../../cards/aspects/colour-correction.md) |
| colour grading | [`cards/aspects/colour-grading.md`](../../cards/aspects/colour-grading.md) |
| denoise | [`cards/aspects/denoise.md`](../../cards/aspects/denoise.md) |
| encoding delivery | [`cards/aspects/encoding-delivery.md`](../../cards/aspects/encoding-delivery.md) |
| explainer structure | [`cards/aspects/explainer-structure.md`](../../cards/aspects/explainer-structure.md) |
| framing safe zones | [`cards/aspects/framing-safe-zones.md`](../../cards/aspects/framing-safe-zones.md) |
| shared Shorts formula (B-roll density, split, mascot, style_pack) | [`cards/aspects/shorts-formula.md`](../../cards/aspects/shorts-formula.md) |
| lighting capture | [`cards/aspects/lighting-capture.md`](../../cards/aspects/lighting-capture.md) |
| loudness mastering | [`cards/aspects/loudness-mastering.md`](../../cards/aspects/loudness-mastering.md) |
| matting cutout | [`cards/aspects/matting-cutout.md`](../../cards/aspects/matting-cutout.md) |
| motion graphics beats | [`cards/aspects/motion-graphics-beats.md`](../../cards/aspects/motion-graphics-beats.md) |
| qa gate | [`cards/aspects/qa-gate.md`](../../cards/aspects/qa-gate.md) |
| retention editing | [`cards/aspects/retention-editing.md`](../../cards/aspects/retention-editing.md) |
| speech trim (pauses, fillers, retakes) | [`cards/aspects/speech-trim.md`](../../cards/aspects/speech-trim.md) |
| subtitles | [`cards/aspects/subtitles.md`](../../cards/aspects/subtitles.md) |
| thermal gpu session | [`cards/aspects/thermal-gpu-session.md`](../../cards/aspects/thermal-gpu-session.md) |
| upscaling resize | [`cards/aspects/upscaling-resize.md`](../../cards/aspects/upscaling-resize.md) |
| voice cleanup | [`cards/aspects/voice-cleanup.md`](../../cards/aspects/voice-cleanup.md) |

Media cards (Level 1): [`cards/media-types/`](../../cards/media-types/). Skills below are Level 3 (scripts, templates, lessons).

## Task Router (every skill in this repo)

Single entry point: find the task type, load the listed skill(s) by path. Each skill is standalone (own frontmatter, inputs, outputs, steps). Rows are grouped by contributor so parallel branches only append inside their own block; Orchestrator reconciles the blocks when merging. `tests/test_skill_router.py` fails if any `skills/*/SKILL.md` is missing from this table or has invalid frontmatter.

<!-- ROUTER:CORE:START (existing skills, current paths) -->
| Task type | Load | Owner |
| :--- | :--- | :--- |
| Any video task: pick the mode and engine | [`SKILL.md`](../../SKILL.md) (engine refs: [`references/engine/`](../../references/engine/)) | shared |
| Any 9:16 Short (base engine, retention arc, 17-point QC) | `skills/shorts-producer` | shared |
| retro gaming Short | `skills/shorts-producer` + `skills/brand-overlay-loader/SKILL.md` | Shorts Director |
| Automatest Zen Short | `skills/shorts-producer` + `skills/brand-overlay-loader/SKILL.md` | Course Producer |
| Automatest 16:9 training, workshop or Udemy lecture (`30 fps`; `1080p60` launch via `skills/brand-overlay-loader/SKILL.md`) | `skills/brand-overlay-loader/SKILL.md` | Course Producer |
| Automatest 16:9 launch / teaching video with motion graphics + the anime presenter (Motion Canvas headless) | `skills/brand-overlay-loader/SKILL.md` | Course Producer |
| Restore, denoise, grade and matte presenter footage (no relight stage) | `skills/presenter-plate-cleanup` | shared |
| Prepare a machine: download tools, weights and fonts, then check the setup | `skills/environment-preparation` | shared |
<!-- ROUTER:CORE:END -->

<!-- ROUTER:PRODUCER:START (avatar, voice clone, dub, workstation GPU, provenance; added 2026-12-11) -->
| Task type | Load | Owner |
| :--- | :--- | :--- |
| Choose an avatar family (realistic twin vs anime vs pixel) | `skills/avatar-realistic-digital-twin` / `skills/anime-portrait-talking-rig` / `skills/avatar-pixel-companion` (each opens with Use when / Don't use when) | shared |
| (a) Realistic digital twin on real footage or photo (owner's choice only) | `skills/avatar-realistic-digital-twin` | shared |
| (b) Anime avatar of the presenter, end to end (approved v4) | `skills/anime-portrait-talking-rig` | shared |
| (b) Sharpen the portrait once (Real-ESRGAN anime x4) | `skills/anime-art-upscale-x4` | shared |
| (b) Split the portrait into rig layers | `skills/anime-portrait-layer-split` | shared |
| (b) Time the mouth to the voice (Rhubarb + word gating) | `skills/anime-viseme-timing` | shared |
| (b) Draw the mouth shapes A-H, X | `skills/anime-drawn-mouth-set` | shared |
| (b) Head motion, blinks, expressions at 60 fps | `skills/anime-motion-expression-timeline` | shared |
| (c) Pixel companion sprite (pixel companion, pixel companion) | `skills/avatar-pixel-companion` | shared |
| Accept an avatar or cloned voice (blind likeness) | `skills/avatar-likeness-voice-acceptance` | shared |
| Voice clone method; default course English voice = Chatterbox Nano + DeepFilterNet3 cleanup, fallback V (`skills/tts-voice-clone-ab-tuning/references/chatterbox-nano-default-voice.md`) | `skills/tts-voice-clone-ab-tuning` | shared |
| Compose & two-pass linear master Automatest Cybernetic Zen BGM (Tier 1 Lyria + Tier 2 offline NumPy DSP) | `skills/brand-overlay-loader/SKILL.md` | Course Producer |
| Train a single-speaker LoRA voice adapter | `skills/voice-clone-lora-training` | shared |
| Pick the best take per line (best-of-N) | `skills/tts-best-of-n-take-selection` | shared |
| Compare two variants for the owner (blind A/B) | `skills/tts-blind-ab-test` | shared |
| Load an optional private brand overlay (brand kit, logos, brand skills) or fall back to the neutral defaults | `skills/brand-overlay-loader` | shared |
| Translate or dub speech (meaning-first, atempo 1.0) | `skills/meaning-first-dub-localization` | shared |
| Automatest voice generation and English dub rendering (approved chain: Chatterbox Nano -> room-tone mix -> DeepFilterNet3 on the final mix -> house loudness; workstation GPU; fallback V) | `shared/scripts/english_dub_chain/run_english_dub_chain.sh` (reference `skills/tts-voice-clone-ab-tuning/references/english-dub-chain.md`) | shared |
| Write an expressive voice recording script | `skills/expressive-voice-recording-script` | shared |
| Run one GPU job on the GPU workstation next to llama-coder | `skills/workstation-gpu-session` | shared |
| Decide GPU now / CPU lane / wait, watch GPU and thermals, fans and energy mode, install the watcher on any device | `skills/gpu-watch` | shared |
| Run a heavy render on the GPU workstation with a render fan curve, or judge max fans / Balanced | `skills/workstation-fan-control` (stub; card `cards/aspects/thermal-gpu-session.md`, section Fan control during renders) | shared |
| Background rules for GPU work on the shared workstation | `skills/gpu-job-on-shared-workstation` | shared |
| Licence, provenance and credit of an AI-generated asset | `skills/ai-generated-asset-provenance` | shared |
| Write a script, announcement or narration in the owner's voice and speaking style (traits, structure, credit rules, confirm list) | `skills/brand-overlay-loader/SKILL.md` | Course Producer |
| Generate long narration or an announcement in his approved cloned voice on the GPU workstation (chunk, best-of-N, ASR check, assemble, level; the prompt "draft a script in my voice, then generate the audio"; voice-asset backup) | `skills/brand-overlay-loader/SKILL.md` (scripts `shared/scripts/narration_render/run_narration.sh`) | Course Producer |
| "Produce this Automatest video" from a Drive folder: the single entry point and locked 2026-12-15 formula (also horizontal Shorts) | `skills/brand-overlay-loader/SKILL.md` | Course Producer |
| "Generate a voiceover using my voice to this script": English clone, real reference, gpusched, Drive upload | `skills/brand-overlay-loader/SKILL.md` | Course Producer |
<!-- ROUTER:PRODUCER:END -->

<!-- ROUTER:DIRECTOR:START (Shorts Director appends rows here: loudness, captions, matting, QA gate, review triage, BGM/SFX, Remotion) -->
| Task type | Load | Owner |
| :--- | :--- | :--- |
| Plan the whole production of a branded vertical Short (gates, stage order) | `skills/brand-video-pipeline` | Shorts Director |
| Create or check the brand kit manifest | `skills/brand-kit-manifest` | Shorts Director |
| Clean and level a presenter's recorded voice | `skills/voice-cleanup-loudness` | Shorts Director |
| Master a finished Short to the house loudness and true peak (card: loudness-mastering), measure loudness | `skills/loudness-mastering` | Shorts Director |
| Conform a presenter take to an edit list (cuts, speed-ups) | `skills/aroll-edit-conform` | Shorts Director |
| Trim pauses, filler words and retakes from speech (audio or video): EDL with reasons, review, frame-accurate render | `skills/speech-trim` | Shorts Director |
| Cut the presenter out of a messy room (BEN2/BiRefNet + ViTMatte default) | `skills/presenter-matting` | Shorts Director |
| Frame presenter shots: measured face zone, callout dock, headroom | `skills/presenter-framing-vertical` | Shorts Director |
| Turn speech into word-timed Arabic/English text (pinned ASR, GPU gate with the watcher, normalise to script, ASR QA, output format) | `skills/transcription` | Shorts Director |
| Build word-synced Arabic/English burned-in captions | `skills/word-captions-arabic-english` | Shorts Director |
| Source short fair-use B-roll clips (card: broll-licensing) | `skills/broll-fair-use-sourcing` | Shorts Director |
| Log licences, sources and spans of every asset and tool | `skills/asset-licences-log` | Shorts Director |
| Synthesise an original chiptune background loop | `skills/retro-bgm-sfx` | Shorts Director |
| Synthesise an original 8-bit SFX kit | `skills/retro-sfx-synth` | Shorts Director |
| Mix music under the voice (vocal-pocket EQ; card: loudness-mastering) | `skills/bgm-vocal-pocket-mix` | Shorts Director |
| Build and render a 1080x1920 Remotion Short | `skills/remotion-vertical-short` | Shorts Director |
| Open with a cold-open title (card: retention-editing) | `skills/short-cold-open` | Shorts Director |
| Freeze the ending on the last clean frame before look-down | `skills/short-ending-freeze` | Shorts Director |
| Build the end card / outro plate after voice and video end | `skills/end-card-stinger` | Shorts Director |
| Mandatory iterative production loop (staged checkpoints, vN fail triage, retro hook) | `skills/iterative-production-loop` | Shorts Director |
| Episode pack contract (generate or fail closed on plan, brand-kit, game logo, sprites, sidecars) | `skills/episode-pack-contract` | Shorts Director |
| Run the QA pack and mechanical gate before showing a render | `skills/video-qa-gate` | Shorts Director |
| Triage outside review feedback before changing anything | `skills/external-review-triage` | Shorts Director |
| Deliver a finished video through a Drive folder and link | `skills/video-delivery-drive-and-publish` | Shorts Director |
| Draft and lint publish metadata and pass the preflight | `skills/publish-metadata-preflight` | Shorts Director |
| Design, pick, or QC a YouTube custom thumbnail (1280x720, 168x94) or Shorts cover frame | `skills/thumbnails` | Shorts Director |
| Rights, made-for-kids, ads, AI provenance, dub, flash and SRT gate before delivery or publish | `skills/publish-gate` | Shorts Director |
| Brief the presenter before a shoot (light, phone settings, room) | `skills/capture-brief-presenter` (stub; card `cards/aspects/lighting-capture.md`) | Shorts Director |
| Denoise a noisy phone take first (CFR conform + fftdnoiz) | `skills/temporal-denoise` (stub; card `cards/aspects/denoise.md`) | Shorts Director |
| Grade a presenter plate in node order, skin on the skin line | `skills/colour-grade-node-chain` (stub; card `cards/aspects/colour-grading.md`) | Shorts Director |
| Stop matte edge shimmer (gated EMA, feather, light wrap) | `skills/matte-temporal-smoothing` (stub; card `cards/aspects/matting-cutout.md`) | Shorts Director |
| Presenter matte must not flicker or flash (flicker gate, fog gate, originals only, licence log) | `skills/video-matting-flicker-free` (card `cards/aspects/matting-cutout.md`) | Shorts Director |
| Edit a Short for retention (first cut, change cadence, loop, YouTube rules) | `skills/shorts-retention-editing` (stub; card `cards/aspects/retention-editing.md`) | Shorts Director |
| Add motion beats (punch-in, kinetic word, pixel dissolve, shake, SFX) | `skills/motion-graphics-beats` (stub; card `cards/aspects/motion-graphics-beats.md`) | Shorts Director |
| Use an anime character in an Automatest or school/course project video (never retro): package spec, art briefs, validator, 60 fps acting timeline, fframes render (never text), QA | `skills/anime-character-package` | Shorts Director |
| Make a still background alive (ambient animated background: parallax, birds, fire flicker, smoke, foliage) for an retro, Automatest or school/course project video (retro included since owner request pt87u; real motion only, retro pixel profile, presenter zone): package spec, validator, loop timeline, fframes render (never text), render QA | `skills/ambient-background-package` | Shorts Director |
| Move or reframe a plate: zoom in or out, push, pull, punch-in, angle cuts, slide, shake (rigid, capped, framing kept) | `skills/camera-moves` (card `cards/aspects/camera-moves.md`) | Shorts Director |
| Open with or shift topic through the Control v4 pixel transformation intro (stepped dissolve, typed title card, sprite pop) | `skills/pixel-transform-intro` (card `cards/aspects/pixel-transform-intro.md`) | Shorts Director |
| Animated title opener instead of static text (Handjet, Arabic-safe, seek-safe; audit any borrowed animation code) | `skills/motion-title-openers` | Shorts Director |
| B-roll or a narrated film with no real source footage (Automatest B-roll, SHAFT and ChaosEngine tutorials, launches): licensed stills, beat-table gate, voice-timed hits, one camera move | `skills/no-source-documentary-broll` | Shorts Director |
| Put whooshes and hits on the exact transition and reveal frames of a Remotion motion piece (synth kit for retro, Openverse CC0/PD/CC BY with credit) | `skills/motion-sfx-transitions` | Shorts Director |
| Realistic foley, UI clicks, notifications, whooshes, impacts or ambience for course, Automatest, tutorial videos or an retro accent (8-bit stays the retro default): list, render, check and log earshot sounds, mix under the voice at the house offsets | `skills/earshot-sfx` | Shorts Director |
| Check raw takes on arrival (ffprobe, level and clipping, messenger copies, Drive job folders) before transcription or trimming | `skills/source-ingest` | Shorts Director |
| Restore, character-denoise, delight, skin-grade, and safely upscale degraded selfie-cam speaker video while locking eye/brow/beard detail | `skills/selfie-cam-restore` | Shorts Director |
| After every delivered video: learning retrospective, lessons as diffs to one owner, QA misses as new checks, provisional limits promoted, metrics trend | `skills/video-retrospective` (card `cards/aspects/video-retrospective.md`) | Shorts Director |
<!-- ROUTER:DIRECTOR:END -->

<!-- ROUTER:ORCHESTRATOR:START (Orchestrator appends rows here: dubbing, voice-clone and avatar experiments) -->
| Task type | Load | Owner |
| :--- | :--- | :--- |
| English narration in the owner's voice with English-clone / benchmark a new cloner against the anchor | `skills/tts-voice-clone-ab-tuning/SKILL.md` | Orchestrator |
| Draft subtitles or a dub source from Egyptian Arabic speech with English terms (ASR choice, RAWI trial) | `skills/subtitle-asr-draft` | Orchestrator |
| (a) Hosted HeyGen twin or dub: free-tier limits and consent | `skills/avatar-realistic-heygen-free-tier` | Orchestrator |
| (a) Photoreal still of a fictional presenter from local models | `skills/avatar-realistic-synthetic-still` | Orchestrator |
| (a) Someone proposes MuseTalk / Wav2Lip / SadTalker mouth repaint (hard rule: do not use) | `skills/avatar-realistic-musetalk-rejected` | Orchestrator |
| (c) 2D character explainer rendered from HTML (HyperFrames) | `skills/avatar-hyperframes-character-eval` | Orchestrator |
<!-- ROUTER:ORCHESTRATOR:END -->

Extra licence rows for the avatar, voice and dub stack: `references/avatar-voice-dub-license-addendum.md`.

<!-- BEGIN shorts-director-field-skills (added by Shorts Director; additive) -->
## Field-tested stage skills (retro, brand-agnostic)

Beyond the three modes above, `skills/` holds 21 brand-agnostic, single-purpose stage skills for voice-led vertical Shorts, with scripts and
Remotion templates: `brand-video-pipeline`, `brand-kit-manifest`, `voice-cleanup-loudness`, `loudness-mastering`, `aroll-edit-conform`, `presenter-matting`, `presenter-framing-vertical`, `word-captions-arabic-english`, `broll-fair-use-sourcing`, `asset-licences-log`, `retro-bgm-sfx`, `retro-sfx-synth`, `bgm-vocal-pocket-mix`, `remotion-vertical-short`, `short-cold-open`, `short-ending-freeze`, `end-card-stinger`, `video-qa-gate`, `external-review-triage`, `video-delivery-drive-and-publish`, `publish-metadata-preflight`, `publish-gate`. Each has "Use when" / "Do not use when" guidance. Set `VP` to this checkout (`export VP=$PWD`) before running their
scripts. retro index and overrides: `skills/brand-overlay-loader/SKILL.md`.
<!-- END shorts-director-field-skills -->
