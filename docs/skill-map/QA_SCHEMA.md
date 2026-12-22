# Skill QA declaration schema (video-producer/skill-qa/v1)

Every skill declares its own QA requirements in a machine-readable file next to its `SKILL.md`: **`<skill folder>/qa.yaml`**. A builder, `shared/scripts/build_qa_checklist.py`, merges the declarations of the skills a video uses into that video's checklist (markdown plus JSON). Nobody hand-writes a checklist: change a skill's `qa.yaml` and rebuild. JSON Schema for editors: [qa.schema.json](qa.schema.json). The builder validates the same rules, and `tests/test_qa_checklist.py` runs them in CI.

## How the checklist is built
1. Input: a plan (`templates/*/plan.yaml` with `skills_used` and `features`), or `--skills a,b,c --features x,y`.
2. **Base first:** `video-qa-gate` is always included; its items are the floor for every video.
3. For each used skill, load its `qa.yaml`. An item is included only if its feature conditions hold (below).
4. De-duplicate by `dedupe_key` (default: the item id). One item survives: strictest severity wins, then a mechanical item beats a manual one, then the earliest skill (base gate first). The survivor lists every skill that asked for it in `sources`; thresholds are merged.
5. Every threshold is resolved from `shared/house-standards.json` at build time. **A qa.yaml never contains a number.**
6. Output: markdown (grouped by stage, severity tags, commands, limits) and JSON (`video-producer/qa-checklist/v1`). Skills named in the plan but not merged yet are listed as warnings (`unregistered`); a skill in the tree with no `qa.yaml` is an error.

```bash
python3 shared/scripts/build_qa_checklist.py --plan <plan.yaml> --out-md QA.md --out-json qa.json
python3 shared/scripts/build_qa_checklist.py --skills avatar-pixel-companion,word-captions-arabic-english --features sprite,mixed_script_captions
python3 shared/scripts/build_qa_checklist.py --validate-all     # every qa.yaml schema-valid; CI runs the same
python3 shared/scripts/build_qa_checklist.py --list-features
```

## File format
```yaml
schema: video-producer/skill-qa/v1     # required, exactly this
skill: my-skill                        # required, equals the folder name
status: active                         # active (default) or pending
features:                              # optional: register new feature tags owned by this skill
  my_feature:
    description: One line saying when it is true for a plan
    derive_any:                        # data-only rules; any one match makes the tag true
      - {path: sprite.use, truthy: true}
items:                                 # EITHER items (non-empty) ...
  - id: my-skill.some_check            # required: <skill>.<name>, lowercase, globally unique
    title: Short imperative title      # required
    description: What is checked and why   # required
    kind: mechanical                   # required: mechanical or manual
    severity: major                    # required: blocker, major or minor
    stage: compose                     # optional (default qa): plan script voice aroll broll captions compose render qa deliver rights
    check:                             # mechanical only (required)
      script: skill:video-qa-gate/scripts/headroom.py   # skill:<name>/<path inside that skill> or repo:<path from repo root>
      args: "ALPHA.mkv --size 1080x1920 --video {final}"
      pass: exit code 0                # what counts as a pass
    manual:                            # manual only (required)
      how: How a person or agent checks it
      evidence: What to keep (frame grab, crop, log line)
    thresholds:                        # optional, house keys only
      - {key: framing.eye_line.min_frac, op: ">=", label: eye line low}
    when_any: [sprite]                 # include only if ANY of these features holds (omit = always)
    when_all: [presenter_footage]      # ... and ALL of these hold
    unless: [anime]                    # ... and NONE of these hold
    dedupe_key: layout.headroom        # optional: items sharing a key merge into one
    source: cards/aspects/framing.md   # optional pointer to the rule text
none: A sentence of at least 20 characters saying why this skill has no QA items   # ... OR none, never both
```

A skill declares **either** `items` **or** `none: <reason>`. There is no silent third option: CI fails for any skill folder without a `qa.yaml`. A skill that only orchestrates (its checks live in the stage skills) or only records a decision uses `none` with that reason.

## Fields
| Field | Rule |
| --- | --- |
| `id` | `<skill>.<name>`, characters `a-z 0-9 - _ .`, unique across the whole tree (CI). Never renumber or reuse an id; retire an item by setting `status: pending` |
| `kind` | **mechanical**: a script gives the verdict; `check.script` must exist and `check.pass` states the pass condition. **manual**: a person or agent looks; `manual.how` and `manual.evidence` are required, so a manual box always names the evidence to keep |
| `severity` | **blocker**: the render cannot be shown while it fails. **major**: shown only with the failure written next to it and a fix plan. **minor**: fix when cheap; list in the hand-off |
| `stage` | where in the pipeline it is checked; the checklist is grouped in the order plan, script, voice, aroll, broll, captions, compose, render, qa, deliver, rights |
| `check.script` | `skill:<name>/<relative path>` resolves by skill name, so it survives the phase-2 folder moves; `repo:<path>` is relative to the repo root (for example `repo:templates/check_plan.py`). Must exist |
| `check.args` | free text with placeholders the builder fills from the plan: `{final}` (render.final), `{report}` (qa.report), `{plan}`, `{duration_s}`, `{words_json}`. Unknown placeholders stay as written; UPPERCASE words are things the operator supplies |
| `thresholds` | `key` must exist in `shared/house-standards.json`. `op` is one of `==  <=  >=  <  >  between` (`between` needs a key that holds `[low, high]`). `label` is optional wording. The builder prints the resolved value and the key; **if a number is missing from the house file, add it there first** |
| `when_any`, `when_all`, `unless` | feature tags from [shared/qa-features.json](../../shared/qa-features.json) or a tag registered in a qa.yaml `features:` block |
| `dedupe_key` | dotted lowercase key. Use the same key in two skills when they check the same thing (loudness, safe zones, face keep-out, licence log, no publish without a yes) so it appears once. Prefer a key that names the thing, not the skill |
| `status` | `active` (default) is built; `pending` is declared but not built yet (a branch registering ahead of its code) |

## Features (conditions)
A feature is a tag that is true or false for one video. Most are derived from the plan by data rules; a plan may add more in its `features:` list. Current tags (see the registry for the rules): `short_vertical`, `text_cards`, `brand_retro`, `brand_automatest`, `presenter_footage`, `sprite`, `captions_arabic`, `mixed_script_captions`, `broll`, `music`, `sfx`, `anime`, `ambient_background`, `tts_voice`, `english_dub_chain`, `gpu`, `ai_asset`, and explicit-only `matte`, `denoise`, `colour_grade`, `outside_review`, `voice_training`.

Derive rules: `{template_prefix: retro}` or `{path: dotted.plan.path, <test>}` with one test of `truthy: true`, `nonempty: true`, `equals: value`, `token: ar` (a lowercase word of a string split on non-alphanumerics, so `ar-primary-en-inline` has tokens ar, primary, en, inline). `derive_any` is true when any rule matches; `derive_all` when all match.

**Register a new tag** in your own `qa.yaml` under `features:` (preferred, no shared file to conflict on) or in `shared/qa-features.json`. A tag is registered once; a duplicate is an error.

## Phase 2: how the other branches register their QA items
Each helper adds one `qa.yaml` **inside its own skill folder** (new file, no shared file edited) with its items and, if needed, a `features:` block. The CI test then also covers the new skill. Until a branch merges, the plan lists the skill under `skills_used` and the builder prints it as pending. Suggested registrations (ids are suggestions; keep the `<skill>.` prefix):

| Branch / skill | Suggested items (kind, severity) | Feature gate |
| --- | --- | --- |
| `ChaosEngine/sprite-motion` → `pixel-sprite-motion-rule` | `sprite_motion_real` (mechanical blocker: frame-diff gate, no two-frame loop), `sprite_pop_clean` (manual major); `typography`, `font_pairing`, `script_mixing`, `text_direction` items for text near the sprite (manual major) with `dedupe_key` `captions.mixed_script` / `text.typography` | `sprite`; typography items `when_any: [text_cards, mixed_script_captions]` |
| `ChaosEngine/text-align` → `text-alignment-gate` | `alignment_symmetry` (mechanical blocker: text_alignment.py on rendered frames) with `dedupe_key: text.alignment_symmetry` so it replaces the manual item in word-captions-arabic-english | `text_cards` |
| `ChaosEngine/anime-pkg-spec` → `anime-character-package` and `ambient-background-package` | `package_valid` (mechanical blocker: package validator), `no_text_in_fframes` (manual blocker), `background_loop_seamless` (mechanical major), `owner_approved_art` (manual blocker) | `anime`, `ambient_background` |
| `ChaosEngine/english-dub-chain` → `english-dub-chain` | `chain_as_approved` (manual blocker: engine, reference, room tone, denoise), `perth_watermark` and `ai_disclosure` (dedupe with automatest-shorts), `pronunciation_listen` (manual major) | `english_dub_chain` |
| transcription (ASR) branch → the ASR skill | `words_json_valid` (mechanical major), `onset_sync` (dedupe with word-captions-arabic-english) | `captions_arabic` or none |
| `ChaosEngine/rog-gpu-watch` → `rog-gpu-watch` | `watch_log_clean` (manual major), dedupe with `gpu.guards` | `gpu` |

Rules for registering: never write a number (use a threshold key, adding the key to the house file first); give every manual item an evidence line; keep ids stable; set `none` with a reason only if the skill truly has nothing to check; run `--validate-all` and `python3 -m unittest tests.test_qa_checklist` before the push.

## CI (tests/test_qa_checklist.py)
- every skill folder (every `SKILL.md` under `skills/` and `brands/`) and every skill in the manifest has a `qa.yaml` that is schema-valid and declares items or `none`;
- ids are unique across the tree; thresholds name real house keys; scripts exist; features are registered;
- a plan with a sprite and mixed-script captions gets the sprite and typography items, and a plan without them does not;
- the base gate is always present; duplicates merge with merged sources; both template example plans build.
