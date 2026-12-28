# Dependency policy: verified pins, update check, A/B replacement rule

Owner decision (pt97u): every pin is dated and says how it was verified, upstream changes are reported regularly, and a different library, model, tool, font or version
replaces a **verified** pin **only** with a passing A/B record. Enforced by CI (`setup-doctor` job), by `tests/test_setup_verification.py` and by an optional pre-push hook.

## 1. Verification fields (every lock entry)

| Field | Meaning |
|-|-|
| `verification` | `verified` or `unverified` (`n/a` for environment-variable names and accounts: no pin) |
| `verified_at` | ISO date the pin was last verified (for unverified entries: the date it was pinned) |
| `verified_by` | agent or person (`the owner (blind ear picks) + Course Producer (workstation acceptance)`, `CI + Shorts Director`) |
| `verified_on` | device or profile (`linux-gpu-workstation`, `box`, `GitHub Actions ubuntu-latest`) |
| `evidence` | repo path or link to the test, benchmark or A/B record that verified it. Repo paths must exist (the tests fail otherwise). Unverified entries use `unverified` or `pinned-from-<source>-<date>` |
| `ab_record` | id of the A/B (or security exemption) record that put this pin in place (`docs/setup/ab-records/<id>.json`); the evidence must cite it |
| `replaces` | optional: id of the entry this one supersedes; forces an A/B record even when the old entry stays in the lock |
| `note` | free text (what was actually measured, what is missing) |

Where it lives:
- `docs/setup/dependencies.json` items and `docs/setup/models.lock.json` models/binaries/fonts: the fields sit on each entry.
- `scripts/setup/requirements/*.txt` and `requirements-lock.txt` cannot carry JSON: their metadata is in `scripts/setup/requirements/verification.json` (key = file path). A changed `pkg==version` line in those files is a pin change.
- **Node/npm template pins** (`skills/remotion-vertical-short/templates/package.json` and `shared/templates/automatest-launch-video/mc-launch/package.json`) are tracked the same way in `scripts/setup/requirements/verification.json` and cross-checked against `docs/setup/dependencies.json` (`check.npm_pin_file`). Any npm dependency drift requires a passing `benchmark_regression` (or `security_exemption`) record under `docs/setup/ab-records/<id>.json`. When folding Dependabot PRs, run the relevant regression suite (e.g. `npx tsc --noEmit` + `lint_remotion_templates.py` / `tests/test_setup_verification.py`), record the `benchmark_regression` A/B JSON, update `dependencies.json` + `verification.json` + `package.json` in one commit, and close the superseded Dependabot PRs.
- **Skill-local locks** (`skills/<skill>/models.lock.json`, e.g. `skills/transcription/models.lock.json` on `ChaosEngine/transcription`) must carry the same five fields on every entry.
  Both shapes are read: a `models` object keyed by name (the transcription layout) or a list with `id`. Its `checked` date becomes the `verified_at` of each entry. Minimum patch when that branch merges, per model:
  ```json
  "whisper-large-v3": { "...existing keys...": "...", "verification": "verified", "verified_at": "2026-12-12", "verified_by": "Shorts Director (measured)",
    "verified_on": "linux-gpu-workstation", "evidence": "shared/house-standards.json#asr" }
  ```
  Entries without real evidence use `"verification": "unverified"` and `"evidence": "pinned-from-<source>-<date>"`. Run `python3 scripts/setup/check_ab_policy.py` to see what is missing.
- Honest backfill (2026-12-12): entries with a measurement, a test, a CI run or an owner ear pick are `verified` with that evidence; everything else is `unverified` and flagged. Run `python3 scripts/setup/doctor.py --light` to list them (WARN).

## 2. Update check (report only)

```bash
python3 scripts/setup/check_updates.py                       # markdown to stdout
python3 scripts/setup/check_updates.py --md out.md --json out.json --stale-days 90
python3 scripts/setup/check_updates.py --offline             # no network: only the stale check runs, every source shows 'unreachable'
```
It queries PyPI, npm (Remotion package.json pins), crates.io (fframes), Hugging Face (model repo head vs pinned revision), GitHub releases/commits (binaries, chatterbox) and Google Fonts (sha256 of the file on main vs the lock).
Per entry: `current`, `newer`, `stale` (verified_at older than the window; default 90 days, `--stale-days` or `VP_STALE_DAYS`), `unreachable`, `not-checkable`, `unverified`.
It **never** edits a lock and never installs anything; a source failure never aborts the run. `--strict` exits 1 when anything is newer or stale. `GITHUB_TOKEN` (optional, name only) raises the GitHub rate limit.
CI: the `update-check` job (weekly schedule and manual run, non-blocking) uploads the report as an artifact and writes it to the job summary.
**A newer upstream version is not permission to switch.** Run the candidate through an A/B, write the record, then change the pin.

## 3. A/B replacement rule (hard rule)

A **verified** entry's pin (`version`, `revision`, `commit`, `repo`, a file's `url` or `sha256`, a `pkg==version` line) may change, and the entry may be removed or superseded, only when:
1. `docs/setup/ab-records/<id>.json` exists with a **passing** result for exactly that change, and
2. the entry names it in `ab_record` and cites it in `evidence`.

Exempt (no A/B needed): new entries with no incumbent (they still need the verification fields); changes to unverified entries; changing only the verification fields (re-verification); filling a previously empty sha256.

### Record schema

```json
{
  "id": "nano-weights-bump-2026-12-20",
  "candidate": { "id": "chatterbox-nano", "pin": { "revision": "<new 40-hex>" } },
  "incumbent": { "id": "chatterbox-nano", "pin": { "revision": "71ccd1d0081b430592cea481f4307e764e07bc64" } },
  "date": "2026-12-20",
  "method": "blind_perceptual",
  "blind": true,
  "metrics": { "wins": { "candidate": 7, "incumbent": 3 }, "n_trials": 10, "notes": "same 6 lines, shuffled, hidden key" },
  "result": "pass",
  "approver": { "name": "the owner", "role": "owner" },
  "evidence_files": ["path or link to the clips / log"]
}
```
- `candidate.pin` must match the new pin and `incumbent.pin` the merge-base pin (subset match of the fields that changed). `incumbent.id` equals the entry id for an in-place bump; for a different library, put `"replaces": "<old id>"` on the new entry and name the old id as incumbent.
- `method`: `blind_perceptual` for anything judged by ear or eye (audio, video, fonts, mattes): blind, shuffled, **judged by the owner** (`approver.role: owner`, `blind: true`). `benchmark_regression` for non-perceptual changes (WER, speed, VRAM, test suite): `metrics` must show candidate vs incumbent. `retirement`: owner-approved removal with no replacement (`candidate` may be null). `security_exemption`: see below.
- `result`: `pass` allows the change; `fail` keeps the incumbent (the record stays as history, and CI fails any entry that references it).
- Security patches: `method: security_exemption`, `result: exempt`, `cve: CVE-YYYY-NNNN`, `ab_due: <ISO date>` (the follow-up A/B), `approver`. It passes CI with a WARN, flagged OVERDUE after `ab_due`; run the A/B soon after and replace the exemption with a normal record.

### Enforcement

- `python3 scripts/setup/check_ab_policy.py [--base REF]` compares the lock files with the merge-base (default: merge-base with `origin/ChaosEngine/revamp-epic`, then `origin/main`). It fails on: a changed or removed verified pin without a passing referenced record, a failing or malformed record, a record whose pins do not match, missing verification fields, evidence paths that do not exist.
- CI: `setup-doctor` job (fetch-depth 0; base = the PR base or the push's previous commit). Pre-push: `scripts/setup/hooks/pre-push` (install once: `git config core.hooksPath scripts/setup/hooks`). The repo has no `scripts/ci/overlay_pre_push.py`; a checkout that has one should call `python3 scripts/setup/check_ab_policy.py` there too.
- Tests: `tests/test_setup_verification.py` (changed pin without record fails; failing record fails; passing record passes; new entry passes; security exemption passes with a warning).
