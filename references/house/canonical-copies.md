# Canonical copies (Level 3)

Every script, template and config exists once (`tests/test_no_duplicate_assets.py`). Files that share a basename by design:

| Basename | Why several exist |
| --- | --- |
| `SKILL.md`, `README.md`, `__init__.py` | one per skill or package |
| `package.json`, `tsconfig.json`, `index.ts`, `Root.tsx`, `theme.ts`, `fonts.ts`, `remotion.config.ts` | one per Remotion project template |
| `episode_config.json` | one per episode |

## Decisions
- **CalloutDock (REVAMP 2026-12-11):** canonical presenter-shot dock = `skills/presenter-framing-vertical/templates/CalloutDock.tsx` (face-zone guard, brand-kit colours). The v3 native DAG card with a 2.5 s dwell floor and progress bar was renamed `shared/remotion-template/CalloutDockTimed.tsx` (component `CalloutDockTimed`); it has no other consumers. `KNOWN_FORKS` is now empty.
- **Remotion beats:** `skills/motion-graphics-beats/templates/Beats.tsx` imports `theme.ts`/`fonts.ts` from `remotion-vertical-short`; it does not copy them.
- **Model hashes:** `shared/models-manifest.json`, checked by `shared/scripts/verify_models.py`.
