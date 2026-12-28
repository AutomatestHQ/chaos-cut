# Skill-tree proposal (phase 1: design only, nothing moved)

Owner request (2026-12-12): one entry point with the map inside it; skills categorised, split and organised into files and folders that stay modular and decoupled; then a template for retro Shorts and one for Automatest voice-generated and anime-character Shorts. Evidence: [AUDIT.md](AUDIT.md). Draft entry: [ENTRY_DRAFT.md](ENTRY_DRAFT.md). Map as data: [skills.manifest.json](skills.manifest.json). Templates: `templates/automatest-anime-short/plan.example.yaml`, `templates/automatest-anime-short/`.

## 1. Decisions in one screen

| # | Decision | Why |
| --- | --- | --- |
| 1 | **The entry point is the root `SKILL.md`.** `AGENTS.md` shrinks to a thin contract that points to it; README keeps architecture and CLI only. | `SKILL.md` is what skill-aware hosts load, `test_skill_router` already treats it as Level 0, and it already calls itself the single entry point. `AGENTS.md` section 1 and README still teach the older 3-mode router (AUDIT section 2). |
| 2 | **Root `SKILL.md` = how to use + decision router + Mermaid map first, full skills table last** (a generated block). The 60-line cap in `test_skill_router` is replaced by a cap on the hand-written part plus a freshness check on the generated block. | The owner wants the mapping inside the entry. Progressive disclosure is kept by ordering: an agent that stops reading after the router still has what it needs. |
| 3 | **Physical categories, flat names.** `skills/<category>/<skill>/` and `brands/<brand>/<skill>/`; the folder name stays equal to the frontmatter name; names stay globally unique. | Folder-per-category is what was asked. Unique names keep the box mirrors, the installer symlinks and every "load skill X" instruction working. |
| 4 | **The manifest is the single source for the map.** `skills.manifest.json` feeds the entry table, the per-category index, the router index (`references/house/router.md` becomes generated) and the tests. | Four hand-edited copies of the same list drifted (AUDIT section 5). |
| 5 | **Cards stay where they are.** Rules and house keys stay in `cards/aspects/`; media cards stay in `cards/media-types/`. Skills are the tools layer; cards are the rules layer. | `test_cards` already enforces that every number has exactly one home; the new tree must not create a second one. |
| 6 | **Brand specifics move to `brands/<brand>/`**: playbook skill plus a `kit/` folder (brand kit instance and brand-only assets). Generic skills may never depend on `brands/`. | Eight generic skills depend on a brand skill today (AUDIT section 5.4). |
| 7 | **Phase 2 is a pure move + link rewrite (no content change), phase 3 splits and dedupes.** | A rename PR that also edits content cannot be reviewed; git rename detection keeps history. |

Fallback if the owner prefers zero path churn: keep `skills/<name>/` flat and use the manifest categories plus generated per-category index files. Everything below except the move table and the rewrite plan still applies. The cost of nesting is real: 28 skill scripts use `../../../shared` relative paths and 22 test lines use `parents[N]` (AUDIT section 5.15), so the codemod in section 5 is part of phase 2, not optional.

## 2. Which file is the entry point

Root `SKILL.md` (frontmatter name `video-producer`). It already is the Level 0 file of the three-level system (`SKILL.md` -> media card -> aspect card -> skill). Changes in phase 2:
1. Replace its body with [ENTRY_DRAFT.md](ENTRY_DRAFT.md): how to use the repo, decision router, pipeline Mermaid, categorised skills table (generated block between `SKILLMAP:TABLE` markers), non-negotiables (kept verbatim).
2. `skills/video-producer/` (the legacy 3-mode router with the same name) becomes a redirect stub to the root entry (same pattern as `ai-video-restore-relight`), then is deleted in phase 3 with an owner yes through the delete guard.
3. `AGENTS.md` keeps sections 2 and 3 (guardrails and verification gate) and replaces section 1 by one line: "Start at SKILL.md".

## 3. Taxonomy

Categories are folders. Pipeline stages (plan, script, voice, A-roll, B-roll, captions, compose, render, QA, deliver) are a second axis: each skill carries `stages` in the manifest, and the entry shows the flow as a diagram and a stage-to-skill table, so "core pipeline" is a view, not a folder that swallows everything.

| Category (folder) | Holds | Count now (+pending) |
| --- | --- | --- |
| `pipeline/` | orchestrators and the edit, compose and render stages (plan, A-roll, B-roll, cold open, ending, end card, Remotion) | 12 |
| `audio/` | voice cleanup, music, SFX, mix, loudness mastering | 5 |
| `voice/` | TTS cloning, best-of-N, blind A/B, dub text, recording scripts, English dub chain | 7 (+1) |
| `captions/` | word-synced captions, ASR drafts (text layout code stays in `shared/scripts`) | 2 |
| `presenter/` | capture brief, denoise, grade, matte, framing | 8 |
| `animation/` | anime characters, ambient backgrounds, pixel sprites | 8 (+3) |
| `avatars/` | realistic twin family and avatar acceptance | 5 |
| `qa/` | mechanical gate, review triage, text-alignment gate | 2 (+1) |
| `hardware/` | workstation GPU session, fans, shared-workstation rules, GPU watcher | 3 (+1) |
| `brands/` (top-level, per brand) | retro and Automatest playbooks and kits | 3 |
| `delivery/` | Drive hand-off, publish metadata preflight | 2 |
| `governance/` | provenance and licences; box-level governance skills are linked, not copied | 2 |

### 3.1 Exact folder tree (target)

<!-- SKILLMAP:TREE:START -->
```text
video-producer/
|-- SKILL.md                      # THE entry point (router, map, diagrams); skills table is a generated block
|-- AGENTS.md                     # thin contract: guardrails + verification gate, points to SKILL.md
|-- cards/                        # unchanged: media-types/ (Level 1), aspects/ (Level 2, rules and house keys)
|-- templates/                    # video templates: retro-short/, automatest-anime-short/
|-- shared/                       # unchanged in phase 2a: house-standards.json, scripts/, remotion*/
|-- references/                   # house/ and three root references (deduplicated in phase 3)
|-- docs/skill-map/               # AUDIT, PROPOSAL, ENTRY_DRAFT, skills.manifest.json, tools/
|-- brands/
|   |-- automatest/
|   |   |-- automatest-shorts/
|   |   |-- automatest-training/
|   |   |-- kit/                  # brand kit instance + brand-only assets (phase 3)
|   |-- retro/
|   |   |-- retro-shorts/
|   |   |-- kit/                  # brand kit instance + brand-only assets (phase 3)
|-- skills/
    |-- pipeline/
    |   |-- aroll-edit-conform/
    |   |-- brand-kit-manifest/
    |   |-- brand-video-pipeline/
    |   |-- broll-fair-use-sourcing/
    |   |-- end-card-stinger/
    |   |-- motion-graphics-beats/
    |   |-- remotion-vertical-short/
    |   |-- short-cold-open/
    |   |-- short-ending-freeze/
    |   |-- shorts-producer/
    |   |-- shorts-retention-editing/
    |   |-- video-producer/
    |-- audio/
    |   |-- bgm-vocal-pocket-mix/
    |   |-- loudness-mastering/
    |   |-- retro-bgm-sfx/
    |   |-- retro-sfx-synth/
    |   |-- voice-cleanup-loudness/
    |-- voice/
    |   |-- expressive-voice-recording-script/
    |   |-- meaning-first-dub-localization/
    |   |-- tts-best-of-n-take-selection/
    |   |-- tts-blind-ab-test/
    |   |-- tts-english-clone-english-recipe/
    |   |-- tts-voice-clone-ab-tuning/
    |   |-- voice-clone-lora-training/
    |   |-- english-dub-chain/            # PENDING, proposed promotion of the reference + shared/scripts/english_dub_chain (ChaosEngine/english-dub-chain)
    |-- captions/
    |   |-- subtitle-asr-draft/
    |   |-- word-captions-arabic-english/
    |-- presenter/
    |   |-- ai-video-restore-relight/
    |   |-- capture-brief-presenter/
    |   |-- colour-grade-node-chain/
    |   |-- matte-temporal-smoothing/
    |   |-- presenter-framing-vertical/
    |   |-- presenter-matting/
    |   |-- presenter-plate-cleanup/
    |   |-- temporal-denoise/
    |-- animation/
    |   |-- anime-art-upscale-x4/
    |   |-- anime-drawn-mouth-set/
    |   |-- anime-motion-expression-timeline/
    |   |-- anime-portrait-layer-split/
    |   |-- anime-portrait-talking-rig/
    |   |-- anime-viseme-timing/
    |   |-- avatar-hyperframes-character-eval/
    |   |-- avatar-pixel-companion/
    |   |-- anime-character-package/            # PENDING (ChaosEngine/anime-pkg-spec)
    |   |-- ambient-background-package/            # PENDING (none yet)
    |-- avatars/
    |   |-- avatar-likeness-voice-acceptance/
    |   |-- avatar-realistic-digital-twin/
    |   |-- avatar-realistic-heygen-free-tier/
    |   |-- avatar-realistic-musetalk-rejected/
    |   |-- avatar-realistic-synthetic-still/
    |-- qa/
    |   |-- external-review-triage/
    |   |-- video-qa-gate/
    |-- hardware/
    |   |-- gpu-job-on-shared-workstation/
    |   |-- workstation-fan-control/
    |   |-- workstation-gpu-session/
    |   |-- gpu-watch/            # PENDING (ChaosEngine/gpu-watch)
    |-- delivery/
    |   |-- publish-metadata-preflight/
    |   |-- video-delivery-drive-and-publish/
    |-- governance/
    |   |-- ai-generated-asset-provenance/
    |   |-- asset-licences-log/
```
<!-- SKILLMAP:TREE:END -->

Pending items sit where they will land; the tree marks them. Two items are not folders: the text-alignment gate is a script group inside `qa/video-qa-gate` until the QA split (section 6), and the sprite motion rule is a section of `animation/avatar-pixel-companion` plus a gate script.

## 4. Move table (old path -> new path)

All 59 existing skills. Moves are `git mv` of whole folders; nothing inside a skill changes in the move commit. Pending skills (anime-character-package, gpu-watch, ambient-background-package, english-dub-chain) are created at their target path by their own branches once this map lands; until then they merge at the old flat path and move with the rest (the codemod is idempotent and can run on a topic branch before it merges).

<!-- SKILLMAP:MOVES:START -->
| # | Old path | New path | Category |
| --- | --- | --- | --- |
| 1 | `skills/anime-art-upscale-x4` | `skills/animation/anime-art-upscale-x4` | animation |
| 2 | `skills/anime-drawn-mouth-set` | `skills/animation/anime-drawn-mouth-set` | animation |
| 3 | `skills/anime-motion-expression-timeline` | `skills/animation/anime-motion-expression-timeline` | animation |
| 4 | `skills/anime-portrait-layer-split` | `skills/animation/anime-portrait-layer-split` | animation |
| 5 | `skills/anime-portrait-talking-rig` | `skills/animation/anime-portrait-talking-rig` | animation |
| 6 | `skills/anime-viseme-timing` | `skills/animation/anime-viseme-timing` | animation |
| 7 | `skills/avatar-hyperframes-character-eval` | `skills/animation/avatar-hyperframes-character-eval` | animation |
| 8 | `skills/avatar-pixel-companion` | `skills/animation/avatar-pixel-companion` | animation |
| 9 | `skills/bgm-vocal-pocket-mix` | `skills/audio/bgm-vocal-pocket-mix` | audio |
| 10 | `skills/loudness-mastering` | `skills/audio/loudness-mastering` | audio |
| 11 | `skills/retro-bgm-sfx` | `skills/audio/retro-bgm-sfx` | audio |
| 12 | `skills/retro-sfx-synth` | `skills/audio/retro-sfx-synth` | audio |
| 13 | `skills/voice-cleanup-loudness` | `skills/audio/voice-cleanup-loudness` | audio |
| 14 | `skills/avatar-likeness-voice-acceptance` | `skills/avatars/avatar-likeness-voice-acceptance` | avatars |
| 15 | `skills/avatar-realistic-digital-twin` | `skills/avatars/avatar-realistic-digital-twin` | avatars |
| 16 | `skills/avatar-realistic-heygen-free-tier` | `skills/avatars/avatar-realistic-heygen-free-tier` | avatars |
| 17 | `skills/avatar-realistic-musetalk-rejected` | `skills/avatars/avatar-realistic-musetalk-rejected` | avatars |
| 18 | `skills/avatar-realistic-synthetic-still` | `skills/avatars/avatar-realistic-synthetic-still` | avatars |
| 19 | `skills/brand-overlay-loader/SKILL.md` | `brands/automatest/automatest-shorts` | brands |
| 20 | `skills/brand-overlay-loader/SKILL.md` | `brands/automatest/automatest-training` | brands |
| 21 | `skills/brand-overlay-loader/SKILL.md` | `brands/retro/retro-shorts` | brands |
| 22 | `skills/subtitle-asr-draft` | `skills/captions/subtitle-asr-draft` | captions |
| 23 | `skills/word-captions-arabic-english` | `skills/captions/word-captions-arabic-english` | captions |
| 24 | `skills/publish-metadata-preflight` | `skills/delivery/publish-metadata-preflight` | delivery |
| 25 | `skills/video-delivery-drive-and-publish` | `skills/delivery/video-delivery-drive-and-publish` | delivery |
| 26 | `skills/ai-generated-asset-provenance` | `skills/governance/ai-generated-asset-provenance` | governance |
| 27 | `skills/asset-licences-log` | `skills/governance/asset-licences-log` | governance |
| 28 | `skills/gpu-job-on-shared-workstation` | `skills/hardware/gpu-job-on-shared-workstation` | hardware |
| 29 | `skills/workstation-fan-control` | `skills/hardware/workstation-fan-control` | hardware |
| 30 | `skills/workstation-gpu-session` | `skills/hardware/workstation-gpu-session` | hardware |
| 31 | `skills/aroll-edit-conform` | `skills/pipeline/aroll-edit-conform` | pipeline |
| 32 | `skills/brand-kit-manifest` | `skills/pipeline/brand-kit-manifest` | pipeline |
| 33 | `skills/brand-video-pipeline` | `skills/pipeline/brand-video-pipeline` | pipeline |
| 34 | `skills/broll-fair-use-sourcing` | `skills/pipeline/broll-fair-use-sourcing` | pipeline |
| 35 | `skills/end-card-stinger` | `skills/pipeline/end-card-stinger` | pipeline |
| 36 | `skills/motion-graphics-beats` | `skills/pipeline/motion-graphics-beats` | pipeline |
| 37 | `skills/remotion-vertical-short` | `skills/pipeline/remotion-vertical-short` | pipeline |
| 38 | `skills/short-cold-open` | `skills/pipeline/short-cold-open` | pipeline |
| 39 | `skills/short-ending-freeze` | `skills/pipeline/short-ending-freeze` | pipeline |
| 40 | `skills/shorts-producer` | `skills/pipeline/shorts-producer` | pipeline |
| 41 | `skills/shorts-retention-editing` | `skills/pipeline/shorts-retention-editing` | pipeline |
| 42 | `skills/video-producer` | `skills/pipeline/video-producer` | pipeline |
| 43 | `skills/ai-video-restore-relight` | `skills/presenter/ai-video-restore-relight` | presenter |
| 44 | `skills/capture-brief-presenter` | `skills/presenter/capture-brief-presenter` | presenter |
| 45 | `skills/colour-grade-node-chain` | `skills/presenter/colour-grade-node-chain` | presenter |
| 46 | `skills/matte-temporal-smoothing` | `skills/presenter/matte-temporal-smoothing` | presenter |
| 47 | `skills/presenter-framing-vertical` | `skills/presenter/presenter-framing-vertical` | presenter |
| 48 | `skills/presenter-matting` | `skills/presenter/presenter-matting` | presenter |
| 49 | `skills/presenter-plate-cleanup` | `skills/presenter/presenter-plate-cleanup` | presenter |
| 50 | `skills/temporal-denoise` | `skills/presenter/temporal-denoise` | presenter |
| 51 | `skills/external-review-triage` | `skills/qa/external-review-triage` | qa |
| 52 | `skills/video-qa-gate` | `skills/qa/video-qa-gate` | qa |
| 53 | `skills/expressive-voice-recording-script` | `skills/voice/expressive-voice-recording-script` | voice |
| 54 | `skills/meaning-first-dub-localization` | `skills/voice/meaning-first-dub-localization` | voice |
| 55 | `skills/tts-best-of-n-take-selection` | `skills/voice/tts-best-of-n-take-selection` | voice |
| 56 | `skills/tts-blind-ab-test` | `skills/voice/tts-blind-ab-test` | voice |
| 57 | `skills/tts-voice-clone-ab-tuning/SKILL.md` | `skills/voice/tts-english-clone-english-recipe` | voice |
| 58 | `skills/tts-voice-clone-ab-tuning` | `skills/voice/tts-voice-clone-ab-tuning` | voice |
| 59 | `skills/voice-clone-lora-training` | `skills/voice/voice-clone-lora-training` | voice |
<!-- SKILLMAP:MOVES:END -->

### 4.1 Non-skill moves (separate PR, phase 3, each needs a green test run)

| Item | From | To | Reason |
| --- | --- | --- | --- |
| retro brand assets | `shared/brand/`, `shared/luts/omg_studio_hd_haldclut.png`, `shared/overlays/crt_presenter_window_base_1080x1920.png`, `<brand-overlay>/scripts/fetch-intro-stinger.sh` | `brands/retro/kit/` | brand specifics in a brand kit |
| Automatest compositions | `shared/remotion/AutomatestShortComposition.tsx`, `AutomatestTrainingComposition.tsx` | `brands/automatest/kit/remotion/` | same |
| Generic retro-shorts references | `ost-adaptive-music-and-voice.md`, `remotion-ffmpeg-and-qc-rules.md`, `hd-video-restoration-and-matting.md`, `digital-twin-cinema-and-active-pill.md`, `cloud-drive-lifecycle.md`, `script-and-retention-playbook.md`, `pro-essayist-and-mit-patterns.md`, `episode-config.schema.json` | the generic skill each one describes (audio/retro-bgm-sfx, pipeline/remotion-vertical-short, presenter/presenter-plate-cleanup, delivery/video-delivery-drive-and-publish, pipeline/shorts-producer, pipeline/brand-video-pipeline) | the file names read as generic; confirm each by reading before moving |
| Drifted duplicate references | the 3 `commercial-license-matrix.md`, 2 `digital-twin-cinema-and-presets.md`, 2 `restoration-and-3pt-relighting.md` | one canonical copy under `presenter/presenter-plate-cleanup/references/` | AUDIT section 5.1; deletion needs the delete guard and the owner's code |
| Three Remotion template homes | `shared/remotion/`, `shared/remotion-template/`, `remotion-vertical-short/templates/` | one home under `pipeline/remotion-vertical-short/templates/` plus `shared/remotion-lib/` for what several skills import | AUDIT section 5.9; caption renderers are being edited on `ChaosEngine/text-align`, so wait for it |
| Router index | `references/house/router.md` | generated from the manifest | one source |

## 5. Link-rewrite plan (phase 2 codemod)

One script, `docs/skill-map/tools/skillmap_move.py` (written in phase 2), driven by the move table in the manifest (`path` -> `target_path`). It is idempotent, supports `--dry-run` (prints every rewrite) and `--apply`, and can be run on any topic branch before it merges.

1. **Order.** (a) freeze window: the topic branches are merged first, so the codemod sees the final file set; (b) commit 1: `git mv` only (rename similarity stays 100 percent); (c) commit 2: rewrites; (d) commit 3: tests, installer and generated blocks.
2. **Rewrite classes**, applied longest path first so `skills/anime-portrait-talking-rig` is not clipped by a shorter prefix:
   - Repo-root paths `skills/<name>` in markdown, YAML, JSON, shell, Python and TypeScript (about 540 occurrences at the snapshot: 209 inside skills, 119 cards, 90 tests, 88 references, 21 shared, 19 root files and CI).
   - Markdown relative links (`../../cards/aspects/x.md`, `../other-skill/SKILL.md`): recomputed with `os.path.relpath` from the new location; skills move one level deeper, so every `../../` becomes `../../../`.
   - Script-relative paths: `../../../shared/...` becomes `../../../../shared/...` in the 28 skill scripts that use them; `../../loudness-mastering/...` style sibling paths are resolved through the manifest to the sibling's new relative path; Python `parents[3]` becomes `parents[4]` for scripts inside a skill (`dfn_denoise.py` is the one found). Tests use `parents[N]` on their own location and do not change.
   - `shared/house-standards.json` string values (9 skill paths, for example the loudness method) and `shared/models-manifest.json` if it names a skill.
   - Tests: the glob `skills/*/SKILL.md` becomes a recursive scan over `skills/` and `brands/` (a shared helper in `tests/_skill_tree.py`); hard-coded `skills/<name>` strings are rewritten by the same pass.
   - `shared/scripts/install_local_skill.sh`: loop over `find skills brands -name SKILL.md` and link each folder by its basename.
   - CI: `.github/workflows/ci.yml` (the QA gate smoke path).
   - Generated: `references/house/router.md` and the entry block regenerated from the manifest.
3. **Never rewritten:** `episodes/`, `references/house/revamp-quality-findings.md`, `repo-study-top10.md` and `agy-anime-lessons.md` (evidence files that quote old paths on purpose; they are allowlisted in `test_cards`). A line in each says "paths as of the snapshot date".
4. **Old names.** Skill names do not change, so "load skill X by name" keeps working. The manifest keeps `path` history in an `old_paths` list, and `docs/skill-map/OLD_TO_NEW.json` is generated from the move table for outside notes. No stub folders are left behind except the `video-producer` redirect.
5. **Box mirrors.** The 17 SKILL.md-only copies in `<box>/agent-data/workflows` are regenerated from the repo after the move (they are mirrors; the repo wins), and the 18 box-only skills are linked from the entry as external.
6. **Verification before the push:** link checker shows zero new dead references (the 12 existing ones are fixed or allowlisted in the same PR), full `python3 -m unittest discover -s tests`, `bash -n shared/scripts/*.sh`, the CI QA-gate smoke command, and `git log --follow` on three moved files to prove history survived.
7. **Rollback:** the three commits are one PR; `git revert` of the merge restores the old tree (no data is deleted in phase 2).

## 6. Splits of oversized skills (phase 3, after the move)

| Skill | Split into | Notes |
| --- | --- | --- |
| `video-qa-gate` (24 scripts) | `qa/video-qa-gate` (orchestrator `qa_gate.sh`, sheets, grid, luma, preview, encode test, vqmetrics), `qa/qa-presenter-gates` (alpha, shimmer, edge halo, framing stability, headroom, split headroom, face overlap, presenter track, skin hue, CFR), `qa/qa-audio-gates` (music under voice, reverb tail, SFX density, voice QA), `qa/qa-text-and-motion-gates` (caption contrast, caption crop, text alignment from `ChaosEngine/text-align`, loop seam) | `qa_gate.sh` stays the one command and calls the sibling gate folders through manifest-derived paths, so the CI smoke test and the cards do not change. Do this after `ChaosEngine/text-align` and the round-10 QA fixes merge; they edit these scripts now |
| `retro-shorts` (15 files) | brand playbook (SKILL.md, owner preferences, field lessons and overrides, brand palette, gaming flavour) stays; generic references move out (section 4.1) | the brand skill then names generic skills, never the reverse |
| `word-captions-arabic-english` | `captions/word-captions-arabic-english` (build, style, sync, remap, spoken-vs-script) and `captions/asr-word-timing` (ASR profile, transcribe, CTC align; absorbs the draft guidance of `subtitle-asr-draft`) | removes the captions <-> dub-text cycle |
| `anime-*` step skills | no physical split; manifest field `group: anime-rig` marks the six as one family, the character package is the deliverable route and the rig is the preview route | a group is the only place a dependency cycle is allowed |
| `tts-voice-clone-ab-tuning` | promote the approved English chain to `voice/english-dub-chain` (SKILL.md wrapper over `shared/scripts/english_dub_chain`), leave a pointer in the old reference | Automatest voice tasks route to one named skill |
| `gpu-job-on-shared-workstation`, `workstation-gpu-session`, `workstation-fan-control` | keep three; fix the direction: `gpu-watch` -> `workstation-gpu-session` -> `gpu-job-on-shared-workstation` and `workstation-fan-control`; the policy skill must not name the GPU workstation skill | breaks the 2-skill cycle |
| the 7 stub-to-card skills | keep as discoverable pointers, generated from the card's description by the manifest tool | they are trigger words, not content |

## 7. Decoupling rules (each checkable by the tests in section 8)

1. **Self-contained folder.** A skill folder holds `SKILL.md` and optionally `references/`, `scripts/`, `templates/`, `schemas/`. Nothing else.
2. **Name = folder = frontmatter name**, unique across `skills/` and `brands/`; description starts with "Use when".
3. **Allowed references from a skill:** its own files, `shared/`, `cards/`, `references/house/`, and skills listed in its frontmatter `depends_on` (new field, mirrored in the manifest). No undeclared sibling paths.
4. **Acyclic.** `depends_on` forms a DAG; the only allowed cycle is inside a declared `group` (anime-rig). Direction of layers: brands -> pipeline -> {presenter, audio, voice, captions, animation, avatars} -> {qa, hardware, delivery, governance} -> shared.
5. **No generic -> brand dependency.** Generic skills never name a `brands/` path; brand names appear in generic skills only in the `brands:` frontmatter and in clearly marked examples.
6. **Brand specifics live in the brand kit.** Names, palettes, mascots, stingers, fonts and publish defaults are in `brands/<brand>/kit/`; the pipeline reads them through `skills/pipeline/brand-kit-manifest`.
7. **Numbers live in house keys** (existing `test_cards` rule); templates and the entry may only quote a number next to its house key.
8. **Scripts find the repo through one helper** (`$VP` or the `house_standards.py` locator), not by counting `../` levels (new scripts; the 28 old ones are rewritten by the codemod).
9. **Pending work is declared** in the manifest with `status: pending` and a `branch`; the map never links to a file that does not exist unless marked TODO-link.
10. **Mirrors are generated.** Box copies and the router index are outputs, never edited by hand.

## 8. Test plan (new file `tests/test_skill_map.py`, plus edits to two tests)

| Test | Checks | Failure mode it prevents |
| --- | --- | --- |
| **Link checker** | every markdown link and every backticked repo path in tracked markdown resolves (repo root, the file's folder, or the skill's folder); allowlist for quoted outside paths with a reason and an expiry note; reuses `dead_links()` from the generator | the 12 dead references in AUDIT section 6; stale paths after a move |
| **Manifest completeness** | every `SKILL.md` under `skills/` and `brands/` has exactly one manifest entry and vice versa; `path` exists; `category` is in the category list and equals the parent folder; `target_path` equals `path` after phase 2; `depends_on` names exist; every card's linked skills exist; pending entries name a branch; generated blocks are fresh (`skillmap_audit.py --check` exits 0) | a skill added without being mapped; manifest drift |
| **No orphan** | every skill is reachable from `SKILL.md` within two hops (entry table, media card or its stage list); every file under a skill's `references/`, `templates/` is mentioned by that skill or another tracked file; every `shared/scripts` file is referenced by a skill, card or test; the 3 files in AUDIT section 5.13 are resolved or allowlisted | skills nobody can find |
| **Decoupling** | rules 3, 4 and 5 of section 7: undeclared sibling paths, cycles outside a group, generic -> brand edges, brand words in generic skills (allowlist for the 8 known leaks, shrinking to zero) | the knot in AUDIT section 5.3 growing back |
| **Template validity** | the two `plan.yaml` files parse against their `plan.schema.json` (a sample plan in each template folder), every skill path named in a template exists in the manifest or is marked TODO-link | templates rotting after a move |
| Edit `test_skill_router` | glob both roots; the entry check becomes "hand-written part at most 120 lines, generated block fresh" instead of a flat 60-line cap | needed for decision 2 |
| Edit `test_cards` | add `docs/skill-map/` and `templates/` markdown to the drift scan (already included: it scans all tracked markdown) | numbers copied into the map |

Mutation checks for the new tests: add a dead link, an undeclared sibling path, a generic -> brand dependency and an unlisted skill to a throwaway copy and expect each test to fail.

## 9. Phase-2 order of work

1. Merge the topic branches (anime package, text alignment, English dub chain, sprite rule, GPU watch, round-10 fixes). Re-run `skillmap_audit.py` so the manifest includes them (their pending entries turn into real ones).
2. Write `skillmap_move.py` and `tests/test_skill_map.py` (tests first, red on the current tree for the 12 dead links).
3. Commit 1 moves, commit 2 rewrites, commit 3 installer, tests, generated entry and router.
4. Run the full suite, the CI smoke command and the rename-history check; open the PR; Orchestrator reviews; the owner says yes before merge.
5. Phase 3 (separate PRs): section 4.1 moves, section 6 splits, delete of drifted duplicates (delete guard code from the owner), box mirror regeneration.

## 10. Open questions for the owner

1. Nested categories (recommended, asked for) or flat with a manifest view (zero churn)?
2. Is `brands/<brand>/<skill>` at the top level acceptable, or should brand playbooks stay under `skills/brands/`?
3. Is the root `SKILL.md` allowed to grow from 41 lines to about 150 (map inside) with the hand-written part capped by test?
4. Should `video-producer` (legacy router skill) be deleted after the redirect period?

## 11. Dynamic QA checklists (added scope, delivered in phase 1 as new files)
Every skill declares its QA requirements in a machine-readable file; a builder merges them per video. Nothing about the QA checklist is hand-written any more.

| Piece | Path | Notes |
| --- | --- | --- |
| Schema (prose) | `docs/skill-map/QA_SCHEMA.md` | the contract helpers conform to; includes the phase-2 registration table |
| Schema (JSON Schema) | `docs/skill-map/qa.schema.json` | for editors |
| Declarations | `<skill folder>/qa.yaml` (59 files) | items, or `none: <reason>`; moves with the folder in phase 2, scripts are referenced as `skill:<name>/<path>` so the move cannot break them |
| Feature registry | `shared/qa-features.json` + optional `features:` blocks in a qa.yaml | tags such as sprite, mixed_script_captions, anime, gpu; derived from the plan by data rules |
| Builder | `shared/scripts/build_qa_checklist.py` | plan or skill list in, markdown and JSON out; base gate (`video-qa-gate`) always first; de-duplicated by `dedupe_key`; limits resolved from `shared/house-standards.json` |
| Templates | `skills_used` and `features` in both `plan.yaml` files; `check_plan.py` builds the checklist from them | the template QA_CHECKLIST.md files only explain how to generate it |
| Tests | `tests/test_qa_checklist.py` | every skill declares items or none (CI fails otherwise); sprite plus mixed-script plan gets the sprite and typography items, a plain plan does not; dedupe and merge rules; both example plans build |

Phase 2 additions: (1) the codemod leaves `qa.yaml` alone (it moves with its folder); (2) the generated skills table in the entry gets a QA column from the manifest field `qa`; (3) each pending branch lands its own `qa.yaml` (suggested ids in QA_SCHEMA.md), and merging a new skill folder without one fails CI by design; (4) a freshness test that `templates/*/QA_CHECKLIST.md` still points at the builder.
