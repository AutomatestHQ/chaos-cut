---
name: iterative-production-loop
license: Apache-2.0
description: Use on every ChaosCut video production run (retro Shorts, Automatest Shorts, long-form) to enforce staged checkpoints, immutable vN versioning, fail triage (own-processing vs INPUT-LIMITED), root-cause-first probing, preflight-skip tainting, and mandatory post-delivery retrospectives.
---
# Iterative Production Loop (Mandatory Default)

Every agent running a ChaosCut production follows this loop automatically. Do not stop after one render, do not overwrite a previous version, and do not wait for the owner to ask for the next iteration.

## 1. Entry & Environment
1. Load the harness entry and read `references/house/agent-working-model.md`.
2. Confirm the workstation scheduler (`gpusched`) and watcher (`gpuwatch`) are active before queuing work.
3. Follow the storage split: large models, caches, and render outputs live on `<data-drive>`, while venvs and git worktrees stay on ext4 under `<home>`.

## 2. Time-Boxed Stages & Checkpoints
1. Scope each session to one stage (wrap up before runner timeout; queue long renders/checks as detached `gpusched` jobs).
2. End every stage by running `shared/scripts/production_loop.py triage` with `--checkpoint-dir <run-dir>/notes`.
3. Resume any follow-up session with `python3 shared/scripts/production_loop.py resume --state <run-dir>/loop_state.json` instead of starting over.

## 3. Immutable Versioning & Non-Deliverable Taint
1. Name renders `v1`, `v2`, ..., `vN` and never overwrite an earlier version.
2. Never use `--skip-preflight` / `SKIP_PREFLIGHT=1` for a deliverable. If used for a quick diagnostic, `render_short.sh` logs a loud warning and writes `<FINAL>.preflight_skipped.json`; both `production_loop.py` and `publish_gate.py` fail closed on any tainted file.

## 4. Gate Loop & Fail Classification
Run in order: `preflight_render.py` -> `render_short.sh` -> `qa_gate.sh` -> visual QA pack inspection -> `production_loop.py triage`.
- **Own-processing fail (blocking):** any fail not proved source-caused by `input_limited.py`. Find root cause, fix it, and render `vN+1`.
- **`INPUT-LIMITED` warning (non-blocking):** only when `input_limited.py` proves the source footage cannot pass (house key `input_limited.applies_to`). Record the warning and shoot feedback; **never loosen a threshold**.

## 5. Root-Cause-First Probing & Run-Local Deviations
1. Before re-rendering `vN+1`, isolate the root cause with a small single-variable probe on the existing raw plate, and verify across the full clip rather than one frame.
2. Keep host/load/conform workarounds inside `<run-dir>`, record each via `--deviation` in `production_loop.py triage`, and upstream reusable fixes via a PR later.

## 6. Owner Checks, Delivery & Mandatory Retrospective
1. Run every mechanical and visual check yourself. Bring the owner only pairwise (two-option) A/B picks when human taste is required.
2. Run `publish_gate.py --phase pre-delivery` before Drive delivery. Never publish, post, or upload to YouTube/social platforms without explicit owner approval.
3. After delivery, run `skills/video-retrospective/scripts/retro_check.py`, record completion with `production_loop.py mark-retro --state <run-dir>/loop_state.json --retro-yaml <path>`, upstream lessons via a PR, and prepare the next episode automatically.

## CLI Quick Reference
```bash
python3 shared/scripts/production_loop.py triage --state <run-dir>/loop_state.json \
  --stage render-v1 --final <FINAL.mp4> --preflight <preflight.json> \
  --qa-report <qa_report.txt> --checkpoint-dir <run-dir>/notes --json
python3 shared/scripts/production_loop.py resume --state <run-dir>/loop_state.json
python3 shared/scripts/production_loop.py mark-retro --state <run-dir>/loop_state.json --retro-yaml <retro.yaml>
```

## Workstation hygiene (enforced)
- **Own processes only (E5):** Never kill processes belonging to other users or concurrent jobs.
- **POSIX `TMPDIR` only (E8):** Keep `TMPDIR` on ext4/tmpfs, never NTFS/`fuseblk` (enforced by `rog_preflight.py` and `render_short.sh`).
- **Session env in scheduler jobs (E9):** `gpuwatch/jobqueue.py` keeps `DBUS_SESSION_BUS_ADDRESS` and `XDG_RUNTIME_DIR` so headless Chrome/Remotion renders succeed inside `gpusched`.
- **Written stage scripts (no inline quotes, #199):** Write one script file per stage under `work/` and submit it as a single `gpusched` / `gpu_gate.sh` job; missing, empty, or unset script paths exit `2` before queueing.
- **Guard VRAM sizing (#198/#199):** Size `--vram` under `house_standards.py vram guard_mib` and available VRAM; oversized requests fail fast with exit `2` showing requested vs available MiB.
- **Session entry record (#199):** Record the initial ChaosEngine entry check once per session (for example `work/.chaos_entry_ok` with timestamp and SHA) so stage reruns skip redundant cold checks.

## Sequential Queue, Retry Discipline & Run Timing
- **Job IDs (D3):** pass `--job-id <gpusched id>` on every `triage`; the state and checkpoint list them. A triage with no recorded job id writes the deviation "no scheduler job id recorded".
- **Root cause before retry (B1):** after blocking fails in `vN`, `triage --version N+1` exits 2 unless `--root-cause "<cause>"` is given; causes are kept in `root_causes`.
- **Next episode gate (A11):** `production_loop.py can-start-next --prev-state <prev-run>/loop_state.json` exits 0 only when the previous episode passed publish, has no blocking fails, and its retrospective is recorded.
- **Owner pause (G4):** `production_loop.py pause --state ... [--after]` sets `queue_paused` / `pause_after`; while set, `next_action` is `QUEUE_PAUSED` and `can-start-next` refuses. `unpause` clears it.
- **Run timing (D1):** house key `production_loop.run_timing_min` (stage_cap 40, wrap_up 34, hard_kill 50 minutes). `production_loop.py check-timing --elapsed-min <m>` prints CONTINUE / WRAP_UP_WRITE_CHECKPOINT / STAGE_CAP_REACHED_STOP / KILLED_WRITE_CHECKPOINT_BEFORE_KILL.
- **Comms (I1):** radio silence until a solid deliverable or a real blocker; status only when asked.
- **Defect retry cap:** after house key `production_loop.defect_retry_cap` failed technical attempts on the same defect, `triage` returns `EDITORIAL_COVER`. Exceeding `production_loop.defect_budget_min` is recorded on the checkpoint and also escalates to an editorial cover.
- **Packaging in parallel:** draft publish metadata, thumbnail and cover at plan approval. `shared/scripts/delivery_checklist.py` fails delivery when any of those files is missing unless the owner scoped them out.
- **Inherited open items (#200):** before `pre-render`, run `python3 shared/scripts/production_loop.py inherit-open-items --state <run-dir>/loop_state.json [--prev-retro <prev>/retro.yaml] [--prev-checkpoint <prev>/notes/checkpoint-*.md] [--prev-licences <prev>/notes/licences.md | --no-previous-episode] [--status ID=resolved|carried|open|na] --checkpoint-dir <run-dir>/notes --out-json <pack>/inherited_open_items.json`. `triage` fails closed at `init` / `episode-start` / `pre-render` (or with `--require-inherited-open-items`) when omitted; `check-inherited --state ...` exits 1 if unrecorded or invalid status.

## Input-Limited Triage Method (ET retro lesson 8)
For every video-gate FAIL, ask whether the same fail is present in the raw source or caused by our processing, and write the evidence per fail into the gate report:
1. Re-run the same check on the raw take / source plate (e.g. studio voice QA on the raw take). Raw fails the same way -> INPUT-LIMITED.
2. Record which alpha/matte file the gate used (a take-length alpha with a different frame count gives false results).
3. For matte/alpha fails: try temporal smoothing, compare frame counts, measure translation drift, test small frame offsets, and correlate edge alpha change with source luma change / edge contrast.
4. For framing fails (headroom, split headroom, framing stability): check the native source feasibility report for the whole take.
5. Only `input_limited.py` evidence turns a FAIL into a non-blocking INPUT-LIMITED warning with shoot feedback. Thresholds never change.

## Sprite Fallback (ET retro lesson 2)
If sprite frames fail the pixel spec (palette, holes, islands, baseline drift) or an animated cycle mixes unrelated poses, fix the frames or switch that appearance to `pop` (one drawing, pop in, hold, pop out). Do not place a pop appearance directly against an animated one of the same sprite in a way that merges modes; `sprite_motion_plan` fails mixed modes.
