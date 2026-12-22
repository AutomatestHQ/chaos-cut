# Gemini Skills Sync & Portability Disposition (Issue #109)

Baseline: `the upstream repository` `main` (sync audit 2026-12-17).

## 1. Root `video-producer` Uniqueness & `<= 90`-File Budget

- Root [`SKILL.md`](../../SKILL.md) is the sole skill declaring `name: video-producer` in YAML frontmatter; `skills/video-producer/` has been retired and its engine references live under [`references/engine/`](../../references/engine/).
- Historical PR 20 render snapshots (`pr20-*`) were relocated from `references/house/` to [`docs/archive/pr20/`](../archive/pr20/) so `references/house/` remains lean.
- Explicit portable export manifest: [`shared/portable-export.json`](../../shared/portable-export.json), guarded by `scripts/setup/export_gemini_skills.py`, `shared/scripts/shift_left_preflight.py`, and `tests/test_skill_export.py` (`<= 90` root files, `<= 80` files per bundle).

## 2. Divergence & Queue Disposition

| Item | Upstream / Repo Status | Disposition & Owner Gate |
| :--- | :--- | :--- |
| `automatest-motion-graphics` | Absent from repo checkout and local disk (`~/.gemini/skills/`, `~/.agents/skills/`). Overlapping brand/launch/logo rules already live in `skills/brand-overlay-loader/SKILL.md`, `skills/brand-overlay-loader/SKILL.md`, and `skills/brand-kit-manifest/`. | **Owner-only external artifact gate:** pending owner export of the Gemini-local `automatest-motion-graphics` bundle into the repo for diff/promotion into `skills/automatest-motion-graphics/`. |
| `ai-video-restore-relight` | Redirect stub in `skills/ai-video-restore-relight/SKILL.md` pointing to `skills/presenter-plate-cleanup` (enforced by `tests/test_cards.py`). Full optics and digital-twin references already reside in `skills/presenter-plate-cleanup/references/` and `skills/avatar-realistic-digital-twin/`. | Keep `skills/ai-video-restore-relight/` as a redirect stub upstream; owner decides when to retire the local Gemini override after verifying no local-only optics notes remain unmerged. |
| 4 queued standalone skills (`selfie-cam-restore`, `automatest-launch-video`, `automatest-video-from-drive`, `owner-voiceover-from-script`) | Already exhaustively mapped inside `scripts/setup/export_gemini_skills.py`: `selfie-cam-restore` in `vp-presenter-restoration-and-matting`, `automatest-launch-video` in `vp-launch-and-rights`, and `automatest-video-from-drive` + `owner-voiceover-from-script` as dedicated single bundles (17 total bundles vs Gemini's 100-skill cap). | Sync Gemini using the 17 consolidated bundles produced by `python3 scripts/setup/export_gemini_skills.py --out <DIR> --zip --verify` and retire superseded standalone Gemini imports to free slots under the 100-skill cap. |
