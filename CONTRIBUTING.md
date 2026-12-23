# Contributing to ChaosCut

Thank you for contributing to **ChaosCut** by Automatest.

## License & Attribution

All contributions are licensed under the Apache License, Version 2.0 (see
[LICENSE](LICENSE) and [NOTICE](NOTICE)). Keep all third-party attributions in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and
[docs/setup/PREREQUISITES.md](docs/setup/PREREQUISITES.md).

## Strict Commercial-Safe SPDX License Firewall

ChaosCut enforces an OSI-permissive / commercial-safe license boundary for all
bundled dependencies, scripts, fonts, and model weights:

- **Allowed:** `MIT`, `Apache-2.0`, `BSD-2-Clause`, `BSD-3-Clause`, `ISC`,
  `LGPL-2.1+`, `OFL-1.1`, `CC0-1.0`, `PDM`, `CC-BY-4.0`.
- **Blocked (fail closed in CI):** non-commercial (`NC`), no-derivatives (`ND`),
  AGPL, proprietary/commercial-restricted checkpoints (for example `CodeFormer`,
  `GFPGAN`, `InsightFace` non-commercial models, `BRIA RMBG`, `RVM`,
  `k2-fsa/OmniVoice`, `facebook/nllb-200-distilled-600M`), GPL-only FFmpeg
  filters (`eq=`, `boxblur`, `delogo`, etc.), and `--enable-nonfree` FFmpeg
  distributions.

## Custom Brand Overlays (`CHAOSCUT_BRAND_OVERLAY`)

Keep the core repository 100% brand-neutral. To build and mount a custom brand
pack without modifying core engine files:

```bash
chaos-cut init-brand --out /path/to/my-brand --id my-brand --name "My Studio"
export CHAOSCUT_BRAND_OVERLAY=/path/to/my-brand
python3 shared/scripts/brand_overlay.py --status
```

See [skills/brand-overlay-loader/SKILL.md](skills/brand-overlay-loader/SKILL.md)
for the full overlay lookup order.

## Pre-PR Shift-Left Checks

Before opening a pull request, run:

```bash
python3 shared/scripts/shift_left_preflight.py
python3 scripts/ci/check_l1_skill_budget.py
python3 -m unittest tests.test_repo_hygiene tests.test_cards tests.test_skill_router -v
```

- List any new `shared/scripts/*.py` module in `pyproject.toml` (`py-modules`).
- List any new `tests/test_*.py` module in [README.md](README.md).
- Keep `AGENTS.md` concise and preserve the L1 skill description byte ratchet
  (`shared/l1-description-budget.json`).
