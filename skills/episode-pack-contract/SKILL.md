---
name: episode-pack-contract
license: Apache-2.0
description: Use when building, validating, or gating any ChaosCut episode pack so missing inputs (plan/plan.yaml, brand-kit.json, game title logo + provenance, sprite frames, licences, sidecars) are generated or fail closed before render, QA, or delivery.
---
# Episode Pack Contract (Generate or Fail Closed)

Every stage and gate (`render_short.sh`, `qa_gate.sh`, `publish_gate.py`) validates the episode pack against `required-inputs.yaml` first via `scripts/pack_check.py`. Missing inputs are **generated** from the episode pack and brand kit manifest when possible, or **fail loudly** with the exact missing list. Silent `SKIP` paths are banned.

## 1. Machine-Readable Contract
Read [`required-inputs.yaml`](required-inputs.yaml) for the complete list of files, required fields, producer, generator script, and stage (`pre-render`, `qa`, `pre-delivery`).

## 2. Hard Pack-Build Rules
1. **No template-copied timings:** `plan/plan.yaml` timings (`total_s`, `end_card.start_s`, `speech.last_s`) must come from measured media (`words.json` / conformed audio). Any timing that equals a template default and diverges from measured speech duration fails `pack_check.py`.
2. **Official game title logo + registry coverage:** Every game named in `plan/plan.yaml` must have a verified entry in `shared/brand-logos/registry.json` (`games` map, schema in `games_schema`: `display_name`, optional `aliases`, `file`, `source_url`, `author`, `licence`, `sha256`, `verified`) or a run-local `--registry <path>` override. The registry file must exist and its SHA-256 must match. Only repo-pinned verified logo files belong in the shared registry; do not invent paths or mutate the shared registry for run-local logos. The pack must supply the game's own title logo file plus provenance (`source_url`, `author`, `licence`, `sha256`), and that SHA-256 must match the pack file. Publisher or platform logos are banned as intro substitutes. When no official title logo file can be verified, the plan may set `no_official_logo: true` and a non-empty `no_official_logo_reason`. That rule fails if the pack still supplies a logo file. Typography, stand-ins, and placeholders are not allowed.
3. **Sprite frames meet spec at pack build:** Sprite sheets/frames are validated at pack build against `shared/house-standards.json` (`shorts_formula.sprite_motion`): shared palette within the colour cap, binary alpha, no holes, single connected island (props held as separate pieces must be joined to the body), baseline drift within the house cap, and animated cycles restricted to related poses.
4. **Explicit waivers only:** A missing optional sub-check input is a `FAIL` unless `plan/plan.yaml` (or `plan.json`) declares `waivers.<check_id>.reason` with a non-empty explanation.
5. **Inherited open items at episode start:** Before pre-render, run `shared/scripts/production_loop.py inherit-open-items` to consume the previous episode's retrospective, latest checkpoint open items, and licences open items (or pass `--no-previous-episode` for a first episode) and record each item with status `resolved`, `carried`, `open`, or `na`. Skipping this step fails closed at episode start / pre-render.

## 3. CLI Usage
```bash
# Record inherited open items from the previous episode before pre-render
python3 shared/scripts/production_loop.py inherit-open-items \
  --state <run-dir>/loop_state.json \
  --prev-retro <prev-ep>/retro.yaml \
  --prev-checkpoint <prev-run>/notes/checkpoint-qa-v1.md \
  --prev-licences <prev-ep>/notes/licences.md \
  --checkpoint-dir <run-dir>/notes \
  --out-json <episode-pack>/inherited_open_items.json

# Generate missing plan.yaml / brand-kit.json where source data exists, then validate pre-render contract
python3 skills/episode-pack-contract/scripts/pack_check.py \
  --pack-dir <episode-pack> --stage pre-render --generate --json

# Override shared logo registry with a run-local games map when logos are episode-local
python3 skills/episode-pack-contract/scripts/pack_check.py \
  --pack-dir <episode-pack> --registry <run-dir>/registry.local.json --stage pre-render --json

# Validate delivery completeness (final, sidecars, licences, QA pack, gate reports)
python3 skills/episode-pack-contract/scripts/pack_check.py \
  --pack-dir <episode-pack> --stage pre-delivery --json
```
