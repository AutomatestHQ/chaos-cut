---
name: video-retrospective
description: >-
  Use after every delivered video (retro Short, Automatest Short or long-form, school project) and before the video counts as done: file the learning retrospective (what worked, what failed, owner feedback and A/B picks, QA misses turned into new checks, time and cost per stage), route every lesson to its single owner card, skill or house key as a concrete diff, promote provisional limits after two real uses, append the dated lessons log and the metrics trend, and route portable cross-repo harness/design lessons to AutomatestHQ/chaos-engine via upstream_pr.
---

# Video retrospective (mandatory final stage)

A video is not done until its retro passes. The stage gate is `retro-filed` in the final gate of `shared/stage-gates/vertical-short.stage-gates.json`; numbers and paths are the `retro` house keys (owner card `cards/aspects/video-retrospective.md`).

## Use when
- A video was delivered to the owner (Drive folder or chat) and the owner has given feedback or approved it.
- A video was abandoned: the retro still runs, so the lesson is not lost.

## Do not use when
- Triage of a single outside review before changing anything: `skills/external-review-triage` (its confirmed claims feed this retro).
- Mid-production QA: `skills/video-qa-gate`.

## Owner rules (2026-12-12)
- The bot runs every check it can itself. It does not ask the owner to check what a script, a measurement or a frame grab can show.
- The owner is asked only for two-option A/B picks on judgments that need his eye. More candidates go head to head in successive two-way rounds. `retro_check.py` fails a retro that logs an A/B with any other number of options.

## Steps
1. Copy `templates/retro.template.yaml` to `episodes/<id>/retro.yaml` (or the episode workspace) and fill it from the episode log, the owner chat and the QA reports. Owner comments go through `external-review-triage` first.
2. **QA misses.** Anything the owner caught that a gate missed becomes a new check: a `qa.yaml` item, a stage-gate entry or a test, written as a diff in `qa_misses[].new_check`.
3. **Lessons as diffs.** Each lesson names ONE target: a repo file (card, SKILL.md, qa.yaml, script) or `house:<key>` owned by exactly one aspect card. The diff is the change itself. A loose note fails the check.
4. **Provisional limits.** List each provisional limit the video exercised (keys under `retro.provisional_sources`: ingest thresholds, the motion and ambient limits, the publish-gate flash screen). After `retro.promote_after_real_uses` real videos a limit is promoted (owner confirms) or retuned; it is not kept provisional silently. Open item: the flash screen is calibrated on the next real video (owner, 2026-12-12); do not change its thresholds before that.
5. Run `python3 skills/video-retrospective/scripts/retro_check.py episodes/<id>/retro.yaml --append`. It appends dated lines to the lessons log and one row to the metrics log (paths: `retro.lessons_log`, `retro.metrics_log`).
6. Run `python3 skills/video-retrospective/scripts/retro_trend.py` and put the short trend (QA first-pass rate, owner corrections, render time) in the delivery note.
7. Apply the diffs on a `ChaosEngine/` branch, one PR, tests green. Lessons marked `shared` (portable beyond video production) also go to `AutomatestHQ/chaos-engine` on a `ChaosEngine/*` branch; record the branch or PR URL in `upstream_pr`.
8. Close with the ChaosEngine harness Learning Session (the `self-improve` skill in `chaosengine-harness`) for harness-level lessons.

## Files
- `scripts/retro_check.py`: the gate (exit 0 pass, 1 fail, 2 usage).
- `scripts/retro_trend.py`: metrics trend across videos.
- `templates/retro.template.yaml`: the per-video template.
- `log/LESSONS_LOG.md`, `log/metrics.jsonl`: the dated lessons log and the metrics log.

Tests: `python3 -m unittest tests.test_video_retrospective`.
