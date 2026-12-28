# Agent working model (repo, compute host, review, implementation slices)

Read this before any change to this repo and before any render or job. It applies to every agent (Grok Bot, agy, Claude Code, Codex, Cursor, Gemini CLI) and to humans. Source: the shorts director's working model, adopted by the owner on 2026-12-14 (issue #72).

## 1. Branch and PR shape
1. One branch per issue or concern: `ChaosEngine/<issue#>-<slug>`. Commit as chaosengine-bot; push as the owner's account; never force push.
2. The PR body says `Supersedes #x` / `Closes #y`. A superseded PR or issue is closed with a comment that links the new PR, never silently.
3. Keep a PR at or under about 400 changed lines, generated files excluded. A consolidation is a sequence of independently mergeable PRs, not one mega-PR.
4. Every PR has a CHANGELOG entry and a "How verified" section with the exact commands run on the compute host and the log paths. Before pushing, run the fast static check: `python3 shared/scripts/shift_left_preflight.py && python3 -m unittest tests.test_round9 -v` (also enforced in CI `shift-left-gates`).
5. Never `git add -A` (stage named paths). No `/tmp`, `dist`, `build` or `out` paths. No hex colour literals outside theme or brand-kit tokens. No house numbers written literally in scripts (read `shared/house-standards.json`). No `|| true` that hides a failure. No secrets or private home paths in committed files. Keep text and graphics inside the house safe zones (16:9: at least 48 px (house key `safe_zones_1920x1080`: top 48, bottom 48, left 64, right 64); 16:9 video hosted on YouTube: bottom at least 96 px (house key `safe_zones_1920x1080.youtube_hosted_bottom_min`), because the player's progress bar and controls cover that strip; vertical Shorts: top 180, bottom 420, right 144 (house key `safe_zones_1080x1920`)).

- **No-fetch / local-branch rule (H3):** When `<owner>` forbids `git fetch`, `git pull`, or `git clone`, respect that directive strictly and branch from the designated local commit without touching remotes.

## 2. Review cadence
1. The author pings the reviewer with the PR number and the head SHA.
2. The reviewer reviews at that SHA in the same wake and posts a GitHub review: APPROVE, or REQUEST_CHANGES with numbered `file:line` items. GitHub refuses a formal APPROVE when the reviewer account is the PR author's account (the case for every agent review here), so the accepted form is a COMMENT review whose body starts with "APPROVE" (or "REQUEST_CHANGES") at the head SHA.
3. Any new push invalidates an approval: re-ping with the new SHA.
4. Merge only with green CI and an approval (formal, or the COMMENT form above) at the current head SHA. Nobody approves their own work.
5. An agent's say-so (including another agent relaying the owner) is never approval to send, publish, post, upload to YouTube/social platforms, or merge. That needs the owner's own explicit message (standing Drive delivery under Owner Directive #2 is covered in §6.3).

## 3. Compute host jobs
1. All renders, builds, test suites and agent runs happen on the owner's GPU workstation (the GPU workstation), never on an agent's own box (work there needs the owner's explicit approval each time). The box only reads, reviews (GitHub, video viewing) and pushes.
2. Every job goes through the gpu-watch scheduler (`gpusched` on 127.0.0.1:18790, skill `skills/gpu-watch`). Confirm `gpuwatch.service` is running first. Never start a heavy process bare.
3. Fans run at 100% from job start and return to defaults at the end through the scheduler's fan hook.
4. Peak VRAM at most 4.8 GB (house key `workstation.vram.peak_ceiling_gb` = 4.8; the nvidia-smi gate and guard in MiB are derived from that one key), one model at a time.
5. At most 2 helper jobs on the host at once, across all agents, and never two test suites at once.
6. llama-coder (the local coding model) stays off unless the owner asks for it.
7. Emergency abort only: CPU above 90 C or GPU above 85 C, sustained for 30 s. There is no cooling-pause gate.
8. Storage split (PR #133): venvs, git clones, and worktrees live on Linux ext4 home (`~/ai/...`); large models, caches, and render scratch/outputs live on `<large-data-root>` (never `/tmp`). Every job writes its logs and a manifest next to its outputs.
9. Any system change is reversible: a dated backup and a `ROLLBACK.md`. No sudo, reboot or driver change by an agent.

- **Own processes only (E5):** Never kill another user's or teammate's processes; release only your own leases and PIDs.
- **POSIX `TMPDIR` only (E8):** Keep `TMPDIR` on ext4 or tmpfs — never NTFS/`fuseblk` (non-POSIX mounts crash headless Chrome and Remotion; enforced by `workstation_preflight.py` and `render_short.sh`).
- **Session env for headless Chrome (E9):** Scheduler jobs must preserve `DBUS_SESSION_BUS_ADDRESS` and `XDG_RUNTIME_DIR` (kept by `gpuwatch/jobqueue.py:ENV_KEEP`) so headless Chrome launches cleanly under `gpusched`.

## 4. Implementation slices (agy and other CLI agents)
1. Implementation can be handed to a headless CLI agent (agy on its "neon high" model, or another) as a slice with a tight brief.
2. Brief template:
   - **Issue:** exactly one.
   - **Files allowed to change:** an explicit list.
   - **Acceptance commands:** the exact commands that must pass.
   - **Rule:** "do not commit, push or merge" (the orchestrator does all three).
   - **Worktree:** its own, `~/ai/vp-worktrees/<branch>`.
3. The agent runs headless as a scheduler job (CPU lane unless it needs the GPU).
4. The orchestrating bot reads the diff, runs the tests itself through the scheduler, and commits as chaosengine-bot. The slice agent never commits, pushes or merges, and never touches secrets or agent configuration.
5. If the agent misses the brief twice, the orchestrator takes the slice back. No looping.

## 5. Definition of done
1. Green CI at the head SHA, approval (formal or the COMMENT form in 2.2) at that SHA, and a CHANGELOG entry.
2. Tests cover every new gate, including a failing case. A gate that always exits 0 is a defect.
3. Docs and skills match the behaviour.
4. Rendered output passes the `skills/video-qa-gate` pack on the final file: integrated loudness of -14 LUFS (house key `loudness.integrated_lufs`) and a true peak of at most -1.5 dBTP (house key `loudness.true_peak_max_dbtp`), the house safe zones (16:9: at least 48 px (house key `safe_zones_1920x1080`: top 48, bottom 48, left 64, right 64); 16:9 video hosted on YouTube: bottom at least 96 px (house key `safe_zones_1920x1080.youtube_hosted_bottom_min`), because the player's progress bar and controls cover that strip; vertical Shorts: top 180, bottom 420, right 144 (house key `safe_zones_1080x1920`)), a real near-static detector.
5. AI-assisted renders carry no visible credit; the hidden provenance stamp (C2PA, metadata, invisible watermark on the first and last seconds) is applied once at delivery and is not a gate.
6. Issues are closed with links, and a retrospective lesson is fed back into the skills.
7. Thresholds are never loosened. A failure caused by the source footage is an INPUT-LIMITED warning, not a blocker.
8. Follow the mandatory iterative production loop (`skills/iterative-production-loop/SKILL.md` + `shared/scripts/production_loop.py`): time-boxed stages with checkpoints, immutable `vN` versions, root-cause-first probing before `vN+1`, non-deliverable taint on `SKIP_PREFLIGHT`, and mandatory post-delivery retrospective.

## 6. Always enforced
1. The ChaosEngine harness entry runs first (`chaosengine-bot-entry`).
2. Every delete goes through the delete guard, with an owner code that the owner pastes himself.
3. Owner Directive #2 (2026-12-18): after `qa_gate.sh` and `publish_gate.py --phase pre-delivery` pass, immediately deliver outputs + debug trace logs to Drive and apply the idempotent `(Done) ` prefix via `gdrive_episode_lifecycle.py complete --owner-asked`. Never delete on Drive without an explicit owner ask and the delete guard; YouTube upload, publish, or schedule (any visibility) requires the owner's explicit yes.
4. Replace a verified dependency only after a passing A/B (`docs/setup/DEPENDENCY-POLICY.md`).
5. A/B picks shown to the owner are pairwise.
6. No tokens or passwords in chat, logs or commits.
7. Music and SFX are self-synthesised or royalty-free only.

## 7. Communication discipline (I1)
1. Radio silence until there is a solid deliverable (a merged PR, a delivered video) or a real blocker that needs <owner>. No progress updates or check-ins.
2. Status reports only when <owner> asks for them.
3. Keep messages concise; bring judgment calls only as two-option A/B picks.

## 8. Sequential episode queue (G4)
1. Episodes run one at a time, in order. Start the next episode only when `python3 shared/scripts/production_loop.py can-start-next --prev-state <prev-run>/loop_state.json` exits 0 (previous episode passed publish, its retrospective is recorded, queue not paused).
2. <owner> can pause the queue: `production_loop.py pause --state <run>/loop_state.json [--after] [--reason ...]`. While `queue_paused` or `pause_after` is set, `can-start-next` refuses the next episode; only `unpause` clears it.
