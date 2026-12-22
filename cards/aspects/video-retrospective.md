---
name: video-retrospective
description: >-
  Use when a video has been delivered or abandoned and its learning retrospective must be filed before the video counts as done: lessons as diffs to one owner, QA misses as new checks, provisional limits promoted after two real uses, lessons log and metrics trend.
owns: [retro, production_loop]
owner: Shorts Director
---
# Aspect card: video-retrospective

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value. Workflow: [`skills/video-retrospective/SKILL.md`](../../skills/video-retrospective/SKILL.md).

## Inputs
- The delivered video, its QA reports and stage logs
- The owner's feedback and A/B picks (triaged with `external-review-triage`)

## Params (house keys)
| Key | What |
| --- | --- |
| `retro.mandatory` | the retro is the final stage; the video is not done without it |
| `retro.promote_after_real_uses` | real videos before a provisional limit is promoted or retuned |
| `retro.provisional_sources` | the house keys that hold provisional limits |
| `retro.ab_options_per_round` | options shown to the owner per A/B round |
| `retro.metrics`, `retro.trend_window` | metrics per video and the trend window |
| `retro.lessons_log`, `retro.metrics_log` | where the dated lessons and the metrics rows go |
| `production_loop.defect_retry_cap` | failed technical attempts on one defect before the next action is an editorial cover |
| `production_loop.defect_budget_min` | minutes one defect may consume before the checkpoint escalates |

## Rules
- The bot runs every check it can itself; the owner is asked only for two-option A/B picks on judgments that need his eye, with more candidates in successive two-way rounds.
- Every lesson goes to ONE owner (card, skill file or house key) as a concrete diff. Anything the owner caught that a check missed becomes a new check.
- Provisional limits are promoted (owner confirms) or retuned after the number of real uses in `retro.promote_after_real_uses`.

## Commands
```bash
python3 skills/video-retrospective/scripts/retro_check.py episodes/<id>/retro.yaml --append
python3 skills/video-retrospective/scripts/retro_trend.py
```

## Do not use when
- A single outside review must be verified first: `external-review-triage`.
- QA during production: `qa-gate` card.

## QA checks
- [ ] retro_check.py passes and the logs are appended
- [ ] the retro diffs are applied in a PR with green tests
