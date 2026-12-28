# Shift-left plan: Swiss-cheese gates for the video pipeline

Adopts the harness contract (AutomatestHQ/chaos-engine issue #820, PR #821, `harness/references/stage-gates.md`). Owner request: fail fast, fix cheap, layers through the whole workflow, not only a final check.

## What is in the tree

- `shared/stage-gates/vertical-short.stage-gates.json`: the retro Short pipeline as stages, risks and gates. Each gate has a status: `existing` (script is in this tree), `pending-merge` (script on an unmerged branch; none since 2026-12-12), `planned` (to build). Merged 2026-12-12: speech-trim gates are existing; the ingest gates (`skills/source-ingest`, provisional thresholds) fill gap 1; the publish-gate entries `licence-log`, `publish-flag-off` and `rights-final` fill gaps 5 and 6; the learning retrospective adds risk `lesson-lost` with `retro-started` at ingest and the final gate `retro-filed` (`skills/video-retrospective`).
- `shared/scripts/qa_layer_audit.py`: audits the per-skill `qa.yaml` files for holes (stages with no mechanical item or one layer, skills with only late items).
- `tests/test_stage_gates_declaration.py`: every stage gated, final gate kept, fix hints, existing gates point at real scripts, every blocker risk has an early gate. With `CE_STAGE_GATES=<harness>/harness/runtime/stage_gates.py` it also runs the full harness contract check.

## Where the checks sit today (from the qa.yaml files on revamp-epic, 65 skills)

| Stage | Items | Mechanical | Layers |
| --- | --- | --- | --- |
| plan | 11 | 10 | unit, review |
| script | 0 | 0 | none |
| voice | 10 | 1 | unit, review |
| aroll | 3 (+10 speech-trim, pending merge) | 1 | unit, review |
| broll | 2 | 0 | review |
| captions | 21 | 15 | unit, review |
| compose | 46 | 19 | unit, review |
| render | 19 | 9 | final, review |
| qa | 15 | 11 | final, review |
| deliver | 6 | 1 | final, review |
| rights | 6 | 0 | review |

No item carries an `input`, `smoke` or `metric` layer, because qa.yaml has no `layer` key; the audit infers one.

## Coverage map for the Short (from the declaration)

| Risk | Layers today and planned | Earliest |
| --- | --- | --- |
| bad-source | input and metric, both planned | ingest |
| bad-cut | unit, review (speech-trim, pending merge), final | aroll |
| av-sync | unit (speech-trim, pending merge), unit (cfr), final | aroll |
| caption-wrong | unit, metric (transcription), smoke (planned), final | captions |
| matte-flicker | smoke (planned), metric (alpha_shimmer), final | matte |
| bad-alpha | smoke (planned), unit (alpha_check), final | matte |
| layout | unit, smoke, final | compose |
| loudness | metric, final | render |
| rights | static (planned), final (planned) | ingest |
| publish-without-yes | static (planned), final | ingest |

## Missing early layers (build in this order)

1. **Source probe (input) and level check (metric) at ingest.** Today nothing checks the take before the expensive stages; the raw take arrives, and a WhatsApp 720p copy is only noticed by a person. Probe size, frame rate, codec and audio level; fail with "ask for the original".
2. **Matte smoke sample (smoke, before).** The full matte runs before anyone sees a flicker. Run 24 frames first and check the shimmer metric on them.
3. **Move the flicker metric up.** `alpha_shimmer.py` exists (matte-temporal-smoothing) but is declared at stage `compose`, so it runs after composition. It takes only ALPHA.mkv and SOURCE.mp4, so it can run right after the matte. Same for `alpha_check.py` and `edge_halo.py`, which today are given the final render.
4. **5-second preview render (smoke, before) ahead of the full render.** `preview_sheet.sh` covers stills; a short real render also catches caption timing and encode problems.
5. **Mechanical rights checks.** The rights and broll stages have only manual items. A licence-log check at ingest and a final one before delivery.
6. **A plan flag `publish: false` check (static)** so the "no publish without a yes" rule has an early layer.
7. **The `script` stage has no items.** The approved script is the reference for caption checks; add a check that it exists and is approved.
8. **11 skills have only render, qa or deliver items** (bgm-vocal-pocket-mix, external-review-triage, gpu-job-on-shared-workstation, gpu-watch, loudness-mastering, publish-metadata-preflight, remotion-vertical-short, retro-sfx-synth, workstation-fan-control, workstation-gpu-session, video-delivery-drive-and-publish). Most are legitimately late (loudness, delivery). The ones that produce an asset early (bgm, sfx) should check it when made.

## Steps to adopt

1. Merge this branch after review. It changes no behavior; the test only reads the JSON.
2. Add an optional `layer` key (input, static, unit, smoke, metric, review, final) to `docs/skill-map/qa.schema.json`, `QA_SCHEMA.md` and `shared/scripts/build_qa_checklist.py`; set it on existing items (completed in the shift-left mega PR, alongside upgrading `matte-sample` to `matte_stage_gate.py` and `preview-render` to `preflight_render.py` as `existing` gates).
3. Build the planned gates in the order above, one PR each, each with a test that fails on a bad fixture (a silent take, a flickering matte).
4. Make the checklist builder print each item's stage and layer and fail when a used skill has only final-layer items for a blocker risk.
5. After merge of ChaosEngine/speech-trim, change its gate statuses from `pending-merge` to `existing`.
6. Run `stage_gates.py run` or the builder as the pipeline driver so a failure stops at the earliest stage with its fix hint.

## Not verified

Layers in the table are inferred (manual is review, render, qa and deliver are final, the rest unit) until step 2. Gate costs in the declaration are estimates. Nothing here was run on a real episode.
