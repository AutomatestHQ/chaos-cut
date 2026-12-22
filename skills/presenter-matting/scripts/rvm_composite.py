#!/usr/bin/env python3
"""BLOCKED by owner decision (2026-12-11): RobustVideoMatting (GPL-3.0). Kept for reference only.

This script always refuses to run and there is no override. Default matting route:
BEN2 Base / BiRefNet (MIT) + ViTMatte Small (Apache-2.0), or the zero-ML framing path.
See skills/presenter-matting/SKILL.md.
"""
import sys

sys.stderr.write(
    "rvm_composite.py is BLOCKED by owner decision (2026-12-11): RobustVideoMatting is GPL-3.0 "
    "and blocked by the repo licence audit. Use the default route instead: BEN2/BiRefNet + ViTMatte "
    "or the zero-ML framing path (skills/presenter-matting/SKILL.md).\n"
)
raise SystemExit(1)
